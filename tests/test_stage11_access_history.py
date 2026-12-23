"""Stage 11 access-history contracts for the dashboard data source."""

from datetime import datetime, timedelta
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from pydantic import ValidationError

from backend import access_service
from backend.main import app
from backend.schemas import AccessHistoryFilters


PROJECT_ROOT = Path(__file__).resolve().parents[1]
EVENT_TIME = "2026-11-22T09:10:00.000+07:00"


class Stage11AccessHistoryTests(unittest.TestCase):
    def test_dashboard_and_enrollment_share_the_api_origin(self) -> None:
        self.assertFalse(any(item.cls.__name__ == "CORSMiddleware" for item in app.user_middleware))
        routes = {route.path for route in app.routes if "GET" in getattr(route, "methods", ())}
        self.assertTrue({"/", "/attendance-report", "/face-enrollment",
                         "/static/vue.global.prod.js"}.issubset(routes))

    def test_access_history_route_is_registered(self) -> None:
        routes = {
            (method, route.path)
            for route in app.routes
            for method in getattr(route, "methods", set())
        }
        self.assertIn(("GET", "/api/v1/access-events"), routes)

    def test_access_filters_reject_reversed_date_range(self) -> None:
        with self.assertRaises(ValidationError):
            AccessHistoryFilters(date_from="2026-11-23", date_to="2026-11-22")

    def test_service_forwards_filters_and_normalizes_employee(self) -> None:
        event_id = str(uuid4())
        repository = Mock()
        repository.list_access_events.return_value = {
            "items": [
                {
                    "event_id": event_id,
                    "employee_id": 12,
                    "employee": {
                        "id": 12,
                        "employee_code": "NV012",
                        "full_name": "Stage 11 User",
                    },
                    "device_id": "esp32-s3-cam-01",
                    "finger_id": 7,
                    "access_result": "GRANTED",
                    "reason": "AUTHORIZED_FINGERPRINT",
                    "event_time": EVENT_TIME,
                    "door_action": "UNLOCK",
                    "execution_status": "AUTHORIZED_PENDING_ACTUATOR",
                }
            ],
            "page": 1,
            "page_size": 10,
            "total": 1,
        }
        filters = AccessHistoryFilters(
            date_from="2026-11-01",
            date_to="2026-11-30",
            employee_id=12,
            device_id="esp32-s3-cam-01",
            access_result="GRANTED",
            page=1,
            page_size=10,
        )

        with patch("backend.access_service._repository", return_value=repository):
            result = access_service.list_access_events(filters)

        self.assertEqual(1, result["total"])
        self.assertEqual("Stage 11 User", result["items"][0]["employee"]["full_name"])
        self.assertIsInstance(result["items"][0]["event_time"], datetime)
        self.assertEqual(timedelta(hours=7), result["items"][0]["event_time"].utcoffset())
        repository.list_access_events.assert_called_once_with(
            page=1,
            page_size=10,
            date_from="2026-11-01",
            date_to="2026-11-30",
            employee_id=12,
            device_id="esp32-s3-cam-01",
            access_result="GRANTED",
        )

    def test_apps_script_access_list_contract(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is unavailable")
        completed = subprocess.run(
            [node, str(PROJECT_ROOT / "tests" / "test_stage11_apps_script.js")],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(
            0,
            completed.returncode,
            msg=f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        self.assertIn("APPS_SCRIPT_STAGE11_ACCESS_LIST_TESTS_OK", completed.stdout)


if __name__ == "__main__":
    unittest.main()
