"""Stage 6 Face AI contract, model, and real-MySQL tests."""

import os
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

import cv2
import numpy as np
from pydantic import ValidationError

from backend.config import get_settings
from backend.database import database_cursor
from backend.face_service import (
    FaceEmployeeInactiveError,
    FaceNotRecognizedError,
    FaceValidationError,
    NoFaceError,
    delete_face_profiles,
    enroll_face,
    get_face_engine,
    recognize_face,
)
from backend.main import FACE_TEST_PAGE, app, face_test_page
from backend.schemas import FaceRecognitionMetadata


MYSQL_TESTS_ENABLED = os.getenv("RUN_MYSQL_INTEGRATION_TESTS") == "1"
MODEL_TESTS_ENABLED = os.getenv("RUN_FACE_MODEL_TESTS") == "1"


def embedding(index: int) -> np.ndarray:
    result = np.zeros(128, dtype=np.float32)
    result[index] = 1.0
    return result


class Stage6FaceContractTests(unittest.TestCase):
    """Validate routes, UUID rules, and request-size rules without MySQL."""

    def test_face_routes_are_registered(self) -> None:
        routes = {
            (method, route.path)
            for route in app.routes
            for method in getattr(route, "methods", set())
        }
        self.assertIn(("POST", "/api/v1/faces/enroll"), routes)
        self.assertIn(("POST", "/api/v1/faces/recognize"), routes)
        self.assertIn(("DELETE", "/api/v1/faces/{employee_id}"), routes)
        self.assertIn(("GET", "/face-test"), routes)

    def test_face_test_page_is_local_and_calls_existing_apis(self) -> None:
        response = face_test_page()
        self.assertEqual(FACE_TEST_PAGE, response.path)
        page = FACE_TEST_PAGE.read_text(encoding="utf-8")
        for endpoint in (
            "/api/v1/employees",
            "/api/v1/faces/enroll",
            "/api/v1/faces/recognize",
            "/api/v1/attendance",
        ):
            self.assertIn(endpoint, page)
        self.assertNotIn("innerHTML", page)

    def test_openapi_marks_face_uploads_as_binary(self) -> None:
        schema = app.openapi()

        def request_property(path: str, property_name: str) -> dict:
            request_schema = schema["paths"][path]["post"]["requestBody"][
                "content"
            ]["multipart/form-data"]["schema"]
            component_name = request_schema["$ref"].rsplit("/", 1)[-1]
            return schema["components"]["schemas"][component_name]["properties"][
                property_name
            ]

        enroll_files = request_property("/api/v1/faces/enroll", "files")
        recognize_file = request_property("/api/v1/faces/recognize", "file")
        self.assertEqual("binary", enroll_files["items"]["format"])
        self.assertEqual("binary", recognize_file["format"])

    def test_recognition_metadata_requires_uuid_v4(self) -> None:
        with self.assertRaises(ValidationError):
            FaceRecognitionMetadata(
                device_id="device-01",
                event_id=UUID("00000000-0000-1000-8000-000000000000"),
                correlation_id=uuid4(),
            )

    def test_enrollment_requires_three_to_five_images(self) -> None:
        with self.assertRaisesRegex(FaceValidationError, "between 3 and 5"):
            enroll_face(1, [b"one", b"two"])


@unittest.skipUnless(MODEL_TESTS_ENABLED, "Face model tests are opt-in")
class Stage6FaceModelTests(unittest.TestCase):
    """Load the real ONNX models and exercise a no-face inference."""

    def test_models_load_and_blank_jpeg_returns_no_face(self) -> None:
        settings = get_settings()
        self.assertTrue(settings.face_detector_model.is_file())
        self.assertTrue(settings.face_recognizer_model.is_file())
        blank = np.zeros((480, 640, 3), dtype=np.uint8)
        encoded, jpeg = cv2.imencode(".jpg", blank)
        self.assertTrue(encoded)

        with self.assertRaises(NoFaceError):
            get_face_engine().extract_embedding(jpeg.tobytes())


