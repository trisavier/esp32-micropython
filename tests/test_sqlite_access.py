"""Fingerprint authorization and access history against a disposable SQLite database."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend.config import get_settings
from backend.sheets_repository import SheetsRepositoryResponseError
from backend.sqlite_repository import SQLiteRepository


DEVICE = "esp32-s3-cam-01"


class SQLiteAccessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.sqlite3"
        settings = replace(get_settings(), storage_backend="sqlite", sqlite_path=self.path)
        self.repo = SQLiteRepository(settings)
        employee = self.repo.create_employee(employee_code="NV001", full_name="Nguyễn An")
        self.employee_id = employee["id"]

    def sql(self, query, *values):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            return conn.execute(query, values).fetchall()

    def bind(self, finger=0, **kwargs):
        return self.repo.bind_fingerprint_credential(
            device_id=DEVICE, employee_id=self.employee_id, finger_id=finger, **kwargs
        )

    def scan(self, finger=0, device=DEVICE, event=None):
        return self.repo.process_fingerprint_access(
            device_id=device, finger_id=finger, event_id=event or str(uuid4())
        )

    def assert_code(self, expected, function, *args, **kwargs):
        with self.assertRaises(SheetsRepositoryResponseError) as raised:
            function(*args, **kwargs)
        self.assertEqual(expected, raised.exception.code)

    def test_binding_resolves_slot_zero_and_refuses_another_employee(self):
        request_id = str(uuid4())
        bound = self.bind(request_id=request_id)
        self.assertEqual(request_id, bound["credential_id"])
        self.assertIs(bound["active"], True)
        self.assertEqual(bound, self.bind())
        resolved = self.repo.resolve_fingerprint_credential(device_id=DEVICE, finger_id=0)
        self.assertEqual(self.employee_id, resolved["employee"]["id"])
        self.assertEqual("Nguyễn An", resolved["employee"]["full_name"])
        other = self.repo.create_employee(employee_code="NV002", full_name="Bình")
        self.assert_code(
            "FINGERPRINT_SLOT_CONFLICT", self.repo.bind_fingerprint_credential,
            employee_id=other["id"], device_id=DEVICE, finger_id=0,
        )
        self.assertEqual(1, self.sql("SELECT COUNT(*) FROM fingerprint_credentials")[0][0])
        self.assert_code("VALIDATION_ERROR", self.bind, -1)
        self.assert_code("VALIDATION_ERROR", self.bind, 1000)

    def test_access_rechecks_credential_employee_and_device_on_every_event(self):
        bound = self.bind(999)
        granted = self.scan(999)
        self.assertEqual("GRANTED", granted["access_result"])
        self.assertEqual("UNLOCK", granted["door_action"])
        self.assertEqual("AUTHORIZED_PENDING_ACTUATOR", granted["execution_status"])
        self.assertEqual("NV001", granted["employee"]["employee_code"])
        self.assertEqual(timedelta(hours=7), datetime.fromisoformat(granted["event_time"]).utcoffset())
        self.sql("UPDATE fingerprint_credentials SET active=0")
        self.assert_code(
            "FINGERPRINT_INACTIVE", self.repo.resolve_fingerprint_credential,
            device_id=DEVICE, finger_id=999,
        )
        inactive = self.scan(999)
        self.assertEqual("FINGERPRINT_INACTIVE", inactive["reason"])
        self.assertEqual("KEEP_LOCKED", inactive["door_action"])
        self.assertEqual(bound, self.bind(999))
        self.sql("UPDATE employees SET active=0")
        self.assertEqual("EMPLOYEE_INACTIVE", self.scan(999)["reason"])
        self.assert_code("EMPLOYEE_INACTIVE", self.bind, 1)
        self.sql("UPDATE devices SET active=0")
        self.assertEqual("DEVICE_INACTIVE", self.scan(999)["reason"])
        self.assertEqual(4, self.repo.list_access_events()["total"])

    def test_denied_requests_remain_auditable_without_employee_or_device(self):
        unknown = self.scan(device="unknown-device")
        unregistered = self.scan(7)
        self.assertEqual("DEVICE_NOT_FOUND", unknown["reason"])
        self.assertEqual("FINGERPRINT_NOT_REGISTERED", unregistered["reason"])
        for event in (unknown, unregistered):
            self.assertEqual("DENIED", event["access_result"])
            self.assertEqual("KEEP_LOCKED", event["door_action"])
            self.assertEqual("NOT_EXECUTED", event["execution_status"])
            self.assertIsNone(event["employee"])
        filtered = self.repo.list_access_events(device_id="unknown-device")
        self.assertEqual(1, filtered["total"])
        self.assertIsNone(filtered["items"][0]["employee_id"])
        self.assert_code(
            "FINGERPRINT_NOT_REGISTERED", self.repo.resolve_fingerprint_credential,
            device_id=DEVICE, finger_id=7,
        )

    def test_concurrent_mqtt_retries_share_one_decision_and_reject_other_slots(self):
        self.bind(7)
        event_id = str(uuid4())
        with ThreadPoolExecutor(max_workers=4) as pool:
            retries = [pool.submit(self.scan, 7, DEVICE, event_id) for _ in range(4)]
            decisions = [future.result() for future in retries]
        self.assertEqual("GRANTED", decisions[0]["access_result"])
        self.assertEqual([decisions[0]] * 4, decisions)
        self.assert_code("EVENT_ID_CONFLICT", self.scan, 8, DEVICE, event_id)
        self.assert_code("EVENT_ID_CONFLICT", self.scan, 7, "other-device", event_id)
        self.assertEqual(1, self.repo.list_access_events()["total"])

    def test_replay_after_request_log_pruning_does_not_reauthorize_or_duplicate(self):
        event_id = str(uuid4())
        denied = self.scan(7, event=event_id)
        self.bind(7)
        for slot, device in ((8, DEVICE), (7, "other-device")):
            self.sql("DELETE FROM request_log WHERE request_id=?", event_id)
            self.assert_code("EVENT_ID_CONFLICT", self.scan, slot, device, event_id)
        self.sql("DELETE FROM request_log WHERE request_id=?", event_id)
        self.assertEqual(denied, self.scan(7, event=event_id))
        self.assertEqual(1, self.repo.list_access_events()["total"])
        self.assert_code(
            "VALIDATION_ERROR", self.repo.request, "access.process_fingerprint",
            {"event_id": str(uuid4()), "device_id": DEVICE, "finger_id": 7},
            request_id=str(uuid4()),
        )

    def test_access_history_local_day_paging_and_invalid_filters(self):
        self.bind()
        with patch("backend.sqlite_access._now", side_effect=[
            "2026-12-23T23:59:59.999+07:00",
            "2026-12-24T00:00:00.000+07:00",
            "2026-12-24T12:00:00.000+07:00",
            "2026-12-24T23:59:59.999+07:00",
            "2026-12-25T00:00:00.000+07:00",
        ]):
            self.scan()
            first = self.scan()
            self.scan(3)
            last = self.scan()
            self.scan()
        filters = dict(date_from="2026-12-24", date_to="2026-12-24", device_id=DEVICE)
        report = self.repo.list_access_events(**filters)
        self.assertEqual(3, report["total"])
        self.assertEqual(last["event_id"], report["items"][0]["event_id"])
        page = self.repo.list_access_events(
            **filters, page=2, page_size=1, employee_id=self.employee_id, access_result="granted"
        )
        self.assertEqual(2, page["total"])
        self.assertEqual([first["event_id"]], [item["event_id"] for item in page["items"]])
        self.assertEqual(self.employee_id, page["items"][0]["employee_id"])
        self.assertEqual("Nguyễn An", page["items"][0]["employee"]["full_name"])
        self.assert_code("EMPLOYEE_NOT_FOUND", self.repo.list_access_events, employee_id=999)
        for invalid in (
            {"access_result": "unknown"}, {"date_from": "2026-02-29"},
            {"date_from": "2026-12-25", "date_to": "2026-12-24"},
            {"page": 0}, {"page_size": 101},
        ):
            with self.subTest(invalid=invalid):
                self.assert_code("VALIDATION_ERROR", self.repo.list_access_events, **invalid)


if __name__ == "__main__":
    unittest.main()
