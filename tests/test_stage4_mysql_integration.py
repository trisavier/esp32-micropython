"""MySQL integration tests enabled explicitly with RUN_MYSQL_INTEGRATION_TESTS=1."""

from datetime import datetime
import os
import unittest
from uuid import uuid4

from mysql.connector import IntegrityError

from backend.database import database_cursor
from backend.employee_service import (
    EmployeeCodeExistsError,
    create_employee,
    get_employee,
    list_employees,
    update_employee,
)
from backend.schemas import EmployeeCreate, EmployeeUpdate


MYSQL_TESTS_ENABLED = os.getenv("RUN_MYSQL_INTEGRATION_TESTS") == "1"


@unittest.skipUnless(MYSQL_TESTS_ENABLED, "MySQL integration tests are opt-in")
class Stage4MySQLIntegrationTests(unittest.TestCase):
    """Exercise the real local MySQL schema without retaining test rows."""

    def setUp(self) -> None:
        self.employee_code = "TST" + uuid4().hex[:12].upper()
        self.employee_id: int | None = None
        self.event_ids: list[str] = []

    def tearDown(self) -> None:
        with database_cursor(commit=True) as cursor:
            if self.event_ids:
                placeholders = ", ".join(["%s"] * len(self.event_ids))
                cursor.execute(
                    f"DELETE FROM attendance_events WHERE event_id IN ({placeholders})",
                    self.event_ids,
                )
            cursor.execute(
                "DELETE FROM employees WHERE employee_code = %s",
                (self.employee_code,),
            )

    def test_required_tables_and_demo_seed_exist(self) -> None:
        expected_tables = {
            "access_events",
            "attendance_events",
            "devices",
            "employees",
            "face_profiles",
            "fingerprint_credentials",
            "rfid_cards",
            "sync_queue",
        }
        with database_cursor() as cursor:
            cursor.execute("SHOW TABLES")
            actual_tables = {next(iter(row.values())) for row in cursor.fetchall()}
            cursor.execute(
                "SELECT COUNT(*) AS total FROM employees "
                "WHERE employee_code IN ('NV001', 'NV002', 'NV003')"
            )
            seed_count = int(cursor.fetchone()["total"])

        self.assertEqual(expected_tables, actual_tables)
        self.assertEqual(3, seed_count)

    def test_employee_crud_and_duplicate_code(self) -> None:
        created = create_employee(
            EmployeeCreate(
                employee_code=self.employee_code,
                full_name="Stage 4 Integration Test",
            )
        )
        self.employee_id = int(created["id"])
        self.assertEqual(self.employee_code, created["employee_code"])
        self.assertTrue(created["active"])

        loaded = get_employee(self.employee_id)
        self.assertEqual("Stage 4 Integration Test", loaded["full_name"])

        updated = update_employee(
            self.employee_id,
            EmployeeUpdate(full_name="Stage 4 Updated", active=False),
        )
        self.assertEqual("Stage 4 Updated", updated["full_name"])
        self.assertFalse(updated["active"])

        page = list_employees(
            page=1,
            page_size=20,
            active=False,
            search=self.employee_code,
        )
        self.assertEqual(1, page["total"])

        with self.assertRaises(EmployeeCodeExistsError):
            create_employee(
                EmployeeCreate(
                    employee_code=self.employee_code,
                    full_name="Duplicate Code",
                )
            )

    def test_transaction_rolls_back_on_exception(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "force rollback"):
            with database_cursor(commit=True) as cursor:
                cursor.execute(
                    "INSERT INTO employees (employee_code, full_name, active) "
                    "VALUES (%s, %s, TRUE)",
                    (self.employee_code, "Rollback Test"),
                )
                raise RuntimeError("force rollback")

        with database_cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS total FROM employees WHERE employee_code = %s",
                (self.employee_code,),
            )
            self.assertEqual(0, int(cursor.fetchone()["total"]))

    def test_daily_attendance_unique_constraint(self) -> None:
        created = create_employee(
            EmployeeCreate(
                employee_code=self.employee_code,
                full_name="Attendance Constraint Test",
            )
        )
        self.employee_id = int(created["id"])
        first_event_id = str(uuid4())
        second_event_id = str(uuid4())
        self.event_ids.extend((first_event_id, second_event_id))
        event_time = datetime(2099, 1, 1, 8, 0, 0)

        insert_sql = """
            INSERT INTO attendance_events (
                event_id, employee_id, device_id, source,
                attendance_action, confidence, event_time, attendance_date,
                late_minutes, early_leave_minutes, working_minutes
            ) VALUES (%s, %s, 'esp32-s3-cam-01', 'face',
                      'CHECK_IN', %s, %s, '2099-01-01', 0, 0, NULL)
        """
        with database_cursor(commit=True) as cursor:
            cursor.execute(
                insert_sql,
                (first_event_id, self.employee_id, 0.95, event_time),
            )

        with self.assertRaises(IntegrityError):
            with database_cursor(commit=True) as cursor:
                cursor.execute(
                    insert_sql,
                    (second_event_id, self.employee_id, 0.96, event_time),
                )

        with database_cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS total FROM attendance_events "
                "WHERE employee_id = %s AND attendance_date = '2099-01-01'",
                (self.employee_id,),
            )
            self.assertEqual(1, int(cursor.fetchone()["total"]))


if __name__ == "__main__":
    unittest.main()
