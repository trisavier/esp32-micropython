"""Local SQLite admin operations with a verified backup and audit trail."""
from __future__ import annotations

from datetime import date, datetime
import json
import sqlite3
from uuid import uuid4

from backend.sheets_repository import SheetsRepositoryConnectionError
from backend.sqlite_admin import backup_database
from backend.sqlite_repository import LOCAL_TZ, SQLiteRepository

_ACTION = "attendance.reset_today"


class ResetError(Exception):
    def __init__(self, code: str, message: str, status_code: int):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def was_reset(conn: sqlite3.Connection, event_id: str) -> bool:
    """Check the exact deleted IDs so retrying a lost response cannot undo a reset."""
    return conn.execute(
        """SELECT 1 FROM request_log
           WHERE action = ? AND EXISTS (
               SELECT 1 FROM json_each(response_json, '$.deleted_ids') WHERE value = ?
           ) LIMIT 1""",
        (_ACTION, event_id),
    ).fetchone() is not None


def _now() -> datetime:
    return datetime.now(LOCAL_TZ)


def delete_employee(
    repository: SQLiteRepository, *, employee_id: int, employee_code: str, updated_at: datetime,
) -> dict:
    """Remove enrollments without erasing history or reassigning an AS608 slot."""
    try:
        with repository.transaction(write=True) as conn:
            row = conn.execute(
                """SELECT employee_code, updated_at, active FROM employees WHERE employee_id=?""",
                (employee_id,),
            ).fetchone()
            if row is None:
                raise ResetError("EMPLOYEE_NOT_FOUND", "Không tìm thấy nhân viên. Hãy tải lại danh sách.", 404)
            if (not row["active"] or row["employee_code"].strip() != employee_code
                    or datetime.fromisoformat(row["updated_at"]) != updated_at):
                raise ResetError("EMPLOYEE_CHANGED", "Hồ sơ đã thay đổi. Hãy tải lại danh sách và kiểm tra.", 409)

            # Preserve the employee FK for reports. A sensor may still contain the
            # old template, so keep its slot reserved even if it was never used.
            archive = bool(conn.execute(
                """SELECT EXISTS(SELECT 1 FROM attendance_events WHERE employee_id=?1)
                       OR EXISTS(SELECT 1 FROM access_events WHERE employee_id=?1)
                       OR EXISTS(SELECT 1 FROM fingerprint_credentials WHERE employee_id=?1)""",
                (employee_id,),
            ).fetchone()[0])
            now, request_id = _now(), str(uuid4())
            target = (repository.path.parent / "backups" / "before-employee-delete"
                      / f"employee-{employee_id}-{now:%Y%m%d-%H%M%S}-{request_id}.sqlite3")
            try:
                counts = backup_database(repository.path, target)
                if not target.is_file() or not counts["employees"]:
                    raise ValueError("Incomplete backup")
            except Exception:
                raise ResetError("BACKUP_FAILED", "Không thể sao lưu. Chưa xóa nhân viên.", 500) from None

            removed = conn.execute("DELETE FROM face_profiles WHERE employee_id=?", (employee_id,)).rowcount
            revoked = conn.execute(
                "UPDATE fingerprint_credentials SET active=0 WHERE employee_id=? AND active=1", (employee_id,)
            ).rowcount
            timestamp = now.isoformat(timespec="milliseconds")
            if archive:
                changed = conn.execute(
                    """UPDATE employees SET active=0, active_face_enrollment_id=NULL, updated_at=?
                       WHERE employee_id=?""", (timestamp, employee_id),
                )
            else:
                changed = conn.execute("DELETE FROM employees WHERE employee_id=?", (employee_id,))
            if changed.rowcount != 1:
                raise sqlite3.IntegrityError("Employee deletion failed")
            result = {
                "employee_id": employee_id, "archived": archive, "deleted_profiles": removed,
                "revoked_fingerprints": revoked, "backup_file": target.name,
            }
            audit = conn.execute(
                "INSERT INTO request_log(request_id,action,response_json,created_at) VALUES (?,?,?,?)",
                (request_id, "employees.delete", json.dumps(result), timestamp),
            )
            if audit.rowcount != 1:
                raise sqlite3.IntegrityError("Missing deletion audit")
            return result
    except (SheetsRepositoryConnectionError, OSError, ValueError):
        raise ResetError("DELETE_FAILED", "Không thể xóa nhân viên. Hãy tải lại danh sách và thử lại.", 500) from None


