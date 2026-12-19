"""Host-side contract tests for the Stage 7 MicroPython HTTP client."""

import asyncio
import importlib.util
from pathlib import Path
import sys
from threading import Lock
import unittest
from unittest.mock import patch
from uuid import UUID

from backend.camera_preview_service import (
    CameraDeviceError,
    CameraDeviceProtocolError,
    CameraDeviceValidationError,
    normalize_device_host,
    request_camera_device,
)
from backend.main import CAMERA_PREVIEW_PAGE, app


PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIRMWARE_DIR = PROJECT_ROOT / "firmware"


def load_firmware_module(module_name: str, filename: str):
    sys.path.insert(0, str(FIRMWARE_DIR))
    try:
        spec = importlib.util.spec_from_file_location(module_name, FIRMWARE_DIR / filename)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.pop(0)


camera_handler = load_firmware_module("stage7_camera_handler", "camera_handler.py")
wifi_manager = load_firmware_module("stage7_wifi_manager", "wifi_manager.py")
stage7_main = load_firmware_module("stage7_firmware_main", "main.py")


class FakeResponseSocket:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def recv(self, _size):
        if not self.chunks:
            return b""
        return self.chunks.pop(0)


class FakeNativeCamera:
    def __init__(self):
        self.free_count = 0

    def capture(self):
        return b"\xff\xd8jpeg-data\xff\xd9"

    def free_buffer(self):
        self.free_count += 1


class FakeFrameSize:
    QVGA = 6
    VGA = 10


class FakeConfigurableCamera(FakeNativeCamera):
    def __init__(self):
        super().__init__()
        self.frame_sizes = []
        self.current_frame_size = FakeFrameSize.VGA
        self.reconfigure_count = 0
        self.deinit_count = 0
        self.settings = {}

    def set_frame_size(self, frame_size):
        self.current_frame_size = frame_size
        self.frame_sizes.append(frame_size)

    def reconfigure(self):
        self.reconfigure_count += 1

    def set_vflip(self, _value):
        pass

    def set_hmirror(self, _value):
        pass

    def set_quality(self, value):
        self.settings["quality"] = value

    def set_sharpness(self, value):
        self.settings["sharpness"] = value

    def set_contrast(self, value):
        self.settings["contrast"] = value

    def set_whitebal(self, value):
        self.settings["whitebal"] = value

    def set_awb_gain(self, value):
        self.settings["awb_gain"] = value

    def get_pixel_width(self):
        return 320 if self.current_frame_size == FakeFrameSize.QVGA else 640

    def get_pixel_height(self):
        return 240 if self.current_frame_size == FakeFrameSize.QVGA else 480

    def deinit(self):
        self.deinit_count += 1


class FakeWlan:
    PM_NONE = 0
    PM_PERFORMANCE = 1

    def __init__(self):
        self.power_modes = []

    def active(self, _enabled):
        pass

    def isconnected(self):
        return True

    def ifconfig(self):
        return ("192.168.1.231", "255.255.255.0", "192.168.1.1", "192.168.1.1")

    def config(self, *, pm):
        self.power_modes.append(pm)


class SlowWriter:
    async def drain(self):
        await asyncio.sleep(1)


class FakeHeaders:
    def __init__(self, content_type):
        self.content_type = content_type

    def get_content_type(self):
        return self.content_type


class FakeUrlResponse:
    def __init__(self, body, content_type, status=200):
        self.body = body
        self.headers = FakeHeaders(content_type)
        self.status = status
        self.closed = False

    def read(self, _size):
        return self.body

    def close(self):
        self.closed = True


class FakeTimeoutResponse(FakeUrlResponse):
    def read(self, _size):
        raise TimeoutError("simulated slow frame")


class FakeHttpConnection:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.timeout = None
        self.sock = None
        self.close_count = 0

    def request(self, method, path, headers=None):
        self.requests.append((method, path, headers))

    def getresponse(self):
        return self.responses.pop(0)

    def close(self):
        self.close_count += 1


class FakePooledConnection:
    def __init__(self, responses):
        self.connection = FakeHttpConnection(responses)
        self.lock = Lock()


