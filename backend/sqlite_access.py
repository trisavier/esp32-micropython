"""SQLite fingerprint credentials and door history, within the caller's transaction."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import re
import sqlite3
from typing import Any
from uuid import UUID

from backend.config import Settings
from backend.sheets_repository import SheetsRepositoryResponseError as ResponseError


_VIETNAM = timezone(timedelta(hours=7))
_EVENT_SELECT = """
    SELECT a.*, e.employee_id AS matched_id, e.employee_code, e.full_name
    FROM access_events a LEFT JOIN employees e ON e.employee_id = a.employee_id
"""


def _now() -> str:
    return datetime.now(_VIETNAM).isoformat(timespec="milliseconds")


def _number(value: Any, field: str, low: int = 1, high: int = 2**63 - 1) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value.strip()):
        value = int(value)
    if type(value) is not int or not low <= value <= high:
        raise ResponseError("VALIDATION_ERROR", f"{field} must be an integer between {low} and {high}")
    return value


def _device(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 64:
        raise ResponseError("VALIDATION_ERROR", "device_id must contain 1 to 64 characters")
    return value.strip()


def _uuid(value: Any, field: str) -> str:
    normalized = str(value).strip().lower()
    try:
        parsed = UUID(normalized)
    except ValueError:
        parsed = None
    if parsed is None or parsed.version != 4 or str(parsed) != normalized:
        raise ResponseError("VALIDATION_ERROR", f"{field} must be a UUID v4")
    return normalized


def _day(value: Any, field: str) -> str | None:
    if value in (None, ""):
        return None
    value = str(value).strip()
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ResponseError("VALIDATION_ERROR", f"{field} must be a valid YYYY-MM-DD date")


def _identity(row: sqlite3.Row | dict | None) -> dict | None:
    if row is None or row["matched_id"] is None:
        return None
    return {
        "id": row["matched_id"],
        "employee_code": row["employee_code"].strip(),
        "full_name": row["full_name"].strip(),
    }


def _event(row: sqlite3.Row | dict, *, history: bool = False) -> dict:
    uid = re.fullmatch(r"FINGERPRINT:([0-9]+)", row["uid_normalized"].strip())
    if not uid:
        raise ResponseError("INTERNAL_ERROR", "Stored fingerprint access UID is invalid")
    result = row["result"].strip().upper()
    if result not in ("GRANTED", "DENIED"):
        raise ResponseError("INTERNAL_ERROR", "Stored access result is invalid")
    data = {
        "event_id": _uuid(row["event_id"], "event_id"),
        "device_id": _device(row["device_id"]),
        "finger_id": _number(uid[1], "finger_id", 0, 999),
        "employee": _identity(row),
        "access_result": result,
        "reason": row["reason"].strip(),
        "event_time": row["event_time"],
        "door_action": "UNLOCK" if result == "GRANTED" else "KEEP_LOCKED",
        "execution_status": row["execution_status"] or "NOT_EXECUTED",
    }
    if history:
        data["employee_id"] = row["employee_id"]
    return data


def _list_events(conn: sqlite3.Connection, payload: dict) -> dict:
    page = 1 if payload.get("page") in (None, "") else _number(payload["page"], "page", 1, 100000)
    size = 20 if payload.get("page_size") in (None, "") else _number(payload["page_size"], "page_size", 1, 100)
    start = _day(payload.get("date_from"), "date_from")
    end = _day(payload.get("date_to"), "date_to")
    if start and end and start > end:
        raise ResponseError("VALIDATION_ERROR", "date_from must be on or before date_to")

    clauses = []
    args = []
    # event_time is always local ISO +07:00. Preserve the time index by
    # comparing strings, including fractional seconds on the final day.
    if start:
        clauses.append("a.event_time >= ?")
        args.append(start)
    if end:
        clauses.append("a.event_time < ?")
        args.append(end + "T24")
    if payload.get("employee_id") is not None:
        emp_id = _number(payload["employee_id"], "employee_id")
        if not conn.execute("SELECT 1 FROM employees WHERE employee_id=?", (emp_id,)).fetchone():
            raise ResponseError("EMPLOYEE_NOT_FOUND", "Employee does not exist")
        clauses.append("a.employee_id = ?")
        args.append(emp_id)
    if payload.get("device_id") not in (None, ""):
        clauses.append("a.device_id = ?")
        args.append(_device(payload["device_id"]))
    if payload.get("access_result") not in (None, ""):
        result = str(payload["access_result"]).strip().upper()
        if result not in ("GRANTED", "DENIED"):
            raise ResponseError("VALIDATION_ERROR", "access_result must be GRANTED or DENIED")
        clauses.append("a.result = ?")
        args.append(result)

    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    total = conn.execute("SELECT COUNT(*) FROM access_events a" + where, args).fetchone()[0]
    rows = conn.execute(
        _EVENT_SELECT + where + " ORDER BY a.event_time DESC, a.rowid ASC LIMIT ? OFFSET ?",
        [*args, size, (page - 1) * size],
    )
    return {
        "items": [_event(row, history=True) for row in rows],
        "page": page, "page_size": size, "total": total,
    }


def _process(
    conn: sqlite3.Connection, event_id: str, device_id: str, finger_id: int,
    credential: sqlite3.Row | None, employee: sqlite3.Row | None, device: sqlite3.Row | None,
) -> dict:
    # A rejected attempt must be audited even when the device or slot is unknown.
    if device is None:
        reason = "DEVICE_NOT_FOUND"
    elif not device["active"]:
        reason = "DEVICE_INACTIVE"
    elif credential is None:
        reason = "FINGERPRINT_NOT_REGISTERED"
    elif not credential["active"]:
        reason = "FINGERPRINT_INACTIVE"
    elif employee is None:
        reason = "EMPLOYEE_NOT_FOUND"
    elif not employee["active"]:
        reason = "EMPLOYEE_INACTIVE"
    else:
        reason = "AUTHORIZED_FINGERPRINT"
    granted = reason == "AUTHORIZED_FINGERPRINT"
    # Reuse the employee snapshot checked above, including on inactive accounts.
    record = {
        "event_id": event_id,
        "device_id": device_id,
        "uid_normalized": f"FINGERPRINT:{finger_id}",
        "result": "GRANTED" if granted else "DENIED",
        "reason": reason,
        "event_time": _now(),
        "execution_status": "AUTHORIZED_PENDING_ACTUATOR" if granted else "NOT_EXECUTED",
        "matched_id": employee["matched_id"] if employee else None,
        "employee_code": employee["employee_code"] if employee else None,
        "full_name": employee["full_name"] if employee else None,
    }
    conn.execute(
        """INSERT INTO access_events
           (event_id, employee_id, device_id, uid_normalized, result, reason,
            event_time, command_id, execution_status)
           VALUES (:event_id, :matched_id, :device_id, :uid_normalized, :result, :reason,
                   :event_time, '', :execution_status)""",
        record,
    )
    return _event(record)


def handle(
    conn: sqlite3.Connection, action: str, payload: dict, request_id: str, settings: Settings
) -> dict:
    """Handle one action without committing or touching request_log."""
    if action == "access.list":
        return _list_events(conn, payload)
    if action not in ("fingerprints.bind", "fingerprints.resolve", "access.process_fingerprint"):
        raise ResponseError("ACTION_NOT_FOUND", "Unknown fingerprint action")

    device_id = _device(payload.get("device_id"))
    finger_id = _number(payload.get("finger_id"), "finger_id", 0, 999)
    event_id = None
    if action == "access.process_fingerprint":
        event_id = _uuid(payload.get("event_id"), "event_id")
        if event_id != request_id:
            raise ResponseError("VALIDATION_ERROR", "event_id must equal request_id")
        existing = conn.execute(_EVENT_SELECT + " WHERE a.event_id=?", (event_id,)).fetchone()
        if existing:
            if existing["device_id"] != device_id or existing["uid_normalized"] != f"FINGERPRINT:{finger_id}":
                raise ResponseError("EVENT_ID_CONFLICT", "event_id is already associated with another access request")
            return _event(existing)

    credential = conn.execute(
        "SELECT * FROM fingerprint_credentials WHERE device_id=? AND finger_id=?",
        (device_id, finger_id),
    ).fetchone()
    if action == "fingerprints.resolve":
        if credential is None:
            raise ResponseError("FINGERPRINT_NOT_REGISTERED", "Fingerprint ID is not registered for this device")
        if not credential["active"]:
            raise ResponseError("FINGERPRINT_INACTIVE", "Fingerprint credential is inactive")

    employee_id = credential["employee_id"] if credential else None
    if action == "fingerprints.bind":
        employee_id = _number(payload.get("employee_id"), "employee_id")
    employee = None
    if employee_id is not None:
        employee = conn.execute(
            """SELECT employee_id AS matched_id, employee_code, full_name, active
               FROM employees WHERE employee_id=?""",
            (employee_id,),
        ).fetchone()
    device = conn.execute("SELECT active FROM devices WHERE device_id=?", (device_id,)).fetchone()

    if event_id is not None:
        return _process(conn, event_id, device_id, finger_id, credential, employee, device)

    if employee is None:
        raise ResponseError("EMPLOYEE_NOT_FOUND", "Employee does not exist")
    if not employee["active"]:
        raise ResponseError("EMPLOYEE_INACTIVE", "Employee is inactive")
    if device is None:
        raise ResponseError("DEVICE_NOT_FOUND", "Device does not exist")
    if not device["active"]:
        raise ResponseError("DEVICE_INACTIVE", "Device is inactive")

    if action == "fingerprints.resolve":
        return {**credential, "active": True, "employee": _identity(employee)}
    if credential:
        if credential["employee_id"] != employee_id:
            raise ResponseError(
                "FINGERPRINT_SLOT_CONFLICT", "This device fingerprint slot is already bound to another employee"
            )
        if not credential["active"]:
            conn.execute(
                "UPDATE fingerprint_credentials SET active=1 WHERE credential_id=?",
                (credential["credential_id"],),
            )
        return {**credential, "active": True}

    created = {
        "credential_id": _uuid(request_id, "credential_id"),
        "employee_id": employee_id,
        "device_id": device_id,
        "finger_id": finger_id,
        "active": True,
        "created_at": _now(),
    }
    conn.execute(
        """INSERT INTO fingerprint_credentials
           (credential_id, employee_id, device_id, finger_id, active, created_at)
           VALUES (:credential_id, :employee_id, :device_id, :finger_id, :active, :created_at)""",
        created,
    )
    return created
