"""Transactional attendance rules shared by face and fingerprint flows."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from mysql.connector import IntegrityError

from backend.config import get_settings
from backend.database import database_cursor
from backend.schemas import AttendanceEventInput, AttendanceHistoryFilters


VIETNAM_TIMEZONE = timezone(timedelta(hours=7), name="Asia/Ho_Chi_Minh")


class AttendanceServiceError(RuntimeError):
    """Base service error translated to the REST error envelope."""

    code = "INTERNAL_ERROR"
    status_code = 500


class AttendanceValidationError(AttendanceServiceError):
    code = "VALIDATION_ERROR"
    status_code = 422


class AttendanceEmployeeNotFoundError(AttendanceServiceError):
    code = "EMPLOYEE_NOT_FOUND"
    status_code = 404


class AttendanceEmployeeInactiveError(AttendanceServiceError):
    code = "EMPLOYEE_INACTIVE"
    status_code = 409


class AttendanceDeviceNotFoundError(AttendanceServiceError):
    code = "DEVICE_NOT_FOUND"
    status_code = 404


class AttendanceDeviceInactiveError(AttendanceServiceError):
    code = "DEVICE_INACTIVE"
    status_code = 409


class DuplicateAttendanceError(AttendanceServiceError):
    code = "DUPLICATE_ATTENDANCE"
    status_code = 409


class AttendanceAlreadyCompletedError(AttendanceServiceError):
    code = "ATTENDANCE_ALREADY_COMPLETED"
    status_code = 409


def _local_server_time(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(VIETNAM_TIMEZONE)
    if now.tzinfo is None:
        return now.replace(tzinfo=VIETNAM_TIMEZONE)
    return now.astimezone(VIETNAM_TIMEZONE)


def _aware_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=VIETNAM_TIMEZONE)
    return value.astimezone(VIETNAM_TIMEZONE)


def _as_float(value: Decimal | float | None) -> float | None:
    return float(value) if value is not None else None


def _load_event(
    cursor: Any,
    event_id: str,
    *,
    for_update: bool = False,
) -> dict[str, Any] | None:
    query = """
        SELECT a.event_id, a.employee_id, a.device_id, a.source,
               a.attendance_action, a.confidence, a.event_time,
               a.late_minutes, a.early_leave_minutes, a.working_minutes,
               e.employee_code, e.full_name
        FROM attendance_events AS a
        JOIN employees AS e ON e.id = a.employee_id
        WHERE a.event_id = %s
        """
    if for_update:
        query += " FOR UPDATE"
    cursor.execute(query, (event_id,))
    row = cursor.fetchone()
    if row is None:
        return None
    return {
        "event_id": row["event_id"],
        "employee": {
            "id": int(row["employee_id"]),
            "employee_code": row["employee_code"],
            "full_name": row["full_name"],
        },
        "device_id": row["device_id"],
        "source": row["source"],
        "attendance_action": row["attendance_action"],
        "confidence": _as_float(row["confidence"]),
        "event_time": _aware_datetime(row["event_time"]),
        "late_minutes": int(row["late_minutes"]),
        "early_leave_minutes": int(row["early_leave_minutes"]),
        "working_minutes": (
            int(row["working_minutes"])
            if row["working_minutes"] is not None
            else None
        ),
    }


def _minutes_between(later: datetime, earlier: datetime) -> int:
    return max(0, int((later - earlier).total_seconds() // 60))


def find_attendance_by_event_id(event_id: str) -> dict[str, Any] | None:
    """Return a committed event for idempotent upstream adapters."""
    with database_cursor() as cursor:
        return _load_event(cursor, event_id)


def process_attendance(
    payload: AttendanceEventInput,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Apply idempotency, duplicate, daily-action, and shift rules atomically."""
    event_id = str(payload.event_id)
    now_local = _local_server_time(now)
    event_time = now_local.replace(tzinfo=None)
    attendance_date = now_local.date()
    settings = get_settings()

    try:
        with database_cursor(commit=True) as cursor:
            existing = _load_event(cursor, event_id)
            if existing is not None:
                return existing

            cursor.execute(
                """
                SELECT id, employee_code, full_name, active
                FROM employees
                WHERE id = %s
                FOR UPDATE
                """,
                (payload.employee_id,),
            )
            employee = cursor.fetchone()
            if employee is None:
                raise AttendanceEmployeeNotFoundError(
                    f"Employee {payload.employee_id} does not exist"
                )
            if not employee["active"]:
                raise AttendanceEmployeeInactiveError(
                    f"Employee {payload.employee_id} is inactive"
                )

            # The first idempotency lookup is a fast path. Re-read with a
            # current locking read after serializing this employee so a
            # concurrent retry observes the transaction that just committed.
            existing = _load_event(cursor, event_id, for_update=True)
            if existing is not None:
                return existing

            cursor.execute(
                "SELECT device_id, active FROM devices WHERE device_id = %s",
                (payload.device_id,),
            )
            device = cursor.fetchone()
            if device is None:
                raise AttendanceDeviceNotFoundError(
                    f"Device {payload.device_id!r} does not exist"
                )
            if not device["active"]:
                raise AttendanceDeviceInactiveError(
                    f"Device {payload.device_id!r} is inactive"
                )

            cursor.execute(
                """
                SELECT event_time
                FROM attendance_events
                WHERE employee_id = %s
                ORDER BY event_time DESC
                LIMIT 1
                FOR UPDATE
                """,
                (payload.employee_id,),
            )
            latest = cursor.fetchone()
            if latest is not None:
                seconds_since_latest = int(
                    (event_time - latest["event_time"]).total_seconds()
                )
                if 0 <= seconds_since_latest < settings.duplicate_window_seconds:
                    raise DuplicateAttendanceError(
                        "Attendance already recorded within the duplicate window"
                    )

            cursor.execute(
                """
                SELECT attendance_action, event_time
                FROM attendance_events
                WHERE employee_id = %s AND attendance_date = %s
                ORDER BY event_time ASC
                FOR UPDATE
                """,
                (payload.employee_id, attendance_date),
            )
            daily_events = cursor.fetchall()

            if not daily_events:
                attendance_action = "CHECK_IN"
                shift_start = datetime.combine(attendance_date, settings.shift_start)
                late_minutes = _minutes_between(event_time, shift_start)
                early_leave_minutes = 0
                working_minutes = None
            elif len(daily_events) == 1 and daily_events[0]["attendance_action"] == "CHECK_IN":
                attendance_action = "CHECK_OUT"
                check_in_time = daily_events[0]["event_time"]
                if event_time < check_in_time:
                    raise AttendanceValidationError(
                        "Server time is earlier than today's CHECK_IN"
                    )
                shift_end = datetime.combine(attendance_date, settings.shift_end)
                late_minutes = 0
                early_leave_minutes = _minutes_between(shift_end, event_time)
                working_minutes = _minutes_between(event_time, check_in_time)
            else:
                raise AttendanceAlreadyCompletedError(
                    "Employee already has CHECK_IN and CHECK_OUT for this date"
                )

            cursor.execute(
                """
                INSERT INTO attendance_events (
                    event_id, employee_id, device_id, source,
                    attendance_action, confidence, event_time, attendance_date,
                    late_minutes, early_leave_minutes, working_minutes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    event_id,
                    payload.employee_id,
                    payload.device_id,
                    payload.source,
                    attendance_action,
                    payload.confidence,
                    event_time,
                    attendance_date,
                    late_minutes,
                    early_leave_minutes,
                    working_minutes,
                ),
            )
            created = _load_event(cursor, event_id)
            if created is None:
                raise RuntimeError("Attendance insert succeeded but row was not found")
            return created
    except IntegrityError as exc:
        with database_cursor() as cursor:
            existing = _load_event(cursor, event_id)
        if existing is not None:
            return existing
        if "uq_attendance_daily_action" in str(exc):
            raise AttendanceAlreadyCompletedError(
                "Employee already has this attendance action for the date"
            ) from exc
        raise


def list_attendance(filters: AttendanceHistoryFilters) -> dict[str, Any]:
    """Return contract-shaped attendance history with optional filters."""
    where_clauses: list[str] = []
    parameters: list[Any] = []

    with database_cursor() as cursor:
        if filters.employee_id is not None:
            cursor.execute(
                "SELECT id FROM employees WHERE id = %s",
                (filters.employee_id,),
            )
            if cursor.fetchone() is None:
                raise AttendanceEmployeeNotFoundError(
                    f"Employee {filters.employee_id} does not exist"
                )
            where_clauses.append("employee_id = %s")
            parameters.append(filters.employee_id)
        if filters.date_from is not None:
            where_clauses.append("attendance_date >= %s")
            parameters.append(filters.date_from)
        if filters.date_to is not None:
            where_clauses.append("attendance_date <= %s")
            parameters.append(filters.date_to)
        if filters.device_id is not None:
            where_clauses.append("device_id = %s")
            parameters.append(filters.device_id)
        if filters.source is not None:
            where_clauses.append("source = %s")
            parameters.append(filters.source)

        where_sql = (
            " WHERE " + " AND ".join(where_clauses) if where_clauses else ""
        )
        cursor.execute(
            f"SELECT COUNT(*) AS total FROM attendance_events{where_sql}",
            parameters,
        )
        total = int(cursor.fetchone()["total"])
        offset = (filters.page - 1) * filters.page_size
        cursor.execute(
            """
            SELECT event_id, employee_id, device_id, source,
                   attendance_action, confidence, event_time,
                   late_minutes, early_leave_minutes, working_minutes
            FROM attendance_events
            """
            + where_sql
            + " ORDER BY event_time DESC LIMIT %s OFFSET %s",
            [*parameters, filters.page_size, offset],
        )
        rows = cursor.fetchall()

    items = [
        {
            **row,
            "employee_id": int(row["employee_id"]),
            "confidence": _as_float(row["confidence"]),
            "event_time": _aware_datetime(row["event_time"]),
            "late_minutes": int(row["late_minutes"]),
            "early_leave_minutes": int(row["early_leave_minutes"]),
            "working_minutes": (
                int(row["working_minutes"])
                if row["working_minutes"] is not None
                else None
            ),
        }
        for row in rows
    ]
    return {
        "items": items,
        "page": filters.page,
        "page_size": filters.page_size,
        "total": total,
    }
