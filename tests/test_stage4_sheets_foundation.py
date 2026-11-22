"""Local transport tests for the Stage 4 Apps Script repository client."""

import json
import os
import unittest
from unittest.mock import patch
from urllib.error import URLError

from backend.config import Settings
from backend.sheets_repository import (
    SheetsRepository,
    SheetsRepositoryConnectionError,
    SheetsRepositoryProtocolError,
    SheetsRepositoryResponseError,
)


VALID_ENV = {
    "STORAGE_BACKEND": "google_sheets",
    "APPS_SCRIPT_URL": (
        "https://script.google.com/macros/s/TEST_DEPLOYMENT_IDENTIFIER/exec"
    ),
    "APPS_SCRIPT_TOKEN": "test-secret-token-with-at-least-24-characters",
    "APPS_SCRIPT_TIMEOUT_SECONDS": "9",
    "STORE_FACE_IMAGES": "false",
}
REQUEST_ID = "9feaf388-0c82-4b12-9d8f-a0da16467b81"


class FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self, _limit: int) -> bytes:
        return self.payload


def make_repository() -> SheetsRepository:
    with patch.dict(os.environ, VALID_ENV, clear=False):
        return SheetsRepository(Settings.from_environment())


class Stage4SheetsRepositoryTests(unittest.TestCase):
    def test_successful_request_uses_contract_and_hides_token(self) -> None:
        repository = make_repository()
        response = {
            "success": True,
            "data": {"status": "ok", "setup_ready": True},
            "error": None,
        }
        with patch(
            "backend.sheets_repository.urlopen",
            return_value=FakeResponse(json.dumps(response).encode("utf-8")),
        ) as mocked_urlopen:
            result = repository.request("health", request_id=REQUEST_ID)

        self.assertEqual(result["status"], "ok")
        request = mocked_urlopen.call_args.args[0]
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["action"], "health")
        self.assertEqual(body["request_id"], REQUEST_ID)
        self.assertEqual(body["api_token"], VALID_ENV["APPS_SCRIPT_TOKEN"])
        self.assertEqual(mocked_urlopen.call_args.kwargs["timeout"], 9)
        self.assertNotIn(VALID_ENV["APPS_SCRIPT_TOKEN"], repr(repository))

    def test_remote_error_envelope_is_mapped(self) -> None:
        repository = make_repository()
        response = {
            "success": False,
            "data": None,
            "error": {"code": "UNAUTHORIZED", "message": "Invalid API token"},
        }
        with patch(
            "backend.sheets_repository.urlopen",
            return_value=FakeResponse(json.dumps(response).encode("utf-8")),
        ):
            with self.assertRaises(SheetsRepositoryResponseError) as raised:
                repository.health()

        self.assertEqual(raised.exception.code, "UNAUTHORIZED")

    def test_invalid_json_is_rejected(self) -> None:
        repository = make_repository()
        with patch(
            "backend.sheets_repository.urlopen",
            return_value=FakeResponse(b"not-json"),
        ):
            with self.assertRaises(SheetsRepositoryProtocolError):
                repository.health()

    def test_network_failure_is_mapped_without_secret(self) -> None:
        repository = make_repository()
        with patch(
            "backend.sheets_repository.urlopen",
            side_effect=URLError("offline"),
        ):
            with self.assertRaises(SheetsRepositoryConnectionError) as raised:
                repository.health()

        self.assertNotIn(VALID_ENV["APPS_SCRIPT_TOKEN"], str(raised.exception))

    def test_employee_create_uses_caller_request_id(self) -> None:
        repository = make_repository()
        employee = {
            "id": 1,
            "employee_code": "NV001",
            "full_name": "Demo",
            "active": True,
            "created_at": "2026-11-12T20:00:00.000+07:00",
            "updated_at": "2026-11-12T20:00:00.000+07:00",
        }
        response = {"success": True, "data": employee, "error": None}
        with patch(
            "backend.sheets_repository.urlopen",
            return_value=FakeResponse(json.dumps(response).encode("utf-8")),
        ) as mocked_urlopen:
            result = repository.create_employee(
                employee_code="NV001",
                full_name="Demo",
                request_id=REQUEST_ID,
            )

        self.assertEqual(result, employee)
        body = json.loads(mocked_urlopen.call_args.args[0].data.decode("utf-8"))
        self.assertEqual(body["action"], "employees.create")
        self.assertEqual(body["request_id"], REQUEST_ID)

    def test_attendance_process_uses_event_id_as_idempotency_request_id(self) -> None:
        repository = make_repository()
        event_id = "a3e41cdb-21a1-4c8b-92cf-b6e53c899f53"
        response = {
            "success": True,
            "data": {
                "event_id": event_id,
                "employee": {
                    "id": 1,
                    "employee_code": "NV001",
                    "full_name": "Demo",
                },
                "device_id": "esp32-s3-cam-01",
                "source": "face",
                "attendance_action": "CHECK_IN",
                "confidence": 0.91,
                "event_time": "2026-11-13T08:05:00.000+07:00",
                "late_minutes": 5,
                "early_leave_minutes": 0,
                "working_minutes": None,
            },
            "error": None,
        }
        with patch(
            "backend.sheets_repository.urlopen",
            return_value=FakeResponse(json.dumps(response).encode("utf-8")),
        ) as mocked_urlopen:
            result = repository.process_attendance(
                event_id=event_id,
                employee_id=1,
                device_id="esp32-s3-cam-01",
                source="face",
                confidence=0.91,
            )

        self.assertEqual(event_id, result["event_id"])
        body = json.loads(mocked_urlopen.call_args.args[0].data.decode("utf-8"))
        self.assertEqual("attendance.process", body["action"])
        self.assertEqual(event_id, body["request_id"])
        self.assertEqual(1, body["payload"]["employee_id"])

    def test_attendance_lookup_accepts_null_result(self) -> None:
        repository = make_repository()
        response = {"success": True, "data": None, "error": None}
        with patch(
            "backend.sheets_repository.urlopen",
            return_value=FakeResponse(json.dumps(response).encode("utf-8")),
        ):
            result = repository.find_attendance_by_event_id(REQUEST_ID)
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
