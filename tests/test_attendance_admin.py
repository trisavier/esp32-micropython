"""Exercise the actual ASGI routes using only temporary databases."""
import asyncio
import base64
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend.config import get_settings
from backend import attendance_admin, face_service
from backend.main import app
from backend.sheets_repository import SheetsRepositoryResponseError
from backend.sqlite_repository import LOCAL_TZ, SQLiteRepository

BASE = "/api/v1/attendance/"
ORIGIN = "http://127.0.0.1:8000"


async def asgi(method, path, headers, body=b"", client="127.0.0.1"):
    """Small in-process HTTP harness. No TCP sockets, startup tasks or MQTT."""
    route, _, query = path.partition("?")
    scope = dict(
        type="http", asgi={"version": "3.0", "spec_version": "2.3"},
        method=method, scheme="http", http_version="1.1", path=route,
        raw_path=route.encode(), query_string=query.encode(), root_path="",
        headers=[(k.lower().encode(), v.encode()) for k, v in headers.items()],
        client=(client, 56789), server=("127.0.0.1", 8000),
    )
    messages = []

    async def send(message):
        messages.append(message)

    sent = False

    async def receive():
        nonlocal sent
        if sent:
            await asyncio.Event().wait()
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    await app(scope, receive, send)
    start, *parts = messages
    return start["status"], dict(start["headers"]), b"".join(p["body"] for p in parts)


class AttendanceAdminTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        cfg = replace(get_settings(), storage_backend="sqlite", sqlite_path=self.folder / "db.sqlite3")
        self.repo = SQLiteRepository(cfg)
        self.enterContext(patch.object(attendance_admin, "get_repository", return_value=self.repo))
        self.enterContext(patch.object(attendance_admin, "_FAILURES", attendance_admin.deque()))
        self.addCleanup(face_service.clear_face_event_cache)
        self.password = "Demo password " + str(uuid4())
        self.day = datetime.now(LOCAL_TZ).date().isoformat()
        self.employee = self.repo.create_employee(employee_code="TEST", full_name="Example")
        self.event = self.scan()
        self.payload = dict(password=self.password, attendance_date=self.day, scope="ALL",
                            employee_id=self.employee["id"], event_ids=[self.event["event_id"]])

    def scan(self, event_id=None):
        return self.repo.process_attendance(
            event_id=event_id or str(uuid4()), employee_id=self.employee["id"],
            device_id="esp32-s3-cam-01", source="face", confidence=0.87,
        )

    def call(self, path, body=None, *, method=None, client="127.0.0.1", **extra):
        headers = {"host": "127.0.0.1:8000", "origin": ORIGIN, "x-attendance-admin": "1",
                   "content-type": "application/json", **extra}
        method = method or ("GET" if body is None else "POST")
        status, _, data = asyncio.run(asgi(method, path if path.startswith("/") else BASE + path,
                                          headers, json.dumps(body).encode(), client))
        self.assertNotIn(self.password.encode(), data)
        return status, json.loads(data)

    def setup_password(self):
        self.assertEqual(200, self.call("admin-setup", {"password": self.password})[0])

    def delete_employee(self, employee, *, changes=None, **kwargs):
        body = dict(password=self.password, employee_code=employee["employee_code"],
                    updated_at=employee["updated_at"])
        return self.call(f"/api/v1/employees/{employee['id']}", {**body, **(changes or {})},
                         method="DELETE", **kwargs)

    def enroll(self, employee):
        vector = base64.b64encode(b"\x00\x00\x80\x3f" + bytes(2044)).decode("ascii")
        self.repo.replace_face_profiles(
            employee_id=employee["id"], model_name="arcface-test", enrollment_id=str(uuid4()),
            profiles=[dict(profile_id=str(uuid4()), profile_index=i, embedding_base64=vector)
                      for i in (1, 2, 3)],
        )
        return self.repo.get_employee(employee["id"])

    def test_employee_delete_rejects_unauthorized_missing_or_stale_targets(self):
        self.setup_password()
        employee = self.employee
        self.assertEqual(403, self.delete_employee(employee, client="192.168.1.10")[0])
        self.assertEqual(403, self.delete_employee(employee, **{"x-attendance-admin": ""})[0])
        self.assertEqual(401, self.delete_employee(employee, changes={"password": "wrong"})[0])
        self.assertEqual(404, self.delete_employee({**employee, "id": 999})[0])
        self.assertEqual(409, self.delete_employee(employee, changes={"employee_code": "OTHER"})[0])
        stale = {"updated_at": "2000-01-01T00:00:00.000+07:00"}
        self.assertEqual(409, self.delete_employee(employee, changes=stale)[0])
        self.assertFalse((self.folder / "backups").exists())
        self.assertEqual(employee, self.repo.get_employee(employee["id"]))

    def test_employee_delete_preserves_history_revokes_access_and_removes_all_face_batches(self):
        self.setup_password()
        employee = self.enroll(self.enroll(self.employee))
        other = self.enroll(self.repo.create_employee(employee_code="OTHER", full_name="Other"))
        slot = dict(device_id="esp32-s3-cam-01", finger_id=7)
        self.repo.bind_fingerprint_credential(employee_id=employee["id"], **slot)
        previous = self.repo.process_fingerprint_access(event_id=str(uuid4()), **slot)
        self.assertEqual("GRANTED", previous["access_result"])
        with patch("backend.employee_service.get_repository", return_value=self.repo):
            current = self.call(f"/api/v1/employees/{employee['id']}")[1]["data"]
        timestamp = datetime.fromisoformat(current["updated_at"]).isoformat(timespec="microseconds")
        status, result = self.delete_employee(current, changes={"updated_at": timestamp})
        self.assertEqual(200, status, result)
        data = result["data"]
        self.assertTrue(data["archived"])
        self.assertEqual((employee["id"], 6, 1),
                         (data["employee_id"], data["deleted_profiles"], data["revoked_fingerprints"]))
        saved = self.folder / "backups" / "before-employee-delete" / data["backup_file"]
        self.assertEqual(self.folder / "backups" / "before-employee-delete", saved.parent)
        snapshot = SQLiteRepository(replace(self.repo.settings, sqlite_path=saved), create=False)
        self.assertTrue(snapshot.get_employee(employee["id"])["active"])
        with snapshot.transaction() as conn:
            self.assertEqual(9, conn.execute("SELECT count(*) FROM face_profiles").fetchone()[0])
        with self.repo.transaction() as conn:
            self.assertEqual([other["id"]] * 3,
                             [r[0] for r in conn.execute("SELECT employee_id FROM face_profiles")])
            self.assertEqual(0, conn.execute("SELECT active FROM fingerprint_credentials").fetchone()[0])
            logs = conn.execute("SELECT response_json FROM request_log WHERE action='employees.delete'").fetchall()
            self.assertEqual(1, len(logs))
            self.assertNotIn(self.password, logs[0][0])
        self.assertEqual(other, self.repo.get_employee(other["id"]))
        self.assertEqual(self.event, self.repo.find_attendance_by_event_id(self.event["event_id"]))
        self.assertEqual(previous["event_id"], self.repo.list_access_events()["items"][0]["event_id"])
        denied = self.repo.process_fingerprint_access(event_id=str(uuid4()), **slot)
        self.assertEqual(("DENIED", "KEEP_LOCKED"), (denied["access_result"], denied["door_action"]))
        archived = self.repo.get_employee(employee["id"])
        self.assertFalse(archived["active"])
        self.assertEqual(409, self.delete_employee(archived)[0])

    def test_employee_delete_archives_attendance_only_or_unused_fingerprint_slot(self):
        self.setup_password()
        linked = self.repo.create_employee(employee_code="LINK", full_name="Linked")
        self.repo.bind_fingerprint_credential(employee_id=linked["id"], device_id="esp32-s3-cam-01", finger_id=8)
        for employee in (self.employee, linked):
            with self.subTest(code=employee["employee_code"]):
                status, result = self.delete_employee(employee)
                self.assertEqual(200, status, result)
                self.assertTrue(result["data"]["archived"])
                self.assertFalse(self.repo.get_employee(employee["id"])["active"])

    def test_employee_delete_allows_reusing_a_mistyped_code_with_faces_only(self):
        self.setup_password()
        typo = self.enroll(self.repo.create_employee(employee_code="TYPO", full_name="Typo"))
        status, result = self.delete_employee(typo)
        self.assertEqual(200, status, result)
        data = result["data"]
        self.assertFalse(data["archived"])
        self.assertEqual((3, 0), (data["deleted_profiles"], data["revoked_fingerprints"]))
        self.assertEqual(404, self.delete_employee(typo)[0])
        corrected = self.repo.create_employee(employee_code="TYPO", full_name="Corrected")
        self.assertNotEqual(typo["id"], corrected["id"])
        self.assertEqual(self.employee, self.repo.get_employee(self.employee["id"]))

    def test_employee_delete_backup_failure_keeps_employee_profiles_and_fingerprint(self):
        self.setup_password()
        employee = self.enroll(self.employee)
        slot = dict(device_id="esp32-s3-cam-01", finger_id=7)
        self.repo.bind_fingerprint_credential(employee_id=employee["id"], **slot)
        blocked = self.folder / "backups" / "before-employee-delete"
        blocked.parent.mkdir()
        blocked.touch()
        status, result = self.delete_employee(employee)
        self.assertIn(status, (500, 503), result)
        self.assertNotIn(str(self.folder), str(result))
        self.assertEqual(employee, self.repo.get_employee(employee["id"]))
        with self.repo.transaction() as conn:
            self.assertEqual(3, conn.execute("SELECT count(*) FROM face_profiles").fetchone()[0])
            self.assertIsNone(conn.execute("SELECT 1 FROM request_log WHERE action='employees.delete'").fetchone())
        access = self.repo.process_fingerprint_access(event_id=str(uuid4()), **slot)
        self.assertEqual("GRANTED", access["access_result"])

    def test_setup_is_local_only_requires_explicit_header_and_cannot_replace_password(self):
        for kw in [{"client": "192.168.1.9"}, {"host": "example.invalid"},
                   {"origin": "http://localhost:1880"}, {"x-attendance-admin": ""},
                   {"x-forwarded-for": "127.0.0.1"}]:
            self.assertEqual(403, self.call("admin-setup", {"password": self.password}, **kw)[0])
        self.assertFalse(self.call("admin-status")[1]["data"]["configured"])
        self.assertEqual(409, self.call("reset-today", self.payload)[0])
        self.assertEqual(422, self.call("admin-setup", {"password": " " * 10})[0])
        self.setup_password()
        self.assertEqual(409, self.call("admin-setup", {"password": "replacement"})[0])
        self.assertTrue(self.call("admin-status")[1]["data"]["configured"])
        verifier = (self.folder / attendance_admin._ADMIN_FILE).read_bytes()
        self.assertNotIn(self.password.encode(), verifier)
        self.assertTrue(self.repo.find_attendance_by_event_id(self.event["event_id"]))

    def test_failed_auth_and_changed_selection_do_not_write_a_backup_or_delete(self):
        self.setup_password()
        self.assertEqual(409, self.call("reset-today", {**self.payload, "event_ids": ["other"]})[0])
        self.assertEqual(422, self.call("reset-today", {**self.payload, "scope": "CHECK_IN"})[0])
        self.assertEqual(403, self.call("reset-today", self.payload, client="192.168.1.5")[0])
        for _ in range(5):
            self.assertEqual(401, self.call("reset-today", {**self.payload, "password": "wrong"})[0])
        self.assertEqual(429, self.call("reset-today", self.payload)[0])
        self.assertFalse((self.folder / "backups").exists())
        self.assertTrue(self.repo.find_attendance_by_event_id(self.event["event_id"]))

    def test_reset_discards_cache_and_rejects_late_http_retries_but_allows_new_scan(self):
        self.setup_password()
        event_id = self.event["event_id"]
        before = face_service._EVENT_GENERATION
        face_service._cache_event(event_id, self.event, before)
        self.assertIsNotNone(face_service._cached_event(event_id))
        status, result = self.call("reset-today", self.payload)
        self.assertEqual(200, status)
        self.assertEqual(1, result["data"]["deleted_count"])
        self.assertTrue((self.folder / "backups" / "before-attendance-reset" /
                         result["data"]["backup_file"]).is_file())
        self.assertIsNone(face_service._cached_event(event_id))
        face_service._cache_event(event_id, self.event, before)
        self.assertIsNone(face_service._cached_event(event_id))
        with self.assertRaises(SheetsRepositoryResponseError) as error:
            self.scan(event_id)
        self.assertEqual("EVENT_ID_CONFLICT", error.exception.code)
        new_event = self.scan()
        self.assertEqual("CHECK_IN", new_event["attendance_action"])
        self.assertEqual(409, self.call("reset-today", self.payload)[0])
        self.assertTrue(self.repo.find_attendance_by_event_id(new_event["event_id"]))

    def test_non_sqlite_backend_has_no_reset_action(self):
        with patch.object(attendance_admin, "get_repository", return_value=object()):
            status, result = self.call("reset-today", self.payload)
            self.assertEqual((409, "SQLITE_REQUIRED"), (status, result["error"]["code"]))
