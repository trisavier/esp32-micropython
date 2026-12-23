"""Exercise resets and the backup reader on isolated on-disk SQLite databases."""

from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend.config import get_settings
from backend.sqlite_admin import backup_database
from backend.sqlite_repository import SQLiteRepository
from backend.sqlite_reset import ResetError, reset_today, was_reset


class SQLiteResetTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.settings = replace(get_settings(), storage_backend="sqlite",
                                sqlite_path=directory / "test.sqlite3", duplicate_window_seconds=45)
        self.repo = SQLiteRepository(self.settings)
        self.backups = directory / "backups" / "before-attendance-reset"
        self.employee = self.repo.create_employee(employee_code="TEST01", full_name="Test A")["id"]
        self.now = datetime.fromisoformat("2026-11-13T00:10:00+07:00")
        self.clock = self.enterContext(patch("backend.sqlite_reset._now", return_value=self.now))

    def scan(self, *, employee=None, minutes=0):
        event_id = str(uuid4())
        with patch("backend.sqlite_attendance._now", return_value=self.now + timedelta(minutes=minutes)):
            self.repo.process_attendance(
                event_id=event_id, employee_id=employee or self.employee,
                device_id="esp32-s3-cam-01", source="face", confidence=0.92,
            )
        return event_id

    def reset(self, ids, scope="ALL", day=None):
        return reset_today(self.repo, employee_id=self.employee, attendance_date=day or self.now.date(),
                           scope=scope, event_ids=ids)

    def assert_failure(self, code, ids, *, status=409, **kwargs):
        with self.assertRaises(ResetError) as caught:
            self.reset(ids, **kwargs)
        self.assertEqual((status, code), (caught.exception.status_code, caught.exception.code))
        self.assertNotIn("sensitive", str(caught.exception))
        self.assertNotIn(str(self.repo.path), str(caught.exception))

    def audit(self, repo=None):
        with (repo or self.repo).transaction() as conn:
            return [json.loads(row[0]) for row in conn.execute(
                "SELECT response_json FROM request_log WHERE action='attendance.reset_today'"
            )]

    def test_checkout_backed_up_before_deletion_while_writers_are_excluded(self):
        first, second = self.scan(minutes=-3), self.scan()
        attempts = []

        def backup_while_locked(source, target):
            with closing(sqlite3.connect(source, timeout=0)) as writer:
                with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                    writer.execute("BEGIN IMMEDIATE")
            attempts.append(target)
            return backup_database(source, target)

        with patch("backend.sqlite_reset.backup_database", side_effect=backup_while_locked):
            result = self.reset([second, first], scope="CHECK_OUT")
        self.assertEqual(1, result["deleted_count"])
        self.assertEqual([second], result["deleted_ids"])
        self.assertEqual([self.backups / result["backup_file"]], attempts)
        self.assertEqual(self.backups, attempts[0].parent)
        snapshot = SQLiteRepository(replace(self.settings, sqlite_path=attempts[0]), create=False)
        self.assertEqual(2, snapshot.list_attendance()["total"])
        self.assertIsNotNone(snapshot.find_attendance_by_event_id(second))
        self.assertEqual([], self.audit(snapshot))
        self.assertIsNotNone(self.repo.find_attendance_by_event_id(first))
        self.assertIsNone(self.repo.find_attendance_by_event_id(second))
        self.assertEqual([{**result, "employee_id": self.employee, "attendance_date": "2026-11-13",
                           "scope": "CHECK_OUT"}], self.audit())
        with self.repo.transaction() as conn:
            self.assertTrue(was_reset(conn, second))
            for unrelated in (first, second[:-1], result["backup_file"], "CHECK_OUT"):
                self.assertFalse(was_reset(conn, unrelated))

    def test_reset_all_is_scoped_and_repeated_reset_gets_unique_backup(self):
        other = self.repo.create_employee(employee_code="TEST02", full_name="Test B")["id"]
        yesterday, another = self.scan(minutes=-60), self.scan(employee=other)
        first, second = self.scan(minutes=-3), self.scan()
        result = self.reset([second, first])
        self.assertEqual(2, result["deleted_count"])
        self.assertEqual([first, second], result["deleted_ids"])
        self.assert_failure("ATTENDANCE_CHANGED", [first, second])
        replacement = self.scan()
        single = self.reset([replacement])
        self.assertEqual([replacement], single["deleted_ids"])
        self.assertNotEqual(single["backup_file"], result["backup_file"])
        self.assertEqual(2, len(list(self.backups.glob("*.sqlite3"))))
        self.assertEqual(2, len(self.audit()))
        self.assertEqual(2, self.repo.list_attendance()["total"])
        for kept in (yesterday, another):
            self.assertIsNotNone(self.repo.find_attendance_by_event_id(kept))
        with self.repo.transaction() as conn:
            for removed in (first, second, replacement):
                self.assertTrue(was_reset(conn, removed))

    def test_reject_stale_day_incomplete_or_wrong_ids_and_invalid_scope_before_backup(self):
        self.assert_failure("ATTENDANCE_CHANGED", [])
        first = self.scan(minutes=-3)
        self.assert_failure("NO_CHECK_OUT", [first], scope="CHECK_OUT")
        self.assert_failure("INVALID_SCOPE", [first], scope="CHECK_IN", status=422)
        for delta in (-1, 1):
            self.assert_failure("DATE_CHANGED", [first], day=self.now.date() + timedelta(days=delta))
        second = self.scan()
        for ids in ([first], [second], [first, first], [first, str(uuid4())], [first, second, second]):
            self.assert_failure("ATTENDANCE_CHANGED", ids, scope="CHECK_OUT")
        self.assertFalse(self.backups.exists())
        self.assertEqual(2, self.repo.list_attendance()["total"])
        self.assertEqual([], self.audit())

    def test_backup_failure_or_midnight_during_backup_prevents_delete(self):
        first = self.scan()
        with patch("backend.sqlite_reset.backup_database", side_effect=OSError("sensitive path")):
            self.assert_failure("BACKUP_FAILED", [first], status=500)
        self.clock.side_effect = [self.now, self.now + timedelta(days=1)]
        self.assert_failure("DATE_CHANGED", [first])
        self.assertIsNotNone(self.repo.find_attendance_by_event_id(first))
        self.assertEqual([], self.audit())

    def test_delete_or_audit_failure_rolls_back_both_events(self):
        ids = [self.scan(minutes=-3), self.scan()]
        for target in ("DELETE ON attendance_events", "INSERT ON request_log"):
            with self.subTest(target=target):
                with self.repo.transaction(write=True) as conn:
                    conn.execute(f"""CREATE TRIGGER fail_reset BEFORE {target}
                                     BEGIN SELECT RAISE(ABORT, 'sensitive details'); END""")
                self.assert_failure("RESET_FAILED", ids, status=500)
                self.assertEqual(2, self.repo.list_attendance()["total"])
                self.assertEqual([], self.audit())
                with self.repo.transaction(write=True) as conn:
                    conn.execute("DROP TRIGGER fail_reset")


if __name__ == "__main__":
    unittest.main()
