"""Run attendance workflows against an isolated on-disk database."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, time, timedelta
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend.config import get_settings
from backend.schemas import AttendanceList, AttendanceResult
from backend.sheets_repository import SheetsRepositoryResponseError
from backend.sqlite_repository import SQLiteRepository


class SQLiteAttendanceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = replace(
            get_settings(),
            storage_backend="sqlite",
            sqlite_path=Path(tmp.name) / "test.sqlite3",
            shift_start=time(8, 15),
            shift_end=time(17, 30),
            duplicate_window_seconds=45,
        )
        self.repo = SQLiteRepository(self.settings)
        self.employee = self.repo.create_employee(employee_code="TEST01", full_name="Test A")
        self.device_id = "esp32-s3-cam-01"
        self.clock = self.enterContext(patch("backend.sqlite_attendance._now"))
        self.clock.return_value = datetime.fromisoformat("2026-11-13T08:20:30.500+07:00")

    def scan(self, **changes):
        params = {
            "event_id": str(uuid4()),
            "employee_id": self.employee["id"],
            "device_id": self.device_id,
            "source": "face",
            "confidence": 0.91,
        }
        return self.repo.process_attendance(**{**params, **changes})

    def assert_error(self, code, operation, **kwargs):
        with self.assertRaises(SheetsRepositoryResponseError) as caught:
            operation(**kwargs)
        self.assertEqual(code, caught.exception.code)

    def test_workday_rules_and_replay(self):
        uid = str(uuid4())
        self.assertIsNone(self.repo.find_attendance_by_event_id(uid))
        first = self.scan(event_id=uid)
        AttendanceResult.model_validate(first)
        self.assertEqual("CHECK_IN", first["attendance_action"])
        self.assertEqual("2026-11-13T08:20:30.500+07:00", first["event_time"])
        self.assertEqual(5, first["late_minutes"])
        self.assertIsNone(first["working_minutes"])
        self.clock.return_value += timedelta(seconds=44, milliseconds=999)
        self.assert_error("DUPLICATE_ATTENDANCE", self.scan, source="fingerprint", confidence=None)
        self.clock.return_value = datetime.fromisoformat("2026-11-13T17:15:29+07:00")
        self.assertEqual(first, self.scan(event_id=uid, confidence=0.94))
        second = self.scan(source="fingerprint", confidence=None)
        self.assertEqual("CHECK_OUT", second["attendance_action"])
        self.assertEqual(15, second["early_leave_minutes"])
        self.assertEqual(534, second["working_minutes"])
        self.assertIsNone(second["confidence"])
        self.clock.return_value += timedelta(seconds=45)
        self.assert_error("ATTENDANCE_ALREADY_COMPLETED", self.scan)
        persisted = SQLiteRepository(self.settings)
        self.assertEqual(first, persisted.find_attendance_by_event_id(uid))
        self.assertEqual(second, persisted.find_attendance_by_event_id(second["event_id"]))
        self.assertEqual(2, persisted.list_attendance()["total"])

    def test_midnight_resets_the_workday_but_not_the_duplicate_window(self):
        self.clock.return_value = datetime.fromisoformat("2026-11-13T23:59:50+07:00")
        self.scan()
        self.clock.return_value += timedelta(seconds=20)
        self.assert_error("DUPLICATE_ATTENDANCE", self.scan)
        self.clock.return_value += timedelta(seconds=25)
        self.assertEqual("CHECK_IN", self.scan()["attendance_action"])
        self.assertEqual(1, self.repo.list_attendance(date_from="2026-11-14")["total"])

    def test_history_filters_before_pagination_and_return_only_list_fields(self):
        other = self.repo.create_employee(employee_code="TEST02", full_name="Test B")
        first = self.scan()
        self.scan(employee_id=other["id"])
        self.clock.return_value += timedelta(hours=1)
        second = self.scan(source="fingerprint", confidence=None)
        self.clock.return_value += timedelta(days=1)
        self.scan()
        filters = dict(
            employee_id=self.employee["id"], device_id=self.device_id,
            date_from="2026-11-13", date_to="2026-11-13",
        )
        page = self.repo.list_attendance(**filters, page_size=1)
        AttendanceList.model_validate(page)
        self.assertEqual(2, page["total"])
        self.assertEqual(second["event_id"], page["items"][0]["event_id"])
        self.assertNotIn("employee", page["items"][0])
        self.assertNotIn("attendance_date", page["items"][0])
        page2 = self.repo.list_attendance(**filters, page_size=1, page=2)
        self.assertEqual(first["event_id"], page2["items"][0]["event_id"])
        self.assertEqual(1, self.repo.list_attendance(**filters, source="face")["total"])
        self.assertEqual(0, self.repo.list_attendance(device_id="other")["total"])
        self.assert_error("EMPLOYEE_NOT_FOUND", self.repo.list_attendance, employee_id=9999)
        self.assert_error("VALIDATION_ERROR", self.repo.list_attendance,
                          date_from="2026-11-14", date_to="2026-11-13")

    def test_errors_leave_no_partial_attendance(self):
        inactive = self.repo.create_employee(employee_code="TEST03", full_name="Test C", active=False)
        self.assert_error("EMPLOYEE_INACTIVE", self.scan, employee_id=inactive["id"])
        self.assert_error("EMPLOYEE_NOT_FOUND", self.scan, employee_id=9999)
        self.assert_error("DEVICE_NOT_FOUND", self.scan, device_id="missing")
        self.assert_error("VALIDATION_ERROR", self.scan, source="fingerprint")
        self.assert_error("VALIDATION_ERROR", self.scan, confidence=None)
        self.assert_error("VALIDATION_ERROR", self.scan, confidence=float("nan"))
        self.assert_error("VALIDATION_ERROR", self.repo.find_attendance_by_event_id, event_id="bad-id")
        with closing(sqlite3.connect(self.settings.sqlite_path)) as db, db:
            db.execute("UPDATE devices SET active = 0 WHERE device_id = ?", (self.device_id,))
        self.assert_error("DEVICE_INACTIVE", self.scan)
        self.assertEqual(0, self.repo.list_attendance()["total"])

    def test_parallel_retries_and_competing_scans_record_just_one_entry(self):
        event_id = str(uuid4())
        with ThreadPoolExecutor(max_workers=4) as threads:
            attempts = [threads.submit(self.scan, event_id=event_id) for _ in range(4)]
            first = attempts[0].result()
            for attempt in attempts[1:]:
                self.assertEqual(first, attempt.result())
            attempts = [threads.submit(self.scan) for _ in range(4)]
            for attempt in attempts:
                self.assert_error("DUPLICATE_ATTENDANCE", attempt.result)
        self.assert_error("EVENT_ID_CONFLICT", self.scan, event_id=event_id, device_id="other")
        self.assert_error("EVENT_ID_CONFLICT", self.scan, event_id=event_id, employee_id=9999)
        self.assert_error("EVENT_ID_CONFLICT", self.scan, event_id=event_id,
                          source="fingerprint", confidence=None)
        self.assertEqual(1, self.repo.list_attendance()["total"])
