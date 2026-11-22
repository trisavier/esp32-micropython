"""Stage 5 schemas and Apps Script-backed service tests."""

from datetime import datetime, timedelta
import unittest
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from pydantic import ValidationError

from backend import attendance_service, employee_service
from backend.attendance_service import (
    AttendanceValidationError,
    DuplicateAttendanceError,
    VIETNAM_TIMEZONE,
)
from backend.main import app
from backend.schemas import (
    AttendanceEventInput,
    AttendanceHistoryFilters,
    EmployeeCreate,
    EmployeeUpdate,
)
from backend.sheets_repository import SheetsRepositoryResponseError


EVENT_TIME = "2026-11-13T08:05:00.000+07:00"


def attendance_result(event_id: str) -> dict:
    return {
        "event_id": event_id,
        "employee": {
            "id": 12,
            "employee_code": "NV012",
            "full_name": "Stage 5 User",
        },
        "device_id": "esp32-s3-cam-01",
        "source": "face",
        "attendance_action": "CHECK_IN",
        "confidence": 0.91,
        "event_time": EVENT_TIME,
        "late_minutes": 5,
        "early_leave_minutes": 0,
        "working_minutes": None,
    }


class Stage5AttendanceContractTests(unittest.TestCase):
    """Validate request contracts without network access."""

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


class Stage5AppsScriptServiceTests(unittest.TestCase):
    """Verify the Python service boundary without contacting Google."""

    def test_process_attendance_delegates_and_normalizes_timestamp(self) -> None:
        event_id = uuid4()
        repository = Mock()
        repository.process_attendance.return_value = attendance_result(str(event_id))
        payload = AttendanceEventInput(
            event_id=event_id,
            employee_id=12,
            device_id="esp32-s3-cam-01",
            source="face",
            confidence=0.91,
        )
        with patch("backend.attendance_service._repository", return_value=repository):
            result = attendance_service.process_attendance(payload)

        self.assertEqual("CHECK_IN", result["attendance_action"])
        self.assertEqual(timedelta(hours=7), result["event_time"].utcoffset())
        repository.process_attendance.assert_called_once_with(
            event_id=str(event_id),
            employee_id=12,
            device_id="esp32-s3-cam-01",
            source="face",
            confidence=0.91,
        )

    def test_duplicate_error_is_mapped_to_service_contract(self) -> None:
        repository = Mock()
        repository.process_attendance.side_effect = SheetsRepositoryResponseError(
            "DUPLICATE_ATTENDANCE",
            "Attendance already recorded within the duplicate window",
        )
        payload = AttendanceEventInput(
            event_id=uuid4(),
            employee_id=12,
            device_id="esp32-s3-cam-01",
            source="fingerprint",
        )
        with patch("backend.attendance_service._repository", return_value=repository):
            with self.assertRaises(DuplicateAttendanceError):
                attendance_service.process_attendance(payload)

    def test_client_cannot_override_server_attendance_time(self) -> None:
        payload = AttendanceEventInput(
            event_id=uuid4(),
            employee_id=12,
            device_id="esp32-s3-cam-01",
            source="fingerprint",
        )
        with self.assertRaisesRegex(AttendanceValidationError, "server time"):
            attendance_service.process_attendance(
                payload,
                now=datetime(2026, 11, 13, tzinfo=VIETNAM_TIMEZONE),
            )

    def test_attendance_history_filters_are_forwarded(self) -> None:
        event_id = str(uuid4())
        repository = Mock()
        item = attendance_result(event_id)
        item["employee_id"] = item.pop("employee")["id"]
        repository.list_attendance.return_value = {
            "items": [item],
            "page": 2,
            "page_size": 5,
            "total": 6,
        }
        filters = AttendanceHistoryFilters(
            date_from="2026-11-01",
            date_to="2026-11-30",
            employee_id=12,
            device_id="esp32-s3-cam-01",
            source="face",
            page=2,
            page_size=5,
        )
        with patch("backend.attendance_service._repository", return_value=repository):
            result = attendance_service.list_attendance(filters)

        self.assertEqual(6, result["total"])
        self.assertIsInstance(result["items"][0]["event_time"], datetime)
        repository.list_attendance.assert_called_once_with(
            page=2,
            page_size=5,
            date_from="2026-11-01",
            date_to="2026-11-30",
            employee_id=12,
            device_id="esp32-s3-cam-01",
            source="face",
        )

    def test_employee_service_uses_apps_script_repository(self) -> None:
        repository = Mock()
        repository.create_employee.return_value = {
            "id": 12,
            "employee_code": "NV012",
            "full_name": "Stage 5 User",
            "active": True,
            "created_at": EVENT_TIME,
            "updated_at": EVENT_TIME,
        }
        with patch("backend.employee_service._repository", return_value=repository):
            created = employee_service.create_employee(
                EmployeeCreate(employee_code="NV012", full_name="Stage 5 User")
            )

        self.assertEqual(12, created["id"])
        self.assertIsInstance(created["created_at"], datetime)
        repository.create_employee.assert_called_once_with(
            employee_code="NV012",
            full_name="Stage 5 User",
            active=True,
        )

    def test_employee_update_forwards_only_set_fields(self) -> None:
        repository = Mock()
        repository.update_employee.return_value = {
            "id": 12,
            "employee_code": "NV012",
            "full_name": "Updated Name",
            "active": True,
            "created_at": EVENT_TIME,
            "updated_at": EVENT_TIME,
        }
        with patch("backend.employee_service._repository", return_value=repository):
            employee_service.update_employee(
                12,
                EmployeeUpdate(full_name="Updated Name"),
            )
        repository.update_employee.assert_called_once_with(
            12,
            {"full_name": "Updated Name"},
        )


if __name__ == "__main__":
    unittest.main()