def _check_day(day: date) -> datetime:
    now = _now()
    if now.date() != day:
        raise ResetError("DATE_CHANGED", "Chỉ được đặt lại chấm công hôm nay. Hãy tải lại bảng.", 409)
    return now


def reset_today(
    repository: SQLiteRepository, *, employee_id: int, attendance_date: date,
    scope: str, event_ids: list[str],
) -> dict:
    """Validate the whole day, back up the committed state, then delete and audit atomically."""
    if scope not in ("CHECK_OUT", "ALL"):
        raise ResetError("INVALID_SCOPE", "Phạm vi đặt lại chấm công không hợp lệ.", 422)

    try:
        with repository.transaction(write=True) as conn:
            now = _check_day(attendance_date)
            day = attendance_date.isoformat()
            rows = conn.execute(
                """SELECT event_id, attendance_action FROM attendance_events
                   WHERE employee_id = ? AND attendance_date = ? ORDER BY attendance_action""",
                (employee_id, day),
            ).fetchall()
            if not rows or len(event_ids) != len(rows) or set(event_ids) != {r["event_id"] for r in rows}:
                raise ResetError(
                    "ATTENDANCE_CHANGED", "Dữ liệu chấm công đã thay đổi. Hãy tải lại bảng và kiểm tra.", 409
                )
            deleted = [r["event_id"] for r in rows if scope == "ALL" or r["attendance_action"] == scope]
            if not deleted:
                raise ResetError("NO_CHECK_OUT", "Nhân viên chưa có lượt ra hôm nay.", 409)

            request_id = str(uuid4())
            target = (repository.path.parent / "backups" / "before-attendance-reset"
                      / f"attendance-{now:%Y%m%d-%H%M%S}-{request_id}.sqlite3")
            try:
                # The independent backup reader sees the same committed snapshot:
                # BEGIN IMMEDIATE has excluded other writers and we have not written yet.
                counts = backup_database(repository.path, target)
                if not target.is_file() or counts["attendance_events"] < len(rows):
                    raise ValueError("Incomplete backup")
            except Exception:
                raise ResetError("BACKUP_FAILED", "Không thể tạo bản sao lưu. Chưa xóa dữ liệu.", 500) from None

            now = _check_day(attendance_date)  # A slow backup may cross midnight.
            changed = conn.execute(
                """DELETE FROM attendance_events WHERE employee_id = ? AND attendance_date = ?
                   AND (? = 'ALL' OR attendance_action = 'CHECK_OUT')""",
                (employee_id, day, scope),
            )
            if changed.rowcount != len(deleted):
                raise sqlite3.IntegrityError("Incomplete deletion")

            result = {"deleted_count": len(deleted), "backup_file": target.name, "deleted_ids": deleted}
            audit = {**result, "employee_id": employee_id, "attendance_date": day, "scope": scope}
            recorded = conn.execute(
                "INSERT INTO request_log(request_id, action, response_json, created_at) VALUES (?,?,?,?)",
                (request_id, _ACTION, json.dumps(audit), now.isoformat(timespec="milliseconds")),
            )
            if recorded.rowcount != 1:
                raise sqlite3.IntegrityError("Missing reset audit")
            return result
    except (SheetsRepositoryConnectionError, OSError):
        raise ResetError("RESET_FAILED", "Không thể đặt lại chấm công. Hãy tải lại bảng và thử lại.", 500) from None
