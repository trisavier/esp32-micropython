"""FastAPI foundation tests with no external service dependency."""

import unittest

from pydantic import ValidationError

from backend.main import app, health, legacy_health
from backend.schemas import EmployeeCreate, EmployeeUpdate


class Stage4FoundationTests(unittest.TestCase):
    def test_health_contract(self) -> None:
        self.assertEqual(legacy_health(), {"status": "ok"})
        self.assertEqual(
            health(),
            {
                "success": True,
                "data": {"status": "ok", "service": "smart-attendance-api"},
                "error": None,
            },
        )

    def test_required_stage4_routes_are_registered(self) -> None:
        routes = {(route.path, method) for route in app.routes for method in route.methods}
        expected = {
            ("/api/v1/health", "GET"),
            ("/api/v1/employees", "GET"),
            ("/api/v1/employees", "POST"),
            ("/api/v1/employees/{employee_id}", "GET"),
            ("/api/v1/employees/{employee_id}", "PATCH"),
        }
        self.assertTrue(expected.issubset(routes))

    def test_employee_payloads_are_normalized(self) -> None:
        payload = EmployeeCreate(
            employee_code="  NV010  ",
            full_name="  Demo Employee  ",
        )
        self.assertEqual(payload.employee_code, "NV010")
        self.assertEqual(payload.full_name, "Demo Employee")

    def test_empty_employee_update_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            EmployeeUpdate()

        payload = EmployeeUpdate(active=False)
        self.assertEqual(payload.model_dump(exclude_unset=True), {"active": False})

if __name__ == "__main__":
    unittest.main()
