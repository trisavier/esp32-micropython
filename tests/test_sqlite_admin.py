"""SQLite cutover, snapshot validation, backups and no Google calls."""
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.config import get_settings
from backend.sqlite_admin import SOURCE, backup_database, daily_backup, import_snapshot, verify
from backend.sqlite_repository import initialize_database, open_database
from backend.storage import _configured_repository


class SQLiteAdminTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.db = self.folder / "local.sqlite3"
        self.settings = replace(
            get_settings(), storage_backend="sqlite", sqlite_path=self.db,
            apps_script_url="", apps_script_token=""
        )

    def make_snapshot(self):
        empty = self.folder / "blank.sqlite3"
        initialize_database(empty)
        with closing(open_database(empty)) as conn:
            data = {
                name: [[row["name"] for row in conn.execute(f"PRAGMA table_info({table})")]]
                for name, table in SOURCE.items()
            }
        data["Devices"].append(["esp32-s3-cam-01", "ESP32", True, "", "", "OFFLINE"])
        stamp = "2026-12-24T00:26:59.050+07:00"
        data["Employees"].append([12, "NV12", "Demo", True, "", stamp, stamp])
        data["AttendanceEvents"].append([
            "ca78bcd8-1c6b-42e8-a329-6bdff610d7e7", 12, "esp32-s3-cam-01",
            "face", "CHECK_IN", 0.75, stamp, 46380, 0, 0
        ])
        return data

    def test_missing_file_cannot_silently_create_an_empty_production_database(self):
        with self.assertRaises(FileNotFoundError):
            _configured_repository(self.settings)
        self.assertFalse(self.db.exists())

    def test_import_preserves_ids_dates_and_rolls_forward_autoincrement(self):
        source = self.folder / "data.json"
        source.write_text(json.dumps(self.make_snapshot()), encoding="utf-8")
        self.assertEqual(1, import_snapshot(source, self.db)["attendance_events"])
        with self.assertRaises(FileExistsError):
            import_snapshot(source, self.db)
        with patch("backend.sheets_repository.urlopen", side_effect=AssertionError("Unexpected Google call")):
            repo = _configured_repository(self.settings)
            events = repo.list_attendance(date_from="2026-12-24", date_to="2026-12-24")
            self.assertEqual(1, events["total"])
            self.assertIsNone(events["items"][0]["working_minutes"])
            self.assertEqual(12, events["items"][0]["employee_id"])
            self.assertEqual(13, repo.create_employee(employee_code="NV13", full_name="Next")["id"])

    def test_missing_foreign_key_and_wrong_schema_publish_nothing(self):
        source = self.folder / "bad.json"
        data = self.make_snapshot()
        data["AttendanceEvents"][1][1] = 99
        source.write_text(json.dumps(data), encoding="utf-8")
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            import_snapshot(source, self.db)
        self.assertFalse(self.db.exists())
        data["Employees"][0][0] = "wrong_id"
        source.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            import_snapshot(source, self.db)
        self.assertFalse(self.db.exists())

    def test_backup_contains_committed_wal_data_and_never_overwrites_manual_copy(self):
        initialize_database(self.db)
        repo = _configured_repository(self.settings)
        target = self.folder / "manual.sqlite3"
        with closing(open_database(self.db)) as open_connection:
            repo.create_employee(employee_code="E1", full_name="Demo")
            self.assertEqual("wal", open_connection.execute("PRAGMA journal_mode").fetchone()[0])
            self.assertEqual(1, backup_database(self.db, target)["employees"])
            self.assertTrue(daily_backup(self.db))
            self.assertFalse(daily_backup(self.db))
        with self.assertRaises(FileExistsError):
            backup_database(self.db, target)
        with closing(open_database(target)) as copy:
            self.assertEqual(1, verify(copy)["employees"])
