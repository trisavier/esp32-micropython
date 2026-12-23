"""Attendance operations inside the SQLite repository's existing transaction."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
import re
import sqlite3
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from backend.config import Settings
from backend.schemas import AttendanceEventInput, AttendanceHistoryFilters
from backend.sqlite_reset import was_reset
from backend.sheets_repository import SheetsRepositoryResponseError as RepositoryError


_VIETNAM = timezone(timedelta(hours=7))
_COLUMNS = """
    event_id, employee_id, device_id, source, attendance_action, confidence,
    event_time, late_minutes, early_leave_minutes, working_minutes
"""


def _now() -> datetime:
    return datetime.now(_VIETNAM)


def _minutes(value: time) -> int:
    return value.hour * 60 + value.minute


def _event_id(value: Any) -> str:
    normalized = str(value).strip().lower()
    try:
        parsed = UUID(normalized)
    except ValueError:
        parsed = None
    if parsed is None or parsed.version != 4 or str(parsed) != normalized:
        raise RepositoryError("VALIDATION_ERROR", "event_id must be a UUID v4")
    return normalized


def _find(conn: sqlite3.Connection, event_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM attendance_events WHERE event_id = ?", (event_id,)
    ).fetchone()
    if row is None:
        return None
    result = dict(row)
    employee = conn.execute(
        "SELECT employee_id AS id, employee_code, full_name FROM employees WHERE employee_id = ?",
        (result.pop("employee_id"),),
    ).fetchone()
    if employee is None:
        raise RepositoryError("INTERNAL_ERROR", "Attendance employee reference is invalid")
    result["employee"] = dict(employee)
    return result


def _process(conn: sqlite3.Connection, payload: dict[str, Any], settings: Settings) -> dict[str, Any]:
    event_id = _event_id(payload.get("event_id"))
    source = str(payload.get("source", "")).strip().lower()
    confidence = payload.get("confidence")
    if source == "face" and type(confidence) not in (float, int):
        raise RepositoryError("VALIDATION_ERROR", "Face confidence must be a number between 0 and 1")
    event = AttendanceEventInput(
        event_id=event_id,
        employee_id=payload.get("employee_id"),
        device_id=payload.get("device_id"),
        source=source,
        confidence=confidence if confidence != "" else None,
    )
    # Validate a replay before checking activation or the duplicate window.
    existing = _find(conn, event_id)
    if existing is not None:
        if (
            existing["employee"]["id"] != event.employee_id
            or existing["device_id"] != event.device_id
            or existing["source"] != event.source
        ):
            raise RepositoryError(
                "EVENT_ID_CONFLICT", "event_id is already associated with another attendance request"
            )
        return existing

    # A late HTTP retry must not turn a deleted event into a fresh check-in.
    if was_reset(conn, event_id):
        raise RepositoryError("EVENT_ID_CONFLICT", "This event was reset. Start a new scan.")

    employee = conn.execute(
        "SELECT employee_id AS id, employee_code, full_name, active FROM employees WHERE employee_id = ?",
        (event.employee_id,),
    ).fetchone()
    if employee is None:
        raise RepositoryError("EMPLOYEE_NOT_FOUND", "Employee does not exist")
    if not employee["active"]:
        raise RepositoryError("EMPLOYEE_INACTIVE", "Employee is inactive")
    device = conn.execute("SELECT active FROM devices WHERE device_id = ?", (event.device_id,)).fetchone()
    if device is None:
        raise RepositoryError("DEVICE_NOT_FOUND", "Device does not exist")
    if not device["active"]:
        raise RepositoryError("DEVICE_INACTIVE", "Device is inactive")

    now = _now()
    today = now.date().isoformat()
    # The duplicate window spans midnight and applies across devices and sources.
    latest = conn.execute(
        "SELECT event_time FROM attendance_events WHERE employee_id = ? ORDER BY event_time DESC LIMIT 1",
        (event.employee_id,),
    ).fetchone()
    if latest is not None:
        elapsed = now - datetime.fromisoformat(latest["event_time"])
        if 0 <= elapsed.total_seconds() < settings.duplicate_window_seconds:
            raise RepositoryError(
                "DUPLICATE_ATTENDANCE", "Attendance already recorded within the duplicate window"
            )
    daily = conn.execute(
        """SELECT event_time, attendance_action FROM attendance_events
           WHERE employee_id = ? AND attendance_date = ? LIMIT 2""",
        (event.employee_id, today),
    ).fetchall()
    late = early = 0
    working = None
    if not daily:
        action = "CHECK_IN"
        late = max(0, _minutes(now.time()) - _minutes(settings.shift_start))
    elif len(daily) == 1 and daily[0]["attendance_action"] == "CHECK_IN":
        action = "CHECK_OUT"
        duration = now - datetime.fromisoformat(daily[0]["event_time"])
        if duration < timedelta(0):
            raise RepositoryError("VALIDATION_ERROR", "Server time is earlier than today's CHECK_IN")
        early = max(0, _minutes(settings.shift_end) - _minutes(now.time()))
        working = duration // timedelta(minutes=1)
    else:
        raise RepositoryError(
            "ATTENDANCE_ALREADY_COMPLETED", "Employee already has CHECK_IN and CHECK_OUT for this date"
        )

    result = {
        "event_id": event_id,
        "employee_id": event.employee_id,
        "device_id": event.device_id,
        "source": event.source,
        "attendance_action": action,
        "confidence": event.confidence,
        "event_time": now.isoformat(timespec="milliseconds"),
        "late_minutes": late,
        "early_leave_minutes": early,
        "working_minutes": working,
    }
    conn.execute(
        f"""INSERT INTO attendance_events ({_COLUMNS}, attendance_date)
            VALUES (:event_id, :employee_id, :device_id, :source, :attendance_action, :confidence,
                    :event_time, :late_minutes, :early_leave_minutes, :working_minutes, :attendance_date)""",
        {**result, "attendance_date": today},
    )
    del result["employee_id"]
    result["employee"] = {key: employee[key] for key in ("id", "employee_code", "full_name")}
    return result


def _list(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    values = {key: value for key, value in payload.items() if value not in (None, "")}
    if "source" in values:
        values["source"] = str(values["source"]).strip().lower()
    for key in ("date_from", "date_to"):
        if key in values:
            values[key] = str(values[key]).strip()
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", values[key]):
                raise RepositoryError("VALIDATION_ERROR", f"{key} must use YYYY-MM-DD")
    filters = AttendanceHistoryFilters(**values)
    if "device_id" in values and not filters.device_id:
        raise RepositoryError("VALIDATION_ERROR", "device_id must contain 1 to 64 characters")
    if filters.page > 100_000:
        raise RepositoryError("VALIDATION_ERROR", "page must be between 1 and 100000")
    if filters.employee_id is not None and conn.execute(
        "SELECT 1 FROM employees WHERE employee_id = ?", (filters.employee_id,)
    ).fetchone() is None:
        raise RepositoryError("EMPLOYEE_NOT_FOUND", "Employee does not exist")
    clauses, params = [], []
    for clause, value in (
        ("attendance_date >= ?", values.get("date_from")),
        ("attendance_date <= ?", values.get("date_to")),
        ("employee_id = ?", filters.employee_id),
        ("device_id = ?", filters.device_id),
        ("source = ?", filters.source),
    ):
        if value is not None:
            clauses.append(clause)
            params.append(value)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    total = conn.execute(f"SELECT COUNT(*) FROM attendance_events{where}", params).fetchone()[0]
    rows = conn.execute(
        f"""SELECT {_COLUMNS} FROM attendance_events{where}
            ORDER BY event_time DESC, event_id DESC LIMIT ? OFFSET ?""",
        [*params, filters.page_size, (filters.page - 1) * filters.page_size],
    )
    return {
        "items": [dict(row) for row in rows],
        "page": filters.page,
        "page_size": filters.page_size,
        "total": total,
    }


def handle(
    conn: sqlite3.Connection, action: str, payload: dict[str, Any], request_id: str, settings: Settings
) -> dict[str, Any] | None:
    """The attendance event UUID is its idempotency key, independent of request_id."""
    if action in ("attendance.process", "attendance.list") and payload.get("employee_id") is not None:
        employee_id = payload["employee_id"]
        if isinstance(employee_id, str) and re.fullmatch(r"[0-9]{1,19}", employee_id.strip()):
            employee_id = int(employee_id)
        if type(employee_id) is not int or not 1 <= employee_id < 2**63:
            raise RepositoryError("VALIDATION_ERROR", "employee_id must be a positive integer")
    try:
        if action == "attendance.process":
            return _process(conn, payload, settings)
        if action == "attendance.find_by_event_id":
            return _find(conn, _event_id(payload.get("event_id")))
        if action == "attendance.list":
            return _list(conn, payload)
    except ValidationError as exc:
        raise RepositoryError("VALIDATION_ERROR", exc.errors()[0]["msg"]) from exc
    raise RepositoryError("ACTION_NOT_FOUND", "Unsupported attendance action")
