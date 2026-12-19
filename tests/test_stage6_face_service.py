"""Stage 6 Face AI contract and Apps Script-backed service tests."""

import base64
import os
import unittest
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import cv2
import numpy as np
from pydantic import ValidationError

from backend import face_service
from backend.config import get_settings
from backend.face_service import (
    FaceEmployeeInactiveError,
    FaceModelDataError,
    FaceNotRecognizedError,
    FaceValidationError,
    NoFaceError,
    clear_face_event_cache,
    clear_face_profile_cache,
    delete_face_profiles,
    deserialize_embedding_base64,
    enroll_face,
    get_face_engine,
    recognize_face,
    serialize_embedding_base64,
    _decode_image,
    warm_face_runtime,
)
from backend.main import FACE_TEST_PAGE, app, face_test_page, faces_recognize
from backend.schemas import FaceRecognitionMetadata


MODEL_TESTS_ENABLED = os.getenv("RUN_FACE_MODEL_TESTS") == "1"


def embedding(index: int) -> np.ndarray:
    result = np.zeros(128, dtype=np.float32)
    result[index] = 1.0
    return result


def active_profile(employee_id: int, vector: np.ndarray) -> dict:
    return {
        "profile_id": str(uuid4()),
        "enrollment_id": str(uuid4()),
        "employee_id": employee_id,
        "profile_index": 1,
        "embedding_base64": serialize_embedding_base64(vector),
        "model_name": get_settings().face_model_name,
    }


class Stage6FaceContractTests(unittest.TestCase):
    """Validate routes, UUID rules, upload limits, and embedding format."""

    def tearDown(self) -> None:
        clear_face_profile_cache()
        clear_face_event_cache()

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

    def test_embedding_round_trip_is_exact_little_endian_float32(self) -> None:
        source = np.arange(1, 129, dtype=np.float32)
        source /= np.linalg.norm(source)
        encoded = serialize_embedding_base64(source)
        raw = base64.b64decode(encoded)
        restored = deserialize_embedding_base64(encoded)

        self.assertEqual(512, len(raw))
        self.assertEqual(source.astype("<f4").tobytes(), raw)
        np.testing.assert_array_equal(source, restored)

    def test_embedding_decoder_rejects_wrong_size_and_non_finite_values(self) -> None:
        with self.assertRaises(FaceModelDataError):
            deserialize_embedding_base64(base64.b64encode(b"short").decode("ascii"))
        invalid = embedding(0)
        invalid[1] = np.nan
        encoded = base64.b64encode(invalid.astype("<f4").tobytes()).decode("ascii")
        with self.assertRaises(FaceModelDataError):
            deserialize_embedding_base64(encoded)

    def test_image_decoder_accepts_common_non_jpeg_formats(self) -> None:
        image = np.full((32, 32, 3), 220, dtype=np.uint8)
        for extension in (".png", ".bmp"):
            encoded, payload = cv2.imencode(extension, image)
            self.assertTrue(encoded)
            decoded = _decode_image(payload.tobytes())
            self.assertEqual((32, 32), decoded.shape[:2])

    def test_image_decoder_repairs_missing_jpeg_end_marker(self) -> None:
        image = np.full((32, 32, 3), 220, dtype=np.uint8)
        encoded, payload = cv2.imencode(".jpg", image)
        self.assertTrue(encoded)
        decoded = _decode_image(payload.tobytes()[:-2])
        self.assertEqual((32, 32), decoded.shape[:2])

    def test_center_scan_region_excludes_outer_half_of_camera_frame(self) -> None:
        image = np.arange(480 * 640, dtype=np.int32).reshape(480, 640)
        region = face_service._center_scan_region(image)
        self.assertEqual((336, 448), region.shape)
        self.assertEqual(image[72, 96], region[0, 0])
        self.assertEqual(image[407, 543], region[-1, -1])

    def test_device_scan_header_selects_center_region(self) -> None:
        from io import BytesIO
        from fastapi import UploadFile

        with patch("backend.main.recognize_face", return_value={}) as recognize:
            faces_recognize(
                "esp32-s3-cam-01",
                uuid4(),
                uuid4(),
                UploadFile(file=BytesIO(b"camera-jpeg")),
                "center",
            )
        self.assertTrue(recognize.call_args.kwargs["center_region"])


