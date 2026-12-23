"""Initialize, verify, import and back up the local attendance database."""
from __future__ import annotations

import argparse
import base64
from contextlib import closing
from datetime import date, datetime, timedelta
import json
import math
import os
from pathlib import Path
import sqlite3
import struct
from uuid import uuid4

from backend.config import get_settings
from backend.sqlite_repository import (
    LOCAL_TZ, TABLES, check_schema, initialize_database, open_database,
)

SOURCE = {
    "Employees": "employees",
    "Devices": "devices",
    "FaceProfiles": "face_profiles",
    "FingerprintCredentials": "fingerprint_credentials",
    "AttendanceEvents": "attendance_events",
    "AccessEvents": "access_events",
    "RequestLog": "request_log",
}


def _normalize(column, value):
    if value is None or value == "":
        return None
    if column == "active":
        if str(value).lower() not in {"true", "false", "1", "0"}:
            raise ValueError("Invalid active field")
        return int(str(value).lower() in {"true", "1"})
    if column == "attendance_date":
        if isinstance(value, (int, float)):
            return (date(1899, 12, 30) + timedelta(days=int(value))).isoformat()
        return date.fromisoformat(value[:10]).isoformat()
    if column in ("created_at", "updated_at", "last_seen_at", "event_time"):
        instant = datetime.fromisoformat(value)
        if instant.tzinfo is None:
            raise ValueError("Missing timestamp offset")
        return instant.astimezone(LOCAL_TZ).isoformat(timespec="milliseconds")
    if column == "response_json":
        if not isinstance(json.loads(value), dict):
            raise ValueError("Invalid replay data")
    if column == "embedding_base64":
        raw = base64.b64decode(value, validate=True)
        if len(raw) not in (512, 2048):
            raise ValueError("Unexpected embedding length")
        values = struct.unpack("<%df" % (len(raw) // 4), raw)
        if not math.isclose(sum(x*x for x in values), 1, abs_tol=0.001):
            raise ValueError("Invalid embedding norm")
    return value


def verify(conn: sqlite3.Connection) -> dict[str, int]:
    check_schema(conn)
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("SQLite integrity_check failed")
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("SQLite foreign_key_check failed")
    if conn.execute("""
        SELECT 1 FROM employees e WHERE e.active_face_enrollment_id IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM face_profiles f WHERE f.employee_id=e.employee_id
                        AND f.enrollment_id=e.active_face_enrollment_id)
    """).fetchone():
        raise ValueError("Employee refers to missing face enrollment")
    if conn.execute("""
        SELECT 1 FROM attendance_events WHERE attendance_date <> substr(event_time, 1, 10)
    """).fetchone():
        raise ValueError("Stored attendance day does not match local timestamp")
    return {name: conn.execute(f"SELECT count(*) FROM {name}").fetchone()[0] for name in TABLES}


def import_snapshot(source: Path, target: Path) -> dict[str, int]:
    """Accept a JSON object mapping the seven tab names to their unformatted rows."""
    snapshot = json.loads(source.read_text(encoding="utf-8-sig"))
    if set(snapshot) != set(SOURCE):
        raise ValueError("Expected exactly seven attendance worksheets")
    if target.exists():
        raise FileExistsError("Refusing to replace an existing database")
    # Build beside the target, keeping the live name inaccessible until all rows
    # have passed schema, referential and content checks.
    temp = target.with_name(target.name + ".importing")
    initialize_database(temp, seed=False)
    try:
        with closing(open_database(temp)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for name, table in SOURCE.items():
                header, *rows = snapshot[name]
                columns = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
                if header != columns:
                    raise ValueError(f"Unexpected headers in {name}")
                sql = f"INSERT INTO {table} VALUES (" + ",".join("?" for _ in columns) + ")"
                normalized = []
                for index, raw in enumerate(rows, 2):
                    if not raw or len(raw) > len(columns):
                        raise ValueError(f"Unexpected row in {name} at {index}")
                    values = raw + [None] * (len(columns) - len(raw))
                    record = tuple(_normalize(k, v) for k, v in zip(columns, values))
                    conn.execute(sql, record)
                    normalized.append(record)
                actual = [tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                if table == "employees":
                    normalized.sort(key=lambda r: r[0])
                if actual != normalized:
                    raise ValueError(f"Content mismatch in {name}")
            counts = verify(conn)
        # Last connection closed and WAL checkpointed. Use an exclusive link
        # rather than replacing a database created by another process.
        target.hardlink_to(temp)
        return counts
    finally:
        temp.unlink(missing_ok=True)


def backup_database(source: Path, target: Path) -> dict[str, int]:
    """Copy a consistent snapshot via SQLite, including committed WAL changes."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.touch(exist_ok=False)
    try:
        with closing(open_database(source)) as live, closing(open_database(target)) as backup:
            live.backup(backup)
            return verify(backup)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def daily_backup(source: Path, now: datetime | None = None) -> bool:
    """Keep one verified automatic snapshot per weekday, separate from manual copies."""
    day = (now or datetime.now(LOCAL_TZ)).astimezone(LOCAL_TZ).date()
    directory = source.parent / "backups" / "daily"
    slot = directory / f"{source.stem}-day-{day.isoweekday()}.sqlite3"
    if slot.is_file() and datetime.fromtimestamp(slot.stat().st_mtime, LOCAL_TZ).date() == day:
        return False
    staged = directory / f"{uuid4()}.tmp"
    try:
        backup_database(source, staged)
        os.replace(staged, slot)
    finally:
        staged.unlink(missing_ok=True)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=get_settings().sqlite_path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("verify")
    commands.add_parser("import-json").add_argument("source", type=Path)
    commands.add_parser("backup").add_argument("target", type=Path, nargs="?")
    args = parser.parse_args()
    if args.command == "init":
        initialize_database(args.db)
    if args.command == "import-json":
        print(import_snapshot(args.source, args.db))
        return
    if args.command == "backup":
        name = datetime.now(LOCAL_TZ).strftime("attendance-%Y%m%d-%H%M%S-%f.sqlite3")
        target = args.target or (args.db.parent / "backups" / name)
        print(backup_database(args.db, target))
        print("Verified backup:", target)
        return
    with closing(open_database(args.db)) as conn:
        print(verify(conn))


if __name__ == "__main__":
    main()
