"""Repository-level profile tests using only a temporary SQLite database."""

import base64
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
import struct
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from backend.config import get_settings
from backend.sheets_repository import SheetsRepositoryResponseError
from backend.sqlite_repository import SQLiteRepository


def batch(dimension=512, count=3):
    profiles = []
    for i in range(count):
        vector = bytearray(dimension * 4)
        struct.pack_into("<f", vector, i * 4, 1.0)
        profiles.append({
            "profile_id": str(uuid4()),
            "profile_index": i + 1,
            "embedding_base64": base64.b64encode(vector).decode("ascii"),
        })
    return {
        "model_name": "arcface-test" if dimension == 512 else "sface-test",
        "enrollment_id": str(uuid4()),
        "profiles": profiles,
    }


class SQLiteProfileTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.sqlite3"
        settings = replace(get_settings(), storage_backend="sqlite", sqlite_path=self.path)
        self.repo = SQLiteRepository(settings)
        self.person = self.repo.create_employee(employee_code=" NV02 ", full_name="  Đặng Minh  ")
        self.employee_id = self.person["id"]

    def assertCode(self, code, method, *args, **kwargs):
        with self.assertRaises(SheetsRepositoryResponseError) as error:
            method(*args, **kwargs)
        self.assertEqual(code, error.exception.code)

    def test_employee_filters_unicode_pagination_and_partial_updates(self):
        first = self.repo.create_employee(employee_code="NV01", full_name="A_B", active=False)
        self.assertEqual(first, self.repo.list_employees(page_size=1)["items"][0])
        second = self.repo.list_employees(page=2, page_size=1)
        self.assertEqual(2, second["total"])
        self.assertEqual([self.person], second["items"])
        self.assertEqual([first], self.repo.list_employees(search="_")["items"])
        self.assertEqual([self.person], self.repo.list_employees(active=True, search="ĐẶNG")["items"])
        self.assertEqual("NV02", self.person["employee_code"])
        self.assertEqual("Đặng Minh", self.person["full_name"])
        self.assertEqual(timedelta(hours=7), datetime.fromisoformat(self.person["created_at"]).utcoffset())
        self.assertCode("EMPLOYEE_CODE_EXISTS", self.repo.create_employee,
                        employee_code="nv02", full_name="Different")
        self.assertCode("EMPLOYEE_NOT_FOUND", self.repo.get_employee, 999)
        self.assertCode("VALIDATION_ERROR", self.repo.update_employee, self.employee_id, {})
        self.assertCode("VALIDATION_ERROR", self.repo.update_employee, self.employee_id, {"active": "false"})
        self.repo.update_employee(self.employee_id, {"full_name": " Updated "})
        changed = self.repo.update_employee(self.employee_id, {"active": False})
        self.assertEqual("Updated", changed["full_name"])
        self.assertIs(changed["active"], False)
        self.assertEqual(changed, self.repo.get_employee(self.employee_id))
        self.assertEqual(0, self.repo.list_employees(active=True)["total"])

    def test_device_filter_and_lookup_match(self):
        device = self.repo.get_device("esp32-s3-cam-01")
        self.assertIs(device["active"], True)
        self.assertIn(device["status"], {"UNKNOWN", "OFFLINE", "ONLINE"})
        self.assertIn(device, self.repo.list_devices(active=True, status=device["status"].lower())["items"])
        self.assertEqual([], self.repo.list_devices(active=False)["items"])
        self.assertCode("DEVICE_NOT_FOUND", self.repo.get_device, "missing-device")
        self.assertCode("VALIDATION_ERROR", self.repo.list_devices, status="bad")
        self.assertCode("VALIDATION_ERROR", self.repo.list_devices, page_size=101)

    def test_enrollment_switch_deactivation_and_removal_retain_audit_rows(self):
        old = batch(dimension=128)
        new = batch(count=5)
        self.repo.replace_face_profiles(employee_id=self.employee_id, **old)
        active = self.repo.list_active_face_profiles
        self.assertEqual(3, active(model_name=old["model_name"])["total"])
        result = self.repo.replace_face_profiles(employee_id=self.employee_id, **new)
        self.assertEqual(5, result["accepted_images"])
        self.assertEqual(0, active(model_name=old["model_name"])["total"])
        items = active(model_name=new["model_name"])["items"]
        self.assertEqual(
            [dict(item, employee_id=self.employee_id, enrollment_id=new["enrollment_id"],
                  model_name=new["model_name"]) for item in new["profiles"]],
            items,
        )
        self.repo.update_employee(self.employee_id, {"active": False})
        self.assertEqual(0, active(model_name=new["model_name"])["total"])
        self.assertCode("EMPLOYEE_INACTIVE", self.repo.replace_face_profiles, employee_id=self.employee_id, **batch())
        self.repo.update_employee(self.employee_id, {"active": True})
        self.assertEqual(5, active(model_name=new["model_name"])["total"])
        self.assertEqual(5, self.repo.delete_face_profiles(self.employee_id)["deleted_profiles"])
        self.assertEqual(0, self.repo.delete_face_profiles(self.employee_id)["deleted_profiles"])
        self.assertEqual(0, active(model_name=new["model_name"])["total"])
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(8, conn.execute("SELECT count(*) FROM face_profiles").fetchone()[0])
            self.assertIsNone(conn.execute("SELECT active_face_enrollment_id FROM employees").fetchone()[0])

    def test_rejected_replacements_leave_existing_batch_intact(self):
        existing = batch()
        self.repo.replace_face_profiles(employee_id=self.employee_id, **existing)
        before = self.repo.list_active_face_profiles(model_name=existing["model_name"])
        self.assertCode("ENROLLMENT_ID_EXISTS", self.repo.replace_face_profiles,
                        employee_id=self.employee_id, **existing)
        for field, value, code in (
            ("profile_id", existing["profiles"][0]["profile_id"], "PROFILE_ID_EXISTS"),
            ("profile_index", 1, "VALIDATION_ERROR"),
            ("embedding_base64", base64.b64encode(bytes(511)).decode("ascii"), "VALIDATION_ERROR"),
            ("embedding_base64", "!" * 2732, "VALIDATION_ERROR"),
        ):
            with self.subTest(field=field, code=code):
                invalid = batch()
                invalid["profiles"][-1][field] = value
                self.assertCode(code, self.repo.replace_face_profiles, employee_id=self.employee_id, **invalid)
        self.assertEqual(before, self.repo.list_active_face_profiles(model_name=existing["model_name"]))
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(3, conn.execute("SELECT count(*) FROM face_profiles").fetchone()[0])