class Stage6FaceAppsScriptServiceTests(unittest.TestCase):
    """Verify enrollment, cache, matching, deletion, and attendance boundaries."""

    def setUp(self) -> None:
        clear_face_profile_cache()
        clear_face_event_cache()
        self.repository = Mock()
        self.repository.get_employee.return_value = {"id": 12, "active": True}
        self.repository.get_device.return_value = {
            "device_id": "esp32-s3-cam-01",
            "active": True,
        }

    def tearDown(self) -> None:
        clear_face_profile_cache()
        clear_face_event_cache()

    def metadata(self, *, event_id=None) -> FaceRecognitionMetadata:
        return FaceRecognitionMetadata(
            device_id="esp32-s3-cam-01",
            event_id=event_id or uuid4(),
            correlation_id=uuid4(),
        )

    def test_enrollment_sends_three_base64_profiles_and_invalidates_cache(self) -> None:
        self.repository.replace_face_profiles.return_value = {
            "employee_id": 12,
            "model_name": get_settings().face_model_name,
            "accepted_images": 3,
            "profile_active": True,
        }
        with (
            patch("backend.face_service._repository", return_value=self.repository),
            patch(
                "backend.face_service.extract_face_embedding",
                side_effect=[embedding(0), embedding(1), embedding(2)],
            ),
        ):
            result = enroll_face(12, [b"a", b"b", b"c"])

        self.assertEqual(3, result["accepted_images"])
        call = self.repository.replace_face_profiles.call_args.kwargs
        self.assertEqual(12, call["employee_id"])
        self.assertEqual([1, 2, 3], [item["profile_index"] for item in call["profiles"]])
        for item in call["profiles"]:
            self.assertEqual(512, len(base64.b64decode(item["embedding_base64"])))

    def test_failed_extraction_does_not_write_partial_profiles(self) -> None:
        with (
            patch("backend.face_service._repository", return_value=self.repository),
            patch(
                "backend.face_service.extract_face_embedding",
                side_effect=[embedding(0), NoFaceError("no face")],
            ),
        ):
            with self.assertRaisesRegex(NoFaceError, "image 2/3"):
                enroll_face(12, [b"a", b"b", b"c"])
        self.repository.replace_face_profiles.assert_not_called()

    def test_inactive_employee_cannot_enroll(self) -> None:
        self.repository.get_employee.return_value = {"id": 12, "active": False}
        with patch("backend.face_service._repository", return_value=self.repository):
            with self.assertRaises(FaceEmployeeInactiveError):
                enroll_face(12, [b"a", b"b", b"c"])

    def test_active_profile_cache_avoids_reloading_each_match(self) -> None:
        self.repository.list_active_face_profiles.return_value = {
            "items": [active_profile(12, embedding(0))],
            "total": 1,
        }
        with patch("backend.face_service._repository", return_value=self.repository):
            self.assertEqual(12, face_service._match_employee(embedding(0))[0])
            self.assertEqual(12, face_service._match_employee(embedding(0))[0])
        self.repository.list_active_face_profiles.assert_called_once()

    def test_preview_warmup_loads_models_and_active_profiles(self) -> None:
        with (
            patch("backend.face_service.get_face_engine") as engine,
            patch(
                "backend.face_service._active_profiles",
                return_value=((12, embedding(0)),),
            ) as profiles,
        ):
            self.assertEqual({"active_profiles": 1}, warm_face_runtime())
        engine.assert_called_once_with()
        profiles.assert_called_once_with()

    def test_unmatched_embedding_is_not_recognized(self) -> None:
        self.repository.list_active_face_profiles.return_value = {
            "items": [active_profile(12, embedding(0))],
            "total": 1,
        }
        with patch("backend.face_service._repository", return_value=self.repository):
            with self.assertRaises(FaceNotRecognizedError):
                face_service._match_employee(embedding(1))

    def test_delete_is_delegated_and_cache_is_refreshed_on_next_match(self) -> None:
        self.repository.delete_face_profiles.return_value = {
            "employee_id": 12,
            "deleted_profiles": 3,
        }
        self.repository.list_active_face_profiles.return_value = {
            "items": [active_profile(12, embedding(0))],
            "total": 1,
        }
        with patch("backend.face_service._repository", return_value=self.repository):
            face_service._match_employee(embedding(0))
            result = delete_face_profiles(12)
            face_service._match_employee(embedding(0))
        self.assertEqual(3, result["deleted_profiles"])
        self.assertEqual(2, self.repository.list_active_face_profiles.call_count)

    def test_recognition_creates_attendance_and_replay_skips_ai(self) -> None:
        event_id = uuid4()
        metadata = self.metadata(event_id=event_id)
        attendance = {
            "event_id": str(event_id),
            "employee": {"id": 12, "employee_code": "NV012", "full_name": "Demo"},
            "device_id": metadata.device_id,
            "source": "face",
            "attendance_action": "CHECK_IN",
            "confidence": 1.0,
            "event_time": "2026-11-13T08:00:00+07:00",
            "late_minutes": 0,
            "early_leave_minutes": 0,
            "working_minutes": None,
        }
        with (
            patch("backend.face_service._repository", return_value=self.repository),
            patch("backend.face_service.extract_face_embedding", return_value=embedding(0)),
            patch("backend.face_service._match_employee", return_value=(12, 1.0)),
            patch("backend.face_service.process_attendance", return_value=attendance) as process,
        ):
            result = recognize_face(metadata, b"recognized")
        self.assertEqual("CHECK_IN", result["attendance_action"])
        process.assert_called_once()

        with patch(
            "backend.face_service.extract_face_embedding",
            side_effect=AssertionError("AI must not run for process-local replay"),
        ):
            self.assertEqual(attendance, recognize_face(metadata, b"not-a-jpeg"))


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


if __name__ == "__main__":
    unittest.main()
