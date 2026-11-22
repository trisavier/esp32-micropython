"""Opt-in integration test for a real Apps Script Web App deployment."""

import os
import unittest
from uuid import uuid4

from backend.config import get_settings
from backend.sheets_repository import SheetsRepository


RUN_INTEGRATION = os.getenv("RUN_APPS_SCRIPT_INTEGRATION_TESTS") == "1"


@unittest.skipUnless(RUN_INTEGRATION, "Apps Script integration tests are opt-in")
class Stage4AppsScriptIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        get_settings.cache_clear()
        settings = get_settings()
        if settings.storage_backend != "google_sheets":
            raise RuntimeError(
                "STORAGE_BACKEND must be google_sheets for Apps Script integration"
            )
        cls.repository = SheetsRepository(settings)

    def test_health_setup_and_employee_crud(self) -> None:
        health = self.repository.health()
        self.assertEqual(health["status"], "ok")
        self.assertTrue(health["setup_ready"])

        setup = self.repository.verify_setup()
        self.assertTrue(setup["ready"])
        self.assertTrue(all(setup["sheets"].values()))

        suffix = uuid4().hex[:10].upper()
        employee_code = f"GASTEST{suffix}"
        created = self.repository.create_employee(
            employee_code=employee_code,
            full_name="Apps Script Integration Test",
            request_id=str(uuid4()),
        )
        employee_id = created["id"]
        self.assertEqual(created["employee_code"], employee_code)

        loaded = self.repository.get_employee(employee_id)
        self.assertEqual(loaded["id"], employee_id)

        listed = self.repository.list_employees(search=employee_code)
        self.assertEqual(listed["total"], 1)

        updated = self.repository.update_employee(
            employee_id,
            {"full_name": "Apps Script Test Complete", "active": False},
            request_id=str(uuid4()),
        )
        self.assertFalse(updated["active"])


if __name__ == "__main__":
    unittest.main()
