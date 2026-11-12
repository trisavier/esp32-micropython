"""Tests that do not require a running MySQL server."""

from pathlib import Path
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from backend.database import database_cursor
from backend.main import app, health, legacy_health
from backend.schemas import EmployeeCreate, EmployeeUpdate


PROJECT_ROOT = Path(__file__).resolve().parent.parent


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

    def test_database_cursor_commits_and_returns_connection(self) -> None:
        class FakeCursor:
            closed = False

            def close(self) -> None:
                self.closed = True

        class FakeConnection:
            committed = False
            rolled_back = False
            closed = False
            cursor_instance = FakeCursor()

            def cursor(self, **_kwargs: object) -> FakeCursor:
                return self.cursor_instance

            def commit(self) -> None:
                self.committed = True

            def rollback(self) -> None:
                self.rolled_back = True

            def close(self) -> None:
                self.closed = True

        connection = FakeConnection()
        with patch("backend.database.get_connection", return_value=connection):
            with database_cursor(commit=True) as cursor:
                self.assertIs(cursor, connection.cursor_instance)

        self.assertTrue(connection.committed)
        self.assertFalse(connection.rolled_back)
        self.assertTrue(connection.cursor_instance.closed)
        self.assertTrue(connection.closed)

    def test_database_cursor_rolls_back_on_error(self) -> None:
        class FakeCursor:
            def close(self) -> None:
                return None

        class FakeConnection:
            rolled_back = False
            closed = False

            def cursor(self, **_kwargs: object) -> FakeCursor:
                return FakeCursor()

            def commit(self) -> None:
                raise AssertionError("commit must not run")

            def rollback(self) -> None:
                self.rolled_back = True

            def close(self) -> None:
                self.closed = True

        connection = FakeConnection()
        with patch("backend.database.get_connection", return_value=connection):
            with self.assertRaisesRegex(RuntimeError, "forced failure"):
                with database_cursor(commit=True):
                    raise RuntimeError("forced failure")

        self.assertTrue(connection.rolled_back)
        self.assertTrue(connection.closed)

    def test_schema_contains_contract_tables_and_constraints(self) -> None:
        schema = (PROJECT_ROOT / "database" / "schema.sql").read_text(
            encoding="utf-8"
        )
        for table_name in (
            "employees",
            "devices",
            "face_profiles",
            "fingerprint_credentials",
            "rfid_cards",
            "attendance_events",
            "access_events",
            "sync_queue",
        ):
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table_name}", schema)

        for constraint_name in (
            "uq_employees_employee_code",
            "uq_fingerprint_device_finger",
            "uq_rfid_uid",
            "uq_attendance_event_id",
            "uq_attendance_daily_action",
            "uq_access_event_id",
        ):
            self.assertIn(constraint_name, schema)

        self.assertIn("'NV001'", schema)
        self.assertIn("'NV002'", schema)
        self.assertIn("'NV003'", schema)


if __name__ == "__main__":
    unittest.main()
