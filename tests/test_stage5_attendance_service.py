"""Stage 5 schema and real-MySQL attendance transaction tests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import os
from threading import Barrier
import unittest
from uuid import UUID, uuid4

from pydantic import ValidationError

from backend.attendance_service import (
    AttendanceAlreadyCompletedError,
    AttendanceDeviceInactiveError,
    AttendanceEmployeeInactiveError,
    AttendanceEmployeeNotFoundError,
    DuplicateAttendanceError,
    VIETNAM_TIMEZONE,
    list_attendance,
    process_attendance,
)
from backend.database import database_cursor
from backend.main import app
from backend.schemas import AttendanceEventInput, AttendanceHistoryFilters


MYSQL_TESTS_ENABLED = os.getenv("RUN_MYSQL_INTEGRATION_TESTS") == "1"


class Stage5AttendanceContractTests(unittest.TestCase):
    """Validate Stage 5 input rules without requiring MySQL."""

    def test_attendance_route_is_registered(self) -> None:
        routes = {
            (method, route.path)
            for route in app.routes
            for method in getattr(route, "methods", set())
        }
        self.assertIn(("GET", "/api/v1/attendance"), routes)

    def test_face_requires_confidence_and_uuid_v4(self) -> None:
        with self.assertRaises(ValidationError):
            AttendanceEventInput(
                event_id=uuid4(),
                employee_id=1,
                device_id="device-01",
                source="face",
            )

        with self.assertRaises(ValidationError):
            AttendanceEventInput(
                event_id=UUID("00000000-0000-1000-8000-000000000000"),
                employee_id=1,
                device_id="device-01",
                source="face",
                confidence=0.9,
            )

    def test_fingerprint_rejects_confidence(self) -> None:
        with self.assertRaises(ValidationError):
            AttendanceEventInput(
                event_id=uuid4(),
                employee_id=1,
                device_id="device-01",
                source="fingerprint",
                confidence=0.9,
            )

    def test_history_filter_rejects_reversed_date_range(self) -> None:
        with self.assertRaises(ValidationError):
            AttendanceHistoryFilters(
                date_from="2098-01-02",
                date_to="2098-01-01",
            )


@unittest.skipUnless(MYSQL_TESTS_ENABLED, "MySQL integration tests are opt-in")
class Stage5AttendanceMySQLTests(unittest.TestCase):
    """Exercise attendance rules against the configured local MySQL database."""

    def setUp(self) -> None:
        suffix = uuid4().hex[:12].upper()
        self.employee_code = f"S5E{suffix}"
        self.device_id = f"stage5-device-{suffix.lower()}"
        with database_cursor(commit=True) as cursor:
            cursor.execute(
                "INSERT INTO employees (employee_code, full_name, active) "
                "VALUES (%s, %s, TRUE)",
                (self.employee_code, "Stage 5 Attendance Test"),
            )
            self.employee_id = int(cursor.lastrowid)
            cursor.execute(
                "INSERT INTO devices (device_id, name, active, status) "
                "VALUES (%s, %s, TRUE, 'UNKNOWN')",
                (self.device_id, "Stage 5 Test Device"),
            )

    def tearDown(self) -> None:
        with database_cursor(commit=True) as cursor:
            cursor.execute(
                "DELETE FROM attendance_events WHERE employee_id = %s",
                (self.employee_id,),
            )
            cursor.execute(
                "DELETE FROM devices WHERE device_id = %s",
                (self.device_id,),
            )
            cursor.execute(
                "DELETE FROM employees WHERE id = %s",
                (self.employee_id,),
            )

    def payload(
        self,
        source: str,
        *,
        event_id=None,
        device_id: str | None = None,
    ) -> AttendanceEventInput:
        return AttendanceEventInput(
            event_id=event_id or uuid4(),
            employee_id=self.employee_id,
            device_id=device_id or self.device_id,
            source=source,
            confidence=0.91 if source == "face" else None,
        )

    def test_check_in_check_out_calculations_and_history(self) -> None:
        check_in_time = datetime(2098, 1, 15, 8, 5, tzinfo=VIETNAM_TIMEZONE)
        check_out_time = datetime(2098, 1, 15, 16, 45, tzinfo=VIETNAM_TIMEZONE)

        check_in = process_attendance(self.payload("face"), now=check_in_time)
        check_out = process_attendance(
            self.payload("fingerprint"),
            now=check_out_time,
        )

        self.assertEqual("CHECK_IN", check_in["attendance_action"])
        self.assertEqual(5, check_in["late_minutes"])
        self.assertEqual(0, check_in["early_leave_minutes"])
        self.assertIsNone(check_in["working_minutes"])
        self.assertEqual("CHECK_OUT", check_out["attendance_action"])
        self.assertEqual(0, check_out["late_minutes"])
        self.assertEqual(15, check_out["early_leave_minutes"])
        self.assertEqual(520, check_out["working_minutes"])
        self.assertEqual(timedelta(hours=7), check_out["event_time"].utcoffset())

        history = list_attendance(
            AttendanceHistoryFilters(
                date_from="2098-01-15",
                date_to="2098-01-15",
                employee_id=self.employee_id,
                device_id=self.device_id,
                page=1,
                page_size=1,
            )
        )
        self.assertEqual(2, history["total"])
        self.assertEqual(1, len(history["items"]))
        self.assertEqual("CHECK_OUT", history["items"][0]["attendance_action"])

        face_only = list_attendance(
            AttendanceHistoryFilters(
                employee_id=self.employee_id,
                source="face",
            )
        )
        self.assertEqual(1, face_only["total"])
        self.assertEqual("face", face_only["items"][0]["source"])

    def test_event_id_replay_is_idempotent(self) -> None:
        event_id = uuid4()
        first_time = datetime(2098, 2, 1, 8, 0, tzinfo=VIETNAM_TIMEZONE)
        payload = self.payload("face", event_id=event_id)

        first = process_attendance(payload, now=first_time)
        replay = process_attendance(payload, now=first_time + timedelta(hours=1))

        self.assertEqual(first, replay)
        with database_cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS total FROM attendance_events "
                "WHERE event_id = %s",
                (str(event_id),),
            )
            self.assertEqual(1, int(cursor.fetchone()["total"]))

    def test_concurrent_same_event_id_is_idempotent(self) -> None:
        event_id = uuid4()
        event_time = datetime(2098, 2, 2, 8, 0, tzinfo=VIETNAM_TIMEZONE)
        payload = self.payload("face", event_id=event_id)
        barrier = Barrier(2)

        def submit_retry() -> dict:
            barrier.wait(timeout=5)
            return process_attendance(payload, now=event_time)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _index: submit_retry(), range(2)))

        self.assertEqual(results[0], results[1])
        with database_cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS total FROM attendance_events "
                "WHERE event_id = %s",
                (str(event_id),),
            )
            self.assertEqual(1, int(cursor.fetchone()["total"]))

    def test_concurrent_distinct_events_respect_duplicate_window(self) -> None:
        event_time = datetime(2098, 2, 3, 8, 0, tzinfo=VIETNAM_TIMEZONE)
        payloads = (self.payload("face"), self.payload("fingerprint"))
        barrier = Barrier(2)

        def submit_event(payload: AttendanceEventInput):
            barrier.wait(timeout=5)
            try:
                return process_attendance(payload, now=event_time)
            except DuplicateAttendanceError as error:
                return error

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(submit_event, payloads))

        successful = [result for result in results if isinstance(result, dict)]
        duplicates = [
            result for result in results if isinstance(result, DuplicateAttendanceError)
        ]
        self.assertEqual(1, len(successful))
        self.assertEqual(1, len(duplicates))
        with database_cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS total FROM attendance_events "
                "WHERE employee_id = %s AND attendance_date = '2098-02-03'",
                (self.employee_id,),
            )
            self.assertEqual(1, int(cursor.fetchone()["total"]))

    def test_duplicate_window_is_cross_source_and_exact_boundary_is_allowed(self) -> None:
        check_in_time = datetime(2098, 3, 1, 8, 0, tzinfo=VIETNAM_TIMEZONE)
        process_attendance(self.payload("face"), now=check_in_time)

        with self.assertRaises(DuplicateAttendanceError):
            process_attendance(
                self.payload("fingerprint"),
                now=check_in_time + timedelta(seconds=29),
            )

        check_out = process_attendance(
            self.payload("fingerprint"),
            now=check_in_time + timedelta(seconds=30),
        )
        self.assertEqual("CHECK_OUT", check_out["attendance_action"])
        self.assertEqual(0, check_out["working_minutes"])

    def test_third_daily_event_is_rejected(self) -> None:
        start = datetime(2098, 4, 1, 8, 0, tzinfo=VIETNAM_TIMEZONE)
        process_attendance(self.payload("face"), now=start)
        process_attendance(
            self.payload("fingerprint"),
            now=start + timedelta(hours=8),
        )

        with self.assertRaises(AttendanceAlreadyCompletedError):
            process_attendance(
                self.payload("face"),
                now=start + timedelta(hours=9),
            )

    def test_inactive_employee_and_device_are_rejected(self) -> None:
        event_time = datetime(2098, 5, 1, 8, 0, tzinfo=VIETNAM_TIMEZONE)
        with database_cursor(commit=True) as cursor:
            cursor.execute(
                "UPDATE employees SET active = FALSE WHERE id = %s",
                (self.employee_id,),
            )
        with self.assertRaises(AttendanceEmployeeInactiveError):
            process_attendance(self.payload("face"), now=event_time)

        with database_cursor(commit=True) as cursor:
            cursor.execute(
                "UPDATE employees SET active = TRUE WHERE id = %s",
                (self.employee_id,),
            )
            cursor.execute(
                "UPDATE devices SET active = FALSE WHERE device_id = %s",
                (self.device_id,),
            )
        with self.assertRaises(AttendanceDeviceInactiveError):
            process_attendance(self.payload("face"), now=event_time)

    def test_history_rejects_unknown_employee(self) -> None:
        with self.assertRaises(AttendanceEmployeeNotFoundError):
            list_attendance(AttendanceHistoryFilters(employee_id=9_223_372_036_854_775_000))


if __name__ == "__main__":
    unittest.main()