@unittest.skipUnless(MYSQL_TESTS_ENABLED, "MySQL integration tests are opt-in")
class Stage6FaceMySQLTests(unittest.TestCase):
    """Exercise profile and attendance integration on the local MySQL database."""

    def setUp(self) -> None:
        suffix = uuid4().hex[:12].upper()
        self.employee_code = f"S6E{suffix}"
        self.device_id = f"stage6-device-{suffix.lower()}"
        with database_cursor(commit=True) as cursor:
            cursor.execute(
                "INSERT INTO employees (employee_code, full_name, active) "
                "VALUES (%s, %s, TRUE)",
                (self.employee_code, "Stage 6 Face Test"),
            )
            self.employee_id = int(cursor.lastrowid)
            cursor.execute(
                "INSERT INTO devices (device_id, name, active, status) "
                "VALUES (%s, %s, TRUE, 'UNKNOWN')",
                (self.device_id, "Stage 6 Test Device"),
            )

    def tearDown(self) -> None:
        with database_cursor(commit=True) as cursor:
            cursor.execute(
                "DELETE FROM attendance_events WHERE employee_id = %s",
                (self.employee_id,),
            )
            cursor.execute(
                "DELETE FROM face_profiles WHERE employee_id = %s",
                (self.employee_id,),
            )
            cursor.execute(
                "DELETE FROM devices WHERE device_id = %s",
                (self.device_id,),
            )
            cursor.execute(
                "DELETE FROM employees WHERE id = %s",
                (self.employee_id,),
            )

    def metadata(self, *, event_id=None) -> FaceRecognitionMetadata:
        return FaceRecognitionMetadata(
            device_id=self.device_id,
            event_id=event_id or uuid4(),
            correlation_id=uuid4(),
        )

    def test_enrollment_replaces_active_profiles_and_delete_is_idempotent(self) -> None:
        with patch(
            "backend.face_service.extract_face_embedding",
            side_effect=[embedding(0), embedding(1), embedding(2)],
        ):
            first = enroll_face(self.employee_id, [b"a", b"b", b"c"])

        self.assertEqual(3, first["accepted_images"])
        self.assertTrue(first["profile_active"])
        with database_cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS total, SUM(active) AS active_total, "
                "MIN(OCTET_LENGTH(embedding)) AS embedding_bytes "
                "FROM face_profiles WHERE employee_id = %s",
                (self.employee_id,),
            )
            first_counts = cursor.fetchone()
        self.assertEqual(3, int(first_counts["total"]))
        self.assertEqual(3, int(first_counts["active_total"]))
        self.assertEqual(512, int(first_counts["embedding_bytes"]))

        with patch(
            "backend.face_service.extract_face_embedding",
            return_value=embedding(0),
        ):
            enroll_face(self.employee_id, [b"d", b"e", b"f"])

        with database_cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS total, SUM(active) AS active_total "
                "FROM face_profiles WHERE employee_id = %s",
                (self.employee_id,),
            )
            replaced_counts = cursor.fetchone()
        self.assertEqual(6, int(replaced_counts["total"]))
        self.assertEqual(3, int(replaced_counts["active_total"]))

        self.assertEqual(3, delete_face_profiles(self.employee_id)["deleted_profiles"])
        self.assertEqual(0, delete_face_profiles(self.employee_id)["deleted_profiles"])

    def test_failed_extraction_does_not_write_partial_profiles(self) -> None:
        with patch(
            "backend.face_service.extract_face_embedding",
            side_effect=[embedding(0), NoFaceError("no face")],
        ):
            with self.assertRaises(NoFaceError):
                enroll_face(self.employee_id, [b"a", b"b", b"c"])

        with database_cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS total FROM face_profiles WHERE employee_id = %s",
                (self.employee_id,),
            )
            self.assertEqual(0, int(cursor.fetchone()["total"]))

    def test_recognition_creates_attendance_and_replay_skips_ai(self) -> None:
        with patch(
            "backend.face_service.extract_face_embedding",
            return_value=embedding(0),
        ):
            enroll_face(self.employee_id, [b"a", b"b", b"c"])

        event_id = uuid4()
        metadata = self.metadata(event_id=event_id)
        with patch(
            "backend.face_service.extract_face_embedding",
            return_value=embedding(0),
        ):
            first = recognize_face(metadata, b"recognized")

        self.assertEqual("face", first["source"])
        self.assertEqual("CHECK_IN", first["attendance_action"])
        self.assertEqual(self.employee_id, first["employee"]["id"])
        self.assertAlmostEqual(1.0, first["confidence"], places=5)

        with patch(
            "backend.face_service.extract_face_embedding",
            side_effect=AssertionError("AI must not run for an idempotent replay"),
        ):
            replay = recognize_face(metadata, b"not-even-a-jpeg")
        self.assertEqual(first, replay)

        with database_cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS total FROM attendance_events WHERE event_id = %s",
                (str(event_id),),
            )
            self.assertEqual(1, int(cursor.fetchone()["total"]))

    def test_unmatched_embedding_is_not_recognized(self) -> None:
        with patch(
            "backend.face_service.extract_face_embedding",
            return_value=embedding(0),
        ):
            enroll_face(self.employee_id, [b"a", b"b", b"c"])

        with patch(
            "backend.face_service.extract_face_embedding",
            return_value=embedding(1),
        ):
            with self.assertRaises(FaceNotRecognizedError):
                recognize_face(self.metadata(), b"stranger")

    def test_inactive_employee_cannot_enroll(self) -> None:
        with database_cursor(commit=True) as cursor:
            cursor.execute(
                "UPDATE employees SET active = FALSE WHERE id = %s",
                (self.employee_id,),
            )
        with self.assertRaises(FaceEmployeeInactiveError):
            enroll_face(self.employee_id, [b"a", b"b", b"c"])


if __name__ == "__main__":
    unittest.main()
