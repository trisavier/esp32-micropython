"""Opt-in real Google Apps Script tests for Stage 5 attendance rules."""

from concurrent.futures import ThreadPoolExecutor
import os
import time
import unittest
from uuid import uuid4

from backend.config import get_settings
from backend.sheets_repository import SheetsRepository, SheetsRepositoryResponseError


RUN_INTEGRATION = os.getenv("RUN_STAGE5_APPS_SCRIPT_INTEGRATION_TESTS") == "1"
DEVICE_ID = "esp32-s3-cam-01"


@unittest.skipUnless(RUN_INTEGRATION, "Stage 5 Apps Script tests are opt-in")
class Stage5AppsScriptIntegrationTests(unittest.TestCase):
    """Exercise the deployed script, real lock, and real spreadsheet."""

    @classmethod
    def setUpClass(cls) -> None:
        get_settings.cache_clear()
        settings = get_settings()
        if settings.storage_backend != "google_sheets":
            raise RuntimeError("STORAGE_BACKEND must be google_sheets")
        cls.repository = SheetsRepository(settings)
        device = cls.repository.get_device(DEVICE_ID)
        if not device["active"]:
            raise RuntimeError(f"Stage 5 test device {DEVICE_ID!r} is inactive")

    def create_employee(self, prefix: str) -> dict:
        code = f"{prefix}{uuid4().hex[:10].upper()}"
        employee = self.repository.create_employee(
            employee_code=code,
            full_name="Stage 5 Apps Script Integration",
            request_id=str(uuid4()),
        )
        self.addCleanup(
            self.repository.update_employee,
            employee["id"],
            {"active": False},
            request_id=str(uuid4()),
        )
        return employee

    def test_check_in_replay_duplicate_check_out_and_history(self) -> None:
        employee = self.create_employee("S5SEQ")
        check_in_id = str(uuid4())
        check_in = self.repository.process_attendance(
            event_id=check_in_id,
            employee_id=employee["id"],
            device_id=DEVICE_ID,
            source="face",
            confidence=0.91,
        )
        self.assertEqual("CHECK_IN", check_in["attendance_action"])

        replay = self.repository.process_attendance(
            event_id=check_in_id,
            employee_id=employee["id"],
            device_id=DEVICE_ID,
            source="face",
            confidence=0.91,
        )
        self.assertEqual(check_in, replay)

        with self.assertRaises(SheetsRepositoryResponseError) as duplicate:
            self.repository.process_attendance(
                event_id=str(uuid4()),
                employee_id=employee["id"],
                device_id=DEVICE_ID,
                source="fingerprint",
                confidence=None,
            )
        self.assertEqual("DUPLICATE_ATTENDANCE", duplicate.exception.code)

        time.sleep(31)
        check_out = self.repository.process_attendance(
            event_id=str(uuid4()),
            employee_id=employee["id"],
            device_id=DEVICE_ID,
            source="fingerprint",
            confidence=None,
        )
        self.assertEqual("CHECK_OUT", check_out["attendance_action"])
        self.assertIsNotNone(check_out["working_minutes"])

        history = self.repository.list_attendance(
            employee_id=employee["id"],
            device_id=DEVICE_ID,
            page=1,
            page_size=10,
        )
        self.assertEqual(2, history["total"])
        self.assertEqual("CHECK_OUT", history["items"][0]["attendance_action"])
        self.assertEqual(
            check_in,
            self.repository.find_attendance_by_event_id(check_in_id),
        )

    def test_real_lock_serializes_two_distinct_events(self) -> None:
        employee = self.create_employee("S5LOCK")

        def submit(source: str):
            try:
                return self.repository.process_attendance(
                    event_id=str(uuid4()),
                    employee_id=employee["id"],
                    device_id=DEVICE_ID,
                    source=source,
                    confidence=0.92 if source == "face" else None,
                )
            except SheetsRepositoryResponseError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(submit, ("face", "fingerprint")))

        successful = [result for result in results if isinstance(result, dict)]
        duplicates = [
            result
            for result in results
            if isinstance(result, SheetsRepositoryResponseError)
            and result.code == "DUPLICATE_ATTENDANCE"
        ]
        self.assertEqual(1, len(successful))
        self.assertEqual(1, len(duplicates))
        history = self.repository.list_attendance(employee_id=employee["id"])
        self.assertEqual(1, history["total"])


if __name__ == "__main__":
    unittest.main()
