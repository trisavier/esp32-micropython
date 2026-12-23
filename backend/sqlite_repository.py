"""SQLite storage, with a short-lived connection per unit of work."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator

from backend.config import Settings, get_settings
from backend.sheets_repository import (
    RepositoryActions, SheetsRepositoryConnectionError, SheetsRepositoryResponseError,
    _normalize_request_id,
)

SCHEMA_VERSION = 1
LOCAL_TZ = timezone(timedelta(hours=7))
TABLES = (
    "employees", "devices", "face_profiles", "fingerprint_credentials",
    "attendance_events", "access_events", "request_log",
)
LOGGED = frozenset({
    "employees.create", "employees.update", "faces.replace", "faces.delete",
    "fingerprints.bind", "access.process_fingerprint",
})


def open_database(path: Path, *, create: bool = False) -> sqlite3.Connection:
    mode = "rwc" if create else "rw"
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode,
                           timeout=5, uri=True, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=FULL")
        return conn
    except BaseException:
        conn.close()
        raise


def check_schema(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if version != SCHEMA_VERSION or not set(TABLES).issubset(tables):
        raise RuntimeError("Invalid SQLite schema. Check SQLITE_PATH or restore the backup.")


def initialize_database(path: Path, *, seed: bool = True) -> None:
    """Build a new database exclusively, never overwrite an existing one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    schema = Path(__file__).with_name("sqlite_schema.sql").read_text(encoding="utf-8")
    path.touch(exist_ok=False)
    try:
        with closing(open_database(path)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("BEGIN IMMEDIATE;\n" + schema)
            if seed:
                conn.execute(
                    "INSERT INTO devices(device_id, name, active, status) VALUES (?,?,1,'OFFLINE')",
                    ("esp32-s3-cam-01", "ESP32-S3-CAM"),
                )
            conn.commit()
            check_schema(conn)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


class SQLiteRepository(RepositoryActions):
    def __init__(self, settings: Settings | None = None, *, create: bool = True):
        self.settings = settings or get_settings()
        self.path = self.settings.sqlite_path
        if create and not self.path.exists():
            initialize_database(self.path)
        if not self.path.is_file():
            raise FileNotFoundError("SQLite database is missing. Restore it or run the explicit init command.")
        with closing(open_database(self.path)) as conn:
            check_schema(conn)
            conn.execute("PRAGMA journal_mode=WAL")

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        # Take the writer lock before testing replay, authorization or daily limits.
        try:
            with closing(open_database(self.path)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield conn
        except sqlite3.Error as exc:
            raise SheetsRepositoryConnectionError(
                "Local database error: " + getattr(exc, "sqlite_errorname", "SQLITE_ERROR")
            ) from exc

    def request(self, action: str, payload: dict[str, Any] | None = None, *,
                request_id: str | None = None) -> Any:
        payload = payload or {}
        rid = _normalize_request_id(request_id)
        logged = action in LOGGED
        with self.transaction(write=logged or action == "attendance.process") as conn:
            if action in ("health", "setup.verify"):
                check_schema(conn)
                return {"status": "ok", "storage_backend": "sqlite", "schema_version": SCHEMA_VERSION}
            if logged:
                replay = conn.execute(
                    "SELECT action, response_json FROM request_log WHERE request_id=?", (rid,)
                ).fetchone()
                if replay is not None:
                    if replay["action"] != action:
                        raise SheetsRepositoryResponseError("REQUEST_ID_CONFLICT", "Request ID already used")
                    result = json.loads(replay["response_json"])
                    if action == "access.process_fingerprint" and (
                        result.get("device_id") != payload.get("device_id") or
                        result.get("finger_id") != payload.get("finger_id") or
                        payload.get("event_id") != rid
                    ):
                        raise SheetsRepositoryResponseError("EVENT_ID_CONFLICT", "Access event ID already used")
                    return result

            group = action.partition(".")[0]
            if group in ("employees", "devices", "faces"):
                from backend.sqlite_profiles import handle
            elif group == "attendance":
                from backend.sqlite_attendance import handle
            elif group in ("fingerprints", "access"):
                from backend.sqlite_access import handle
            else:
                raise SheetsRepositoryResponseError("ACTION_NOT_FOUND", "Unknown storage operation")
            result = handle(conn, action, payload, rid, self.settings)
            if logged:
                conn.execute(
                    "INSERT INTO request_log(request_id,action,response_json,created_at) VALUES (?,?,?,?)",
                    (rid, action, json.dumps(result, ensure_ascii=False, separators=(",", ":")),
                     datetime.now(LOCAL_TZ).isoformat(timespec="milliseconds")),
                )
            return result
