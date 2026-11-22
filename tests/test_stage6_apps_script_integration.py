"""Opt-in real Apps Script round-trip tests for Stage 6 face profiles."""

import base64
import os
import unittest
from uuid import uuid4

import numpy as np

from backend.config import get_settings
from backend.face_service import (
    deserialize_embedding_base64,
    serialize_embedding_base64,
)
from backend.sheets_repository import SheetsRepository


RUN_INTEGRATION = os.getenv("RUN_STAGE6_APPS_SCRIPT_INTEGRATION_TESTS") == "1"


@unittest.skipUnless(RUN_INTEGRATION, "Stage 6 Apps Script tests are opt-in")
class Stage6AppsScriptIntegrationTests(unittest.TestCase):
    """Exercise a real face batch, active listing, and pointer-only deletion."""

    @classmethod
    def setUpClass(cls) -> None:
        get_settings.cache_clear()
        settings = get_settings()
        if settings.storage_backend != "google_sheets":
            raise RuntimeError("STORAGE_BACKEND must be google_sheets")
        cls.settings = settings
        cls.repository = SheetsRepository(settings)

    def test_embedding_round_trip_replace_list_and_delete(self) -> None:
        code = f"S6FACE{uuid4().hex[:10].upper()}"
        employee = self.repository.create_employee(
            employee_code=code,
            full_name="Stage 6 Face Storage Integration",
            request_id=str(uuid4()),
        )
        employee_id = employee["id"]
        self.addCleanup(
            self.repository.update_employee,
            employee_id,
            {"active": False},
            request_id=str(uuid4()),
        )
        self.addCleanup(
            self.repository.delete_face_profiles,
            employee_id,
            request_id=str(uuid4()),
        )

        enrollment_id = str(uuid4())
        expected: dict[str, bytes] = {}
        profiles = []
        for index in range(1, 4):
            vector = np.zeros(128, dtype=np.float32)
            vector[index - 1] = 1.0
            encoded = serialize_embedding_base64(vector)
            profile_id = str(uuid4())
            expected[profile_id] = base64.b64decode(encoded)
            profiles.append(
                {
                    "profile_id": profile_id,
                    "profile_index": index,
                    "embedding_base64": encoded,
                }
            )

        replaced = self.repository.replace_face_profiles(
            employee_id=employee_id,
            enrollment_id=enrollment_id,
            model_name=self.settings.face_model_name,
            profiles=profiles,
            request_id=str(uuid4()),
        )
        self.assertEqual(3, replaced["accepted_images"])

        active = self.repository.list_active_face_profiles(
            model_name=self.settings.face_model_name
        )
        own_profiles = [
            profile
            for profile in active["items"]
            if int(profile["employee_id"]) == employee_id
        ]
        self.assertEqual(3, len(own_profiles))
        for profile in own_profiles:
            encoded = profile["embedding_base64"]
            self.assertEqual(expected[profile["profile_id"]], base64.b64decode(encoded))
            self.assertEqual(128, deserialize_embedding_base64(encoded).size)

        deleted = self.repository.delete_face_profiles(
            employee_id, request_id=str(uuid4())
        )
        self.assertEqual(3, deleted["deleted_profiles"])
        active_after = self.repository.list_active_face_profiles(
            model_name=self.settings.face_model_name
        )
        self.assertFalse(
            any(int(item["employee_id"]) == employee_id for item in active_after["items"])
        )


if __name__ == "__main__":
    unittest.main()
