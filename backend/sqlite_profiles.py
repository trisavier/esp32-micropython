"""Employee, device and face actions within the caller's SQLite transaction."""

from __future__ import annotations

import base64
import binascii
from datetime import datetime, timedelta, timezone
import re
import sqlite3
from typing import Any
from uuid import UUID

from backend.config import Settings
from backend.sheets_repository import SheetsRepositoryResponseError as ResponseError


_VN = timezone(timedelta(hours=7))


def _now() -> str:
    return datetime.now(_VN).isoformat(timespec="milliseconds")


def _text(value: Any, field: str, limit: int) -> str:
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
        raise ResponseError("VALIDATION_ERROR", f"{field} must contain 1 to {limit} characters")
    return value.strip()


def _positive(value: Any, field: str, maximum: int = 2**63 - 1) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value.strip()):
        value = int(value)
    if type(value) is not int or not 1 <= value <= maximum:
        raise ResponseError("VALIDATION_ERROR", f"{field} must be between 1 and {maximum}")
    return value


def _active(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ResponseError("VALIDATION_ERROR", "active must be a boolean")
    return value


def _status(value: Any) -> str:
    status = str(value).strip().upper()
    if status not in {"ONLINE", "OFFLINE", "UNKNOWN"}:
        raise ResponseError("VALIDATION_ERROR", "status must be ONLINE, OFFLINE, or UNKNOWN")
    return status


def _uuid(value: Any, field: str) -> str:
    text = str(value).strip().lower()
    try:
        parsed = UUID(text)
    except ValueError:
        parsed = None
    if parsed is None or parsed.version != 4 or str(parsed) != text:
        raise ResponseError("VALIDATION_ERROR", f"{field} must be a UUID v4")
    return text


def _embedding(value: Any) -> str:
    text = _text(value, "embedding_base64", 2732)
    try:
        raw = base64.b64decode(text, validate=True)
    except (ValueError, binascii.Error):
        raw = b""
    # SFace and ArcFace serialize 128 and 512 float32 values respectively.
    if len(text) not in (684, 2732) or len(raw) not in (512, 2048):
        raise ResponseError("VALIDATION_ERROR", "embedding_base64 has an invalid encoded length or format")
    return text


def _employee(row: sqlite3.Row) -> dict:
    return {
        "id": row["employee_id"], "employee_code": row["employee_code"].strip(),
        "full_name": row["full_name"].strip(), "active": bool(row["active"]),
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _device(row: sqlite3.Row) -> dict:
    return {
        "device_id": row["device_id"], "name": row["name"].strip(),
        "active": bool(row["active"]), "last_seen_at": row["last_seen_at"] or None,
        "firmware_version": (row["firmware_version"] or "").strip() or None,
        "status": _status(row["status"]),
    }


def _get_employee(conn: sqlite3.Connection, employee_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM employees WHERE employee_id = ?", (employee_id,)).fetchone()
    if row is None:
        raise ResponseError("EMPLOYEE_NOT_FOUND", "Employee does not exist")
    return row


def _list(conn: sqlite3.Connection, action: str, payload: dict) -> dict:
    page = payload.get("page")
    size = payload.get("page_size")
    page = _positive(1 if page in (None, "") else page, "page", 100000)
    size = _positive(20 if size in (None, "") else size, "page_size", 100)
    conditions, params = [], []
    if payload.get("active") is not None:
        conditions.append("active = ?")
        params.append(_active(payload["active"]))
    if action == "employees.list":
        table, order, serialize = "employees", "employee_code COLLATE NOCASE, employee_id", _employee
        search = str(payload.get("search") or "").strip().lower()
        if search:
            # SQLite lower() only folds ASCII. instr() treats % and _ as literal text.
            conn.create_function("sa_lower", 1, str.lower, deterministic=True)
            conditions.append("(instr(sa_lower(employee_code), ?) OR instr(sa_lower(full_name), ?))")
            params.extend((search, search))
    else:
        table, order, serialize = "devices", "device_id", _device
        if payload.get("status") not in (None, ""):
            conditions.append("status = ?")
            params.append(_status(payload["status"]))
    # Identifiers and conditions above are fixed literals. Bind every supplied value.
    source = table + (" WHERE " + " AND ".join(conditions) if conditions else "")
    total = conn.execute(f"SELECT COUNT(*) FROM {source}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT * FROM {source} ORDER BY {order} LIMIT ? OFFSET ?",
        (*params, size, (page - 1) * size),
    )
    return {"items": [serialize(row) for row in rows], "page": page, "page_size": size, "total": total}


def _create_employee(conn: sqlite3.Connection, payload: dict) -> dict:
    code = _text(payload.get("employee_code"), "employee_code", 32)
    name = _text(payload.get("full_name"), "full_name", 150)
    active = _active(payload.get("active", True))
    conn.create_function("sa_lower", 1, str.lower, deterministic=True)
    if conn.execute(
        "SELECT 1 FROM employees WHERE sa_lower(trim(employee_code)) = ?", (code.lower(),)
    ).fetchone():
        raise ResponseError("EMPLOYEE_CODE_EXISTS", f"Employee code '{code}' already exists")
    now = _now()
    cursor = conn.execute(
        """INSERT INTO employees (employee_code, full_name, active, active_face_enrollment_id,
                                  created_at, updated_at) VALUES (?, ?, ?, NULL, ?, ?)""",
        (code, name, active, now, now),
    )
    return _employee(_get_employee(conn, cursor.lastrowid))


def _replace_faces(conn: sqlite3.Connection, employee: sqlite3.Row, payload: dict) -> dict:
    employee_id = employee["employee_id"]
    enrollment_id = _uuid(payload.get("enrollment_id"), "enrollment_id")
    model = _text(payload.get("model_name"), "model_name", 80)
    profiles = payload.get("profiles")
    if not isinstance(profiles, list) or not 3 <= len(profiles) <= 5:
        raise ResponseError("VALIDATION_ERROR", "profiles must contain between 3 and 5 embeddings")
    if not employee["active"]:
        raise ResponseError("EMPLOYEE_INACTIVE", "Employee is inactive")
    if conn.execute("SELECT 1 FROM face_profiles WHERE enrollment_id = ?", (enrollment_id,)).fetchone():
        raise ResponseError("ENROLLMENT_ID_EXISTS", "enrollment_id already exists")

    now = _now()
    rows = []
    indexes, ids = set(), set()
    for profile in profiles:
        if not isinstance(profile, dict):
            raise ResponseError("VALIDATION_ERROR", "profile must be an object")
        profile_id = _uuid(profile.get("profile_id"), "profile_id")
        index = _positive(profile.get("profile_index"), "profile_index", len(profiles))
        if index in indexes:
            raise ResponseError("VALIDATION_ERROR", "profile_index values must uniquely cover the enrollment batch")
        if profile_id in ids or conn.execute(
            "SELECT 1 FROM face_profiles WHERE profile_id = ?", (profile_id,)
        ).fetchone():
            raise ResponseError("PROFILE_ID_EXISTS", "profile_id already exists")
        indexes.add(index)
        ids.add(profile_id)
        rows.append((profile_id, enrollment_id, employee_id, index,
                     _embedding(profile.get("embedding_base64")), model, now))

    conn.executemany(
        """INSERT INTO face_profiles (profile_id, enrollment_id, employee_id, profile_index,
                                      embedding_base64, model_name, created_at, drive_file_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, '')""",
        rows,
    )
    conn.execute(
        "UPDATE employees SET active_face_enrollment_id = ?, updated_at = ? WHERE employee_id = ?",
        (enrollment_id, now, employee_id),
    )
    return {"employee_id": employee_id, "enrollment_id": enrollment_id, "model_name": model,
            "accepted_images": len(rows), "profile_active": True}


def handle(
    conn: sqlite3.Connection,
    action: str,
    payload: dict[str, Any],
    request_id: str,
    settings: Settings,
) -> dict[str, Any]:
    """Use the Apps Script action contract. Transactions and replay belong to the repository."""
    if action in ("employees.list", "devices.list"):
        return _list(conn, action, payload)
    if action == "employees.create":
        return _create_employee(conn, payload)
    if action == "devices.get":
        device_id = _text(payload.get("device_id"), "device_id", 64)
        row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        if row is None:
            raise ResponseError("DEVICE_NOT_FOUND", "Device does not exist")
        return _device(row)
    if action == "faces.list_active":
        model = _text(payload.get("model_name"), "model_name", 80)
        rows = conn.execute(
            """SELECT p.profile_id, p.enrollment_id, p.employee_id, p.profile_index,
                      p.embedding_base64, p.model_name
               FROM employees e JOIN face_profiles p
                 ON p.employee_id = e.employee_id AND p.enrollment_id = e.active_face_enrollment_id
               WHERE e.active = 1 AND p.model_name = ?
               ORDER BY p.employee_id, p.profile_index""",
            (model,),
        )
        items = [dict(row) for row in rows]
        return {"items": items, "total": len(items)}

    if action not in ("employees.get", "employees.update", "faces.replace", "faces.delete"):
        raise ResponseError("ACTION_NOT_FOUND", f"Unknown action: {action}")
    employee_id = _positive(payload.get("employee_id"), "employee_id")
    row = _get_employee(conn, employee_id)
    if action == "employees.get":
        return _employee(row)
    if action == "employees.update":
        if not ("full_name" in payload or "active" in payload):
            raise ResponseError("VALIDATION_ERROR", "At least one of full_name or active is required")
        name = _text(payload.get("full_name", row["full_name"]), "full_name", 150)
        active = _active(payload.get("active", bool(row["active"])))
        conn.execute("UPDATE employees SET full_name = ?, active = ?, updated_at = ? WHERE employee_id = ?",
                     (name, active, _now(), employee_id))
        return _employee(_get_employee(conn, employee_id))
    if action == "faces.replace":
        return _replace_faces(conn, row, payload)

    # Clear the active pointer only. Retain previous batches for audit and replay.
    enrollment_id = row["active_face_enrollment_id"]
    deleted = 0
    if enrollment_id:
        deleted = conn.execute(
            "SELECT COUNT(*) FROM face_profiles WHERE employee_id = ? AND enrollment_id = ?",
            (employee_id, enrollment_id),
        ).fetchone()[0]
        conn.execute(
            "UPDATE employees SET active_face_enrollment_id = NULL, updated_at = ? WHERE employee_id = ?",
            (_now(), employee_id),
        )
    return {"employee_id": employee_id, "deleted_profiles": deleted}
