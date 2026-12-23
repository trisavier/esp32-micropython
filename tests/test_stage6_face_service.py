"""Stage 6 Face AI contract and Apps Script-backed service tests."""

import base64
import asyncio
import json
import os
import unittest
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import cv2
import numpy as np
from pydantic import ValidationError

from backend import face_service
from backend.attendance_service import AttendanceAlreadyCompletedError, DuplicateAttendanceError
from backend.config import get_settings
from backend.employee_service import EmployeeStorageUnavailableError
from backend.face_service import (
    FaceAttendanceConflictError,
    FaceEmployeeInactiveError,
    FaceModelDataError,
    FaceNotRecognizedError,
    FaceStorageUnavailableError,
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
from backend.main import (
    FACE_TEST_PAGE,
    app,
    attendance_error_handler,
    employees_update,
    face_error_handler,
    face_test_page,
    faces_recognize,
)
from backend.schemas import EmployeeUpdate, FaceRecognitionMetadata
from backend.sheets_repository import SheetsRepositoryConnectionError


MODEL_TESTS_ENABLED = os.getenv("RUN_FACE_MODEL_TESTS") == "1"


def embedding(index: int) -> np.ndarray:
    dimension = 512 if get_settings().face_recognizer_kind == "arcface" else 128
    result = np.zeros(dimension, dtype=np.float32)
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

    def test_arcface_embedding_round_trip_has_512_values(self) -> None:
        source = np.arange(1, 513, dtype=np.float32)
        source /= np.linalg.norm(source)
        encoded = serialize_embedding_base64(source)
        self.assertEqual(2048, len(base64.b64decode(encoded)))
        np.testing.assert_array_equal(source, deserialize_embedding_base64(encoded))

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

    def test_rotate_image_supports_quarter_turns_and_rejects_invalid_angles(self) -> None:
        source = np.array(
            [
                [[1, 0, 0], [2, 0, 0], [3, 0, 0]],
                [[4, 0, 0], [5, 0, 0], [6, 0, 0]],
            ],
            dtype=np.uint8,
        )
        np.testing.assert_array_equal(source, face_service.rotate_image(source, 0))

        cw90 = face_service.rotate_image(source, 90)
        self.assertEqual((3, 2, 3), cw90.shape)
        self.assertEqual(4, int(cw90[0, 0, 0]))
        self.assertEqual(1, int(cw90[0, 1, 0]))

        rot180 = face_service.rotate_image(source, 180)
        self.assertEqual((2, 3, 3), rot180.shape)
        self.assertEqual(6, int(rot180[0, 0, 0]))

        ccw90 = face_service.rotate_image(source, 270)
        self.assertEqual((3, 2, 3), ccw90.shape)
        self.assertEqual(3, int(ccw90[0, 0, 0]))
        self.assertEqual(6, int(ccw90[0, 1, 0]))

        with self.assertRaisesRegex(FaceValidationError, "rotation_deg"):
            face_service.rotate_image(source, 45)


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
            self.assertEqual(embedding(0).size * 4, len(base64.b64decode(item["embedding_base64"])))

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

    def test_lost_write_response_does_not_keep_old_face_active(self) -> None:
        cases = (
            ("replace_face_profiles", lambda: enroll_face(12, [b"a", b"b", b"c"]), FaceStorageUnavailableError),
            ("delete_face_profiles", lambda: delete_face_profiles(12), FaceStorageUnavailableError),
            ("update_employee", lambda: employees_update(EmployeeUpdate(active=False), 12), EmployeeStorageUnavailableError),
        )
        for method, write, expected_error in cases:
            with (
                self.subTest(method=method),
                patch("backend.face_service._repository", return_value=self.repository),
                patch("backend.employee_service._repository", return_value=self.repository),
                patch("backend.face_service.extract_face_embedding", return_value=embedding(1)),
            ):
                clear_face_profile_cache()
                self.repository.list_active_face_profiles.return_value = {
                    "items": [active_profile(12, embedding(0))]
                }
                self.assertEqual(12, face_service._match_employee(embedding(0))[0])
                replacement = [active_profile(12, embedding(1))] if method == "replace_face_profiles" else []
                self.repository.list_active_face_profiles.return_value = {"items": replacement}
                getattr(self.repository, method).side_effect = SheetsRepositoryConnectionError("timeout")
                with self.assertRaises(expected_error):
                    write()
                with self.assertRaises(FaceNotRecognizedError):
                    face_service._match_employee(embedding(0))
                if replacement:
                    self.assertEqual(12, face_service._match_employee(embedding(1))[0])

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

    def test_slow_refresh_does_not_block_match_or_resurrect_deleted_profiles(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        waiting = Event()
        resume = Event()
        old = {"items": [active_profile(12, embedding(0))]}
        replies = iter([old, old, {"items": []}])

        def load(**kwargs):
            reply = next(replies)
            if self.repository.list_active_face_profiles.call_count == 2:
                waiting.set()
                self.assertTrue(resume.wait(3))
            return reply

        self.repository.list_active_face_profiles.side_effect = load
        with (
            patch("backend.face_service._repository", return_value=self.repository),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            self.assertEqual(12, face_service._match_employee(embedding(0))[0])
            refresh = pool.submit(face_service._active_profiles, force_refresh=True)
            try:
                self.assertTrue(waiting.wait(1))
                match = pool.submit(face_service._match_employee, embedding(0))
                self.assertEqual(12, match.result(timeout=1)[0])
                clear_face_profile_cache()
            finally:
                resume.set()
            self.assertEqual((), refresh.result(timeout=1))
            with self.assertRaises(FaceNotRecognizedError):
                face_service._match_employee(embedding(0))

    def test_cached_display_name_never_skips_authoritative_attendance_check(self):
        employee = {"id": 12, "employee_code": "NV12", "full_name": "Demo"}
        with (
            patch("backend.face_service.extract_face_embedding", return_value=embedding(0)),
            patch("backend.face_service._match_employee", return_value=(12, 0.9)),
            patch("backend.face_service.process_attendance",
                  side_effect=AttendanceAlreadyCompletedError("Check-out done")) as process,
            patch("backend.face_service.get_employee", return_value=employee) as lookup,
            patch("backend.face_service.monotonic", return_value=0.0) as now,
        ):
            for seconds in (0.0, 5.0, 121.0):
                now.return_value = seconds
                with self.assertRaises(FaceAttendanceConflictError) as conflict:
                    recognize_face(self.metadata(), b"recognized")
                self.assertEqual(employee, conflict.exception.employee)
            self.assertEqual(3, process.call_count)
            self.assertEqual(2, lookup.call_count)

    def test_periodic_warmup_refreshes_profiles_before_cache_expiry(self) -> None:
        self.repository.list_active_face_profiles.return_value = {
            "items": [active_profile(12, embedding(0))],
            "total": 1,
        }
        with (
            patch("backend.face_service._repository", return_value=self.repository),
            patch("backend.face_service.get_face_engine"),
        ):
            warm_face_runtime(refresh_profiles=True)
            warm_face_runtime(refresh_profiles=True)
            self.assertEqual(12, face_service._match_employee(embedding(0))[0])
        self.assertEqual(2, self.repository.list_active_face_profiles.call_count)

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

    def test_completed_attendance_returns_matched_identity_without_new_event(self) -> None:
        employee = {"id": 12, "employee_code": "NV012", "full_name": "Sample"}
        with (
            patch("backend.face_service.extract_face_embedding", return_value=embedding(0)),
            patch("backend.face_service._match_employee", return_value=(12, 0.72)),
            patch(
                "backend.face_service.process_attendance",
                side_effect=AttendanceAlreadyCompletedError("Already checked out"),
            ) as process,
            patch("backend.face_service.get_employee", return_value=employee),
        ):
            with self.assertRaises(FaceAttendanceConflictError) as context:
                recognize_face(self.metadata(), b"recognized")
        process.assert_called_once()
        response = asyncio.run(face_error_handler(None, context.exception))
        payload = json.loads(response.body)
        self.assertEqual(409, response.status_code)
        self.assertEqual("ATTENDANCE_ALREADY_COMPLETED", payload["error"]["code"])
        self.assertEqual("Sample", payload["error"]["employee"]["full_name"])
        self.assertIsNone(payload["data"])

    def test_name_lookup_timeout_preserves_confirmed_attendance_conflict(self) -> None:
        for error_type in (AttendanceAlreadyCompletedError, DuplicateAttendanceError):
            with (
                self.subTest(error=error_type.code),
                patch("backend.face_service.extract_face_embedding", return_value=embedding(0)),
                patch("backend.face_service._match_employee", return_value=(12, 0.9)),
                patch("backend.face_service.process_attendance", side_effect=error_type("Recorded")) as process,
                patch("backend.face_service.get_employee", side_effect=EmployeeStorageUnavailableError("timeout")),
            ):
                with self.assertRaises(error_type) as context:
                    recognize_face(self.metadata(), b"recognized")
                response = asyncio.run(attendance_error_handler(None, context.exception))
                self.assertEqual(409, response.status_code)
                self.assertEqual(error_type.code, json.loads(response.body)["error"]["code"])
                process.assert_called_once()

    def test_device_rotation_applies_only_to_device_center_region_recognition(self) -> None:
        settings_90 = Mock(camera_device_rotation_deg=90)
        attendance = {
            "event_id": str(uuid4()),
            "employee": {"id": 12, "employee_code": "NV012", "full_name": "Demo"},
            "device_id": "esp32-s3-cam-01",
            "source": "face",
            "attendance_action": "CHECK_IN",
            "confidence": 0.9,
            "event_time": "2026-11-13T08:00:00+07:00",
            "late_minutes": 0,
            "early_leave_minutes": 0,
            "working_minutes": None,
        }
        with (
            patch("backend.face_service.get_settings", return_value=settings_90),
            patch("backend.face_service.extract_face_embedding", return_value=embedding(0)) as extract,
            patch("backend.face_service._match_employee", return_value=(12, 0.9)),
            patch("backend.face_service.process_attendance", return_value=attendance),
        ):
            recognize_face(self.metadata(), b"pc-upload", center_region=False)
            self.assertNotIn("rotation_deg", extract.call_args.kwargs)

            recognize_face(self.metadata(), b"device-jpeg", center_region=True)
            self.assertTrue(extract.call_args.kwargs["center_region"])
            self.assertEqual(90, extract.call_args.kwargs["rotation_deg"])

    def test_device_extract_embedding_falls_back_across_quarter_turns_on_no_face(self) -> None:
        image = np.zeros((48, 64, 3), dtype=np.uint8)
        ok, encoded = cv2.imencode(".jpg", image)
        self.assertTrue(ok)
        raw_jpeg = encoded.tobytes()

        engine = object.__new__(face_service.OpenCVFaceEngine)
        seen_shapes = []

        def fake_detect(candidate: np.ndarray):
            seen_shapes.append(candidate.shape[:2])
            # Only succeed on the 0-deg landscape fallback (center 70% of 48x64 -> 33x44).
            if candidate.shape[:2] == (33, 44):
                return embedding(0)
            return None

        with patch.object(engine, "_detect_and_extract", side_effect=fake_detect):
            result = engine.extract_embedding(
                raw_jpeg,
                center_region=True,
                rotation_deg=90,
            )

        np.testing.assert_array_equal(embedding(0), result)
        # First tries 90 deg -> portrait (44, 33), then falls back to 0 deg -> (33, 44).
        self.assertEqual([(44, 33), (33, 44)], seen_shapes)

    def test_detect_and_extract_downscales_oversized_images_and_rescales_landmarks(self) -> None:
        from threading import Lock

        large_image = np.zeros((1280, 960, 3), dtype=np.uint8)
        engine = object.__new__(face_service.OpenCVFaceEngine)
        engine._lock = Lock()
        engine._detector = Mock()
        engine._recognizer = Mock()
        # At max_side=640, 960x1280 downscales by 0.5 to 480x640.
        detected = np.array(
            [[100.0, 120.0, 200.0, 240.0] + [50.0] * 10 + [0.95]],
            dtype=np.float32,
        )
        engine._detector.detect.return_value = (1, detected)
        engine._recognizer.alignCrop.return_value = np.zeros((112, 112, 3), dtype=np.uint8)
        sface_vector = np.zeros(128, dtype=np.float32)
        sface_vector[0] = 1.0
        engine._recognizer.feature.return_value = sface_vector

        result = engine._detect_and_extract(large_image)

        engine._detector.setInputSize.assert_called_once_with((480, 640))
        self.assertEqual((640, 480), engine._detector.detect.call_args.args[0].shape[:2])
        aligned_img, aligned_face = engine._recognizer.alignCrop.call_args.args
        self.assertIs(large_image, aligned_img)
        np.testing.assert_allclose([200.0, 240.0, 400.0, 480.0], aligned_face[:4])
        self.assertAlmostEqual(0.95, float(aligned_face[14]), places=5)
        np.testing.assert_array_equal(sface_vector, result)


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
