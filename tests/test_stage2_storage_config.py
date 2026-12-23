"""Stage 2 migration configuration tests with no network dependency."""

import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from backend.config import Settings
from backend.sheets_repository import SheetsRepository


PROJECT_ROOT = Path(__file__).resolve().parent.parent
VALID_SHEETS_ENV = {
    "STORAGE_BACKEND": "google_sheets",
    "APPS_SCRIPT_URL": (
        "https://script.google.com/macros/s/TEST_DEPLOYMENT_IDENTIFIER/exec"
    ),
    "APPS_SCRIPT_TOKEN": "test-secret-token-with-at-least-24-characters",
    "APPS_SCRIPT_TIMEOUT_SECONDS": "15",
    "STORE_FACE_IMAGES": "true",
}


class Stage2StorageConfigTests(unittest.TestCase):
    def test_google_sheets_settings_are_validated(self) -> None:
        with patch.dict(os.environ, VALID_SHEETS_ENV, clear=False):
            settings = Settings.from_environment()

        self.assertEqual(settings.storage_backend, "google_sheets")
        self.assertEqual(settings.apps_script_timeout_seconds, 15)
        self.assertTrue(settings.store_face_images)
        settings.validate_selected_storage()

    def test_invalid_storage_backend_is_rejected(self) -> None:
        with patch.dict(os.environ, {"STORAGE_BACKEND": "spreadsheet"}, clear=False):
            with self.assertRaisesRegex(ValueError, "STORAGE_BACKEND"):
                Settings.from_environment()

    def test_placeholder_apps_script_token_is_rejected(self) -> None:
        environment = dict(VALID_SHEETS_ENV)
        environment["APPS_SCRIPT_TOKEN"] = "YOUR_RANDOM_SECRET_TOKEN"
        with patch.dict(os.environ, environment, clear=False):
            settings = Settings.from_environment()

        with self.assertRaisesRegex(ValueError, "APPS_SCRIPT_TOKEN"):
            settings.validate_apps_script_credentials()

    def test_placeholder_apps_script_url_is_rejected(self) -> None:
        environment = dict(VALID_SHEETS_ENV)
        environment["APPS_SCRIPT_URL"] = (
            "https://script.google.com/macros/s/YOUR_DEPLOYMENT_ID/exec"
        )
        with patch.dict(os.environ, environment, clear=False):
            settings = Settings.from_environment()

        with self.assertRaisesRegex(ValueError, "APPS_SCRIPT_URL"):
            settings.validate_apps_script_credentials()

    def test_repository_repr_does_not_expose_token(self) -> None:
        with patch.dict(os.environ, VALID_SHEETS_ENV, clear=False):
            settings = Settings.from_environment()
        repository = SheetsRepository(settings)

        self.assertEqual(repository.timeout_seconds, 15)
        self.assertNotIn(VALID_SHEETS_ENV["APPS_SCRIPT_TOKEN"], repr(repository))
        self.assertNotIn(VALID_SHEETS_ENV["APPS_SCRIPT_TOKEN"], repr(settings))

    def test_apps_script_source_keeps_private_drive_policy(self) -> None:
        script_directory = PROJECT_ROOT / "google_apps_script"
        code = (script_directory / "Code.gs").read_text(encoding="utf-8")
        setup = (script_directory / "Setup.gs").read_text(encoding="utf-8")
        manifest = json.loads(
            (script_directory / "appsscript.json").read_text(encoding="utf-8")
        )

        self.assertIn("stage11-access-history-v1", code)
        self.assertIn("setupSmartAttendance", setup)
        self.assertIn("LockService.getScriptLock", code + setup)
        self.assertNotIn("DriveApp", code + setup)
        self.assertNotIn("ANYONE_WITH_LINK", code + setup)
        for sheet_name in (
            "Employees",
            "FaceProfiles",
            "Devices",
            "FingerprintCredentials",
            "AttendanceEvents",
            "AccessEvents",
            "RequestLog",
        ):
            self.assertIn(sheet_name, setup)
        self.assertNotIn("RfidCards", setup)
        self.assertEqual(manifest["timeZone"], "Asia/Ho_Chi_Minh")
        self.assertEqual(manifest["runtimeVersion"], "V8")

    def test_camera_device_rotation_setting_accepts_quarter_turns_only(self) -> None:
        for angle in ("0", "90", "180", "270"):
            environment = dict(VALID_SHEETS_ENV)
            environment["CAMERA_DEVICE_ROTATION_DEG"] = angle
            with patch.dict(os.environ, environment, clear=False):
                settings = Settings.from_environment()
            self.assertEqual(int(angle), settings.camera_device_rotation_deg)

        invalid_env = dict(VALID_SHEETS_ENV)
        invalid_env["CAMERA_DEVICE_ROTATION_DEG"] = "45"
        with patch.dict(os.environ, invalid_env, clear=False):
            with self.assertRaisesRegex(ValueError, "CAMERA_DEVICE_ROTATION_DEG"):
                Settings.from_environment()


if __name__ == "__main__":
    unittest.main()