class Stage7FirmwareHttpTests(unittest.TestCase):
    def test_uuid_generator_sets_version_4_and_rfc_variant(self) -> None:
        generated = stage7_main.new_uuid4()
        parsed = UUID(generated)
        self.assertEqual(4, parsed.version)
        self.assertEqual("specified in RFC 4122", parsed.variant)

    def test_server_url_must_target_recognition_endpoint(self) -> None:
        self.assertEqual(
            ("192.168.1.20", 8000, "/api/v1/faces/recognize"),
            stage7_main.parse_http_url(
                "http://192.168.1.20:8000/api/v1/faces/recognize"
            ),
        )
        with self.assertRaisesRegex(ValueError, "faces/recognize"):
            stage7_main.parse_http_url("http://192.168.1.20:8000/upload-test")

    def test_multipart_contains_all_contract_fields_and_exact_length(self) -> None:
        frame = b"\xff\xd8payload\xff\xd9"
        event_id = "11111111-1111-4111-8111-111111111111"
        correlation_id = "22222222-2222-4222-8222-222222222222"
        boundary, head, tail, content_length = stage7_main.build_multipart(
            frame,
            "esp32-s3-cam-01",
            event_id,
            correlation_id,
        )
        body = head + frame + tail
        self.assertEqual(len(body), content_length)
        self.assertIn(boundary.encode(), body)
        self.assertIn(b'name="device_id"', body)
        self.assertIn(b'name="event_id"', body)
        self.assertIn(b'name="correlation_id"', body)
        self.assertIn(b'name="file"; filename="capture.jpg"', body)
        self.assertTrue(body.endswith(("--{}--\r\n".format(boundary)).encode()))

    def test_device_recognition_requests_center_scan_region(self) -> None:
        from inspect import getsource

        request_source = getsource(stage7_main.post_recognition)
        self.assertIn("X-Face-Scan-Region: center", request_source)

    def test_http_json_response_can_arrive_in_multiple_chunks(self) -> None:
        body = b'{"success":true,"data":{"attendance_action":"CHECK_IN"},"error":null}'
        response = (
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            + ("Content-Length: {}\r\n\r\n".format(len(body))).encode()
        )
        status, payload = stage7_main._read_http_response(
            FakeResponseSocket([response + body[:9], body[9:]])
        )
        self.assertEqual(200, status)
        self.assertTrue(payload["success"])
        self.assertEqual("CHECK_IN", payload["data"]["attendance_action"])

    def test_frame_is_released_when_http_processor_fails(self) -> None:
        handler = camera_handler.CameraHandler()
        native_camera = FakeNativeCamera()
        handler._camera = native_camera

        async def fail_processor(_frame, _size):
            raise OSError("simulated network failure")

        with self.assertRaisesRegex(OSError, "simulated"):
            asyncio.run(handler.process_frame(fail_processor))

        self.assertEqual(1, native_camera.free_count)
        self.assertFalse(handler._lock.locked())

    def test_device_writer_drain_has_a_bounded_timeout(self) -> None:
        with self.assertRaises(TimeoutError):
            asyncio.run(stage7_main._wait_for_ms(SlowWriter().drain(), 5))

    def test_finger_release_timeout_recovers_without_stopping_services(self) -> None:
        class FailingSensor:
            def get_image(self):
                raise stage7_main.AS608Error("simulated UART timeout")

        recovered = []

        async def recover(_sensor, error):
            recovered.append(str(error))

        with patch.object(stage7_main, "_recover_fingerprint_sensor", recover):
            result = asyncio.run(
                stage7_main._wait_for_finger_release_async(FailingSensor())
            )
            asyncio.run(
                stage7_main._block_next_scan_until_finger_removed(FailingSensor())
            )
        self.assertFalse(result)
        self.assertEqual(2, len(recovered))

    def test_preview_uses_qvga_and_recognition_restores_vga(self) -> None:
        handler = camera_handler.CameraHandler()
        native_camera = FakeConfigurableCamera()
        handler._camera = native_camera
        handler._capture_mode = camera_handler.CAPTURE_MODE_RECOGNITION

        async def consume(_frame, size):
            return size

        with patch.object(camera_handler, "FrameSize", FakeFrameSize):
            asyncio.run(
                handler.process_frame(
                    consume,
                    capture_mode=camera_handler.CAPTURE_MODE_PREVIEW,
                )
            )
            asyncio.run(
                handler.process_frame(
                    consume,
                    capture_mode=camera_handler.CAPTURE_MODE_RECOGNITION,
                )
            )

        self.assertEqual([FakeFrameSize.QVGA, FakeFrameSize.VGA], native_camera.frame_sizes)
        self.assertEqual(2, native_camera.reconfigure_count)
        self.assertEqual(2, native_camera.free_count)
        self.assertEqual(84, native_camera.settings["quality"])
        self.assertEqual(1, native_camera.settings["sharpness"])
        self.assertEqual(1, native_camera.settings["contrast"])
        self.assertTrue(native_camera.settings["whitebal"])
        self.assertTrue(native_camera.settings["awb_gain"])

        asyncio.run(handler.shutdown())
        self.assertFalse(handler.is_active())
        self.assertEqual(1, native_camera.deinit_count)

    def test_tft_preview_to_recognition_skips_redundant_vga_reconfigure_and_per_frame_gc(self) -> None:
        handler = camera_handler.CameraHandler()
        native_camera = FakeConfigurableCamera()
        handler._camera = native_camera
        handler._capture_mode = camera_handler.CAPTURE_MODE_TFT_PREVIEW
        handler._frame_size = FakeFrameSize.VGA

        async def consume(_frame, size):
            return size

        with (
            patch.object(camera_handler, "FrameSize", FakeFrameSize),
            patch.object(camera_handler.gc, "collect") as mock_gc,
        ):
            asyncio.run(
                handler.process_frame(
                    consume,
                    capture_mode=camera_handler.CAPTURE_MODE_TFT_PREVIEW,
                )
            )
            self.assertEqual(0, mock_gc.call_count)
            asyncio.run(
                handler.process_frame(
                    consume,
                    capture_mode=camera_handler.CAPTURE_MODE_RECOGNITION,
                )
            )
            self.assertEqual(1, mock_gc.call_count)

        self.assertEqual([], native_camera.frame_sizes)
        self.assertEqual(0, native_camera.reconfigure_count)
        self.assertEqual(2, native_camera.free_count)

    def test_camera_initialize_retries_transient_esp_fail(self) -> None:
        attempts = []

        class FlakyCamera(FakeConfigurableCamera):
            def __init__(self, **_kwargs):
                super().__init__()
                attempts.append(len(attempts) + 1)
                if len(attempts) == 1:
                    raise OSError(1, "EPERM: ESP_FAIL")

            def get_sensor_name(self):
                return "OV5640"

            def get_quality(self):
                return self.settings["quality"]

            def get_sharpness(self):
                return self.settings["sharpness"]

            def get_contrast(self):
                return self.settings["contrast"]

            def get_vflip(self):
                return True

            def get_hmirror(self):
                return True

        class FakePixelFormat:
            JPEG = 4

        class FakeGrabMode:
            WHEN_EMPTY = 0

        handler = camera_handler.CameraHandler()
        with (
            patch.object(camera_handler, "Camera", FlakyCamera),
            patch.object(camera_handler, "FrameSize", FakeFrameSize),
            patch.object(camera_handler, "PixelFormat", FakePixelFormat),
            patch.object(camera_handler, "GrabMode", FakeGrabMode),
            patch.object(camera_handler, "_sleep_ms", lambda _ms: None),
        ):
            handler.initialize(camera_handler.CAPTURE_MODE_TFT_PREVIEW)

        self.assertEqual([1, 2], attempts)
        self.assertTrue(handler.is_active())

    def test_camera_capture_retries_transient_bad_frame(self) -> None:
        class FlakyCaptureCamera(FakeNativeCamera):
            def __init__(self):
                super().__init__()
                self.calls = 0

            def capture(self):
                self.calls += 1
                if self.calls == 1:
                    return None
                if self.calls == 2:
                    return b"\xff\xd8truncated"
                return b"\xff\xd8valid-jpeg\xff\xd9"

        handler = camera_handler.CameraHandler()
        native = FlakyCaptureCamera()
        handler._camera = native

        async def consume(_frame, size):
            return size

        with patch.object(camera_handler, "_sleep_ms", lambda _ms: None):
            size = asyncio.run(handler.process_frame(consume))

        self.assertEqual(len(b"\xff\xd8valid-jpeg\xff\xd9"), size)
        self.assertEqual(3, native.calls)
        self.assertEqual(2, native.free_count)  # truncated frame + valid frame

    def test_camera_shutdown_explicitly_forces_xclk_gpio_low(self) -> None:
        class FakePin:
            OUT = 1
            values = {}

            def __init__(self, number, _mode, value=None):
                self.number = number
                if value is not None:
                    self.values[number] = value

            def value(self, new_value=None):
                if new_value is not None:
                    self.values[self.number] = new_value
                return self.values.get(self.number, 1)

        native_camera = FakeConfigurableCamera()
        with patch.object(camera_handler, "Pin", FakePin):
            handler = camera_handler.CameraHandler()
            self.assertTrue(handler.is_clock_stopped())
            self.assertEqual(0, FakePin.values[camera_handler.CAMERA_XCLK_PIN])

            handler._camera = native_camera
            handler._xclk_forced_low = False
            asyncio.run(handler.shutdown())

        self.assertFalse(handler.is_active())
        self.assertTrue(handler.is_clock_stopped())
        self.assertEqual(0, FakePin.values[camera_handler.CAMERA_XCLK_PIN])
        self.assertEqual(1, native_camera.deinit_count)

    def test_face_scan_renders_multiple_vga_frames_scaled_on_tft(self) -> None:
        class FakePreviewCamera:
            def __init__(self):
                self.prepared_modes = []
                self.capture_modes = []

            async def prepare(self, capture_mode):
                self.prepared_modes.append(capture_mode)

            async def process_frame(self, processor, capture_mode=None):
                self.capture_modes.append(capture_mode)
                frame = b"\xff\xd8preview\xff\xd9"
                return await processor(frame, len(frame))

        calls = []

        def fake_tft_call(method_name, *args):
            calls.append((method_name, args))
            return True

        camera = FakePreviewCamera()
        session_state = {"ui_generation": 4}
        with (
            patch.object(stage7_main, "TFT_ENABLED", True),
            patch.object(stage7_main, "TFT_SHOW_CAMERA_FRAME", True),
            patch.object(stage7_main, "FACE_TFT_PREVIEW_FRAMES", 3),
            patch.object(stage7_main, "FACE_TFT_PREVIEW_INTERVAL_MS", 0),
            patch.object(stage7_main, "_tft_call", fake_tft_call),
        ):
            displayed = asyncio.run(
                stage7_main._show_face_preview(camera, session_state, 4)
            )

        self.assertTrue(displayed)
        self.assertEqual(
            [camera_handler.CAPTURE_MODE_TFT_PREVIEW], camera.prepared_modes
        )
        self.assertEqual(
            [camera_handler.CAPTURE_MODE_TFT_PREVIEW] * 3,
            camera.capture_modes,
        )
        self.assertEqual(3, sum(name == "show_jpeg" for name, _args in calls))
        jpeg_probe_flags = [args[1] for name, args in calls if name == "show_jpeg"]
        self.assertEqual([True, False, False], jpeg_probe_flags)
        self.assertEqual(
            1,
            sum(name == "show_camera_overlay" for name, _args in calls),
        )
        self.assertEqual(2, sum(name == "draw_scan_region" for name, _args in calls))

    def test_example_config_contains_no_real_wifi_credentials(self) -> None:
        example = (FIRMWARE_DIR / "config.example.py").read_text(encoding="utf-8")
        self.assertIn('WIFI_SSID = "YOUR_WIFI_SSID"', example)
        self.assertIn('WIFI_PASSWORD = "YOUR_WIFI_PASSWORD"', example)
        self.assertIn("/api/v1/faces/recognize", example)

    def test_camera_applies_orientation_required_by_real_board(self) -> None:
        source = (FIRMWARE_DIR / "camera_handler.py").read_text(encoding="utf-8")
        self.assertIn("CAMERA_VFLIP = True", source)
        self.assertIn("CAMERA_HMIRROR = True", source)
        self.assertIn("camera_instance.set_vflip(CAMERA_VFLIP)", source)
        self.assertIn("camera_instance.set_hmirror(CAMERA_HMIRROR)", source)
        self.assertIn("CAMERA_JPEG_QUALITY = 84", source)
        self.assertIn("CAMERA_SHARPNESS = 1", source)
        self.assertIn("CAMERA_CONTRAST = 1", source)
        self.assertIn("camera_instance.set_awb_gain(CAMERA_AWB_GAIN)", source)

    def test_wifi_manager_only_disables_power_saving_during_fast_session(self) -> None:
        wlan = FakeWlan()
        manager = wifi_manager.WiFiManager("test-ssid", "test-password", wlan=wlan)

        asyncio.run(manager.connect())
        manager.set_low_latency(True)
        manager.set_low_latency(False)

        self.assertEqual(
            [FakeWlan.PM_PERFORMANCE, FakeWlan.PM_NONE, FakeWlan.PM_PERFORMANCE],
            wlan.power_modes,
        )

    def test_device_http_response_disables_cache_and_allows_preview_page(self) -> None:
        headers = stage7_main.build_device_http_head(200, "image/jpeg", 1234)
        self.assertIn(b"HTTP/1.1 200 OK", headers)
        self.assertIn(b"Content-Length: 1234", headers)
        self.assertIn(b"Access-Control-Allow-Origin: *", headers)
        self.assertIn(b"Cache-Control: no-store", headers)
        self.assertIn(b"Connection: keep-alive", headers)

    def test_example_config_starts_control_server_without_auto_attendance(self) -> None:
        example = (FIRMWARE_DIR / "config.example.py").read_text(encoding="utf-8")
        self.assertIn("AUTO_RECOGNIZE_ON_BOOT = False", example)
        self.assertIn("AUTO_START_DEVICE_SERVER = True", example)
        self.assertIn("DEVICE_HTTP_PORT = 8080", example)
        self.assertIn("DEVICE_WRITE_TIMEOUT_MS = 5000", example)
        self.assertIn("PREVIEW_IDLE_TIMEOUT_MS = 35000", example)
        self.assertIn("DEVICE_KEEPALIVE_IDLE_MS = 10000", example)

    def test_camera_preview_page_uses_snapshot_requests_not_video_streaming(self) -> None:
        routes = {
            (method, route.path)
            for route in app.routes
            for method in getattr(route, "methods", set())
        }
        self.assertIn(("GET", "/camera-preview"), routes)
        self.assertIn(("GET", "/api/v1/camera/device-health"), routes)
        self.assertIn(("GET", "/api/v1/camera/snapshot"), routes)
        self.assertIn(("POST", "/api/v1/camera/preview-start"), routes)
        self.assertIn(("POST", "/api/v1/camera/preview-stop"), routes)
        self.assertIn(("POST", "/api/v1/camera/recognize"), routes)
        page = CAMERA_PREVIEW_PAGE.read_text(encoding="utf-8")
        self.assertIn("/api/v1/camera/snapshot", page)
        self.assertIn("/api/v1/camera/preview-start", page)
        self.assertIn("/api/v1/camera/preview-stop", page)
        self.assertIn("/api/v1/camera/recognize", page)
        self.assertIn("Căn chỉnh trong 30 giây", page)
        self.assertIn("setTimeout(previewTick, 500)", page)
        self.assertIn("state.previewFailures >= 3", page)
        self.assertNotIn("state.baseUrl", page)
        self.assertNotIn("<video", page)
        self.assertNotIn("getUserMedia", page)
        self.assertNotIn("innerHTML", page)

        firmware_source = (FIRMWARE_DIR / "main.py").read_text(encoding="utf-8")
        self.assertIn('path == "/preview/start"', firmware_source)
        self.assertIn('path == "/preview/stop"', firmware_source)
        self.assertIn("_preview_power_guard", firmware_source)
        self.assertIn(
            "await camera.prepare(CAPTURE_MODE_RECOGNITION)",
            firmware_source,
        )
        self.assertGreaterEqual(
            firmware_source.count("await camera.prepare(CAPTURE_MODE_PREVIEW)"),
            1,
        )
        self.assertIn("await camera.prepare(CAPTURE_MODE_TFT_PREVIEW)", firmware_source)

    def test_camera_proxy_only_accepts_private_ipv4_hosts(self) -> None:
        self.assertEqual("192.168.1.231", normalize_device_host("192.168.1.231"))
        with self.assertRaises(CameraDeviceValidationError):
            normalize_device_host("example.com")
        with self.assertRaises(CameraDeviceValidationError):
            normalize_device_host("8.8.8.8")

    @patch("backend.camera_preview_service._connection_for")
    def test_camera_proxy_reuses_connection_for_complete_jpegs(
        self, mock_connection_for
    ) -> None:
        pooled = FakePooledConnection(
            [
                FakeUrlResponse(b"\xff\xd8camera-one\xff\xd9", "image/jpeg"),
                FakeUrlResponse(b"\xff\xd8camera-two\xff\xd9", "image/jpeg"),
            ]
        )
        mock_connection_for.return_value = pooled

        response = request_camera_device("192.168.1.231", "/snapshot")
        second = request_camera_device("192.168.1.231", "/snapshot")

        self.assertEqual(200, response.status_code)
        self.assertEqual("image/jpeg", response.content_type)
        self.assertTrue(response.body.startswith(b"\xff\xd8"))
        self.assertTrue(response.body.endswith(b"\xff\xd9"))
        self.assertTrue(second.body.endswith(b"\xff\xd9"))
        self.assertEqual(2, len(pooled.connection.requests))
        self.assertEqual(("GET", "/snapshot"), pooled.connection.requests[0][:2])

    @patch("backend.camera_preview_service._connection_for")
    def test_camera_proxy_rejects_incomplete_jpeg(self, mock_connection_for) -> None:
        mock_connection_for.return_value = FakePooledConnection(
            [FakeUrlResponse(b"\xff\xd8truncated", "image/jpeg")]
        )
        with self.assertRaisesRegex(CameraDeviceProtocolError, "incomplete JPEG"):
            request_camera_device("192.168.1.231", "/snapshot")

    @patch("backend.camera_preview_service._reset_connection")
    @patch("backend.camera_preview_service._connection_for")
    def test_camera_proxy_maps_timeout_while_reading_frame(
        self, mock_connection_for, _mock_reset
    ) -> None:
        responses = [
            FakeTimeoutResponse(b"", "image/jpeg"),
            FakeTimeoutResponse(b"", "image/jpeg"),
        ]
        mock_connection_for.return_value = FakePooledConnection(responses)
        with self.assertRaisesRegex(CameraDeviceError, "before the timeout"):
            request_camera_device("192.168.1.231", "/snapshot")
        self.assertTrue(all(response.closed for response in responses))

    @patch("backend.camera_preview_service._reset_connection")
    @patch("backend.camera_preview_service._connection_for")
    def test_recognition_uses_a_fresh_connection_and_longer_timeout(
        self, mock_connection_for, mock_reset
    ) -> None:
        pooled = FakePooledConnection(
            [
                FakeUrlResponse(
                    b'{"success":true,"data":{},"error":null}',
                    "application/json",
                )
            ]
        )
        mock_connection_for.return_value = pooled
        request_camera_device("192.168.1.231", "/recognize", method="POST")
        mock_reset.assert_called_once_with(pooled, "192.168.1.231", 8080, 45)
        self.assertEqual(45, pooled.connection.timeout)
        self.assertEqual(("POST", "/recognize"), pooled.connection.requests[0][:2])

    @patch("backend.camera_preview_service._reset_connection")
    @patch("backend.camera_preview_service._connection_for")
    def test_proxy_never_retries_device_recognition_command(
        self, mock_connection_for, _mock_reset
    ) -> None:
        pooled = FakePooledConnection(
            [FakeTimeoutResponse(b"", "application/json")]
        )
        mock_connection_for.return_value = pooled

        with self.assertRaises(CameraDeviceError):
            request_camera_device("192.168.1.231", "/recognize", method="POST")

        self.assertEqual(1, len(pooled.connection.requests))


if __name__ == "__main__":
    unittest.main()
