"""Host-side contract tests for the Stage 7 MicroPython HTTP client."""

import asyncio
import importlib.util
from pathlib import Path
import sys
from threading import Lock
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

from backend.camera_preview_service import (
    CameraDeviceError,
    CameraDeviceProtocolError,
    CameraDeviceResponse,
    CameraDeviceValidationError,
    fetch_camera_snapshot,
    normalize_device_host,
    request_camera_device,
    rotate_jpeg_snapshot,
)
from backend.main import CAMERA_PREVIEW_PAGE, app, camera_snapshot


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

    def set_saturation(self, value):
        self.settings["saturation"] = value

    def set_denoise(self, value):
        self.settings["denoise"] = value

    def set_ae_level(self, value):
        self.settings["ae_level"] = value

    def set_aec2(self, value):
        self.settings["aec2"] = value

    def set_lenc(self, value):
        self.settings["lenc"] = value

    def set_bpc(self, value):
        self.settings["bpc"] = value

    def set_wpc(self, value):
        self.settings["wpc"] = value

    def set_raw_gma(self, value):
        self.settings["raw_gma"] = value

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
        return ("192.168.1.50", "255.255.255.0", "192.168.1.1", "192.168.1.1")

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

    def test_reset_can_acquire_camera_after_driver_fails_releasing_frame(self):
        async def scenario():
            for frame in (b"invalid", b"\xff\xd8face\xff\xd9"):
                handler = camera_handler.CameraHandler()
                native = FakeConfigurableCamera()
                handler._camera = native
                native.capture = lambda: frame

                def broken_release():
                    native.free_count += 1
                    raise OSError("native release")

                native.free_buffer = broken_release
                with self.assertRaisesRegex(OSError, "native release"):
                    await handler.process_frame(lambda *_: asyncio.sleep(0))
                await asyncio.wait_for(handler.shutdown(), 1)
                self.assertEqual(1, native.free_count)
                self.assertEqual(1, native.deinit_count)

        asyncio.run(scenario())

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

    def test_preview_uses_vga_and_skips_redundant_reconfigure(self) -> None:
        handler = camera_handler.CameraHandler()
        native_camera = FakeConfigurableCamera()
        handler._camera = native_camera
        handler._capture_mode = camera_handler.CAPTURE_MODE_RECOGNITION
        handler._frame_size = FakeFrameSize.VGA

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

        self.assertEqual([], native_camera.frame_sizes)
        self.assertEqual(0, native_camera.reconfigure_count)
        self.assertEqual(2, native_camera.free_count)

        # Switching across different hardware resolutions still reconfigures,
        # reapplies sensor tuning, and discards warmup frames.
        with patch.object(
            camera_handler.CameraHandler,
            "_mode_spec",
            staticmethod(
                lambda mode: (
                    (FakeFrameSize.QVGA, "QVGA")
                    if mode == camera_handler.CAPTURE_MODE_PREVIEW
                    else (FakeFrameSize.VGA, "VGA")
                )
            ),
        ):
            asyncio.run(
                handler.process_frame(
                    consume,
                    capture_mode=camera_handler.CAPTURE_MODE_PREVIEW,
                )
            )

        self.assertEqual([FakeFrameSize.QVGA], native_camera.frame_sizes)
        self.assertEqual(1, native_camera.reconfigure_count)
        self.assertEqual(2 + 2 + 1, native_camera.free_count)
        self.assertEqual(92, native_camera.settings["quality"])
        self.assertEqual(2, native_camera.settings["sharpness"])
        self.assertEqual(1, native_camera.settings["contrast"])
        self.assertEqual(1, native_camera.settings["saturation"])
        self.assertEqual(1, native_camera.settings["denoise"])
        self.assertEqual(0, native_camera.settings["ae_level"])
        self.assertTrue(native_camera.settings["aec2"])
        self.assertTrue(native_camera.settings["whitebal"])
        self.assertTrue(native_camera.settings["awb_gain"])
        self.assertTrue(native_camera.settings["lenc"])
        self.assertTrue(native_camera.settings["bpc"])
        self.assertTrue(native_camera.settings["wpc"])
        self.assertTrue(native_camera.settings["raw_gma"])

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
        self.assertEqual(92, native_camera.settings["quality"])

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
        self.assertEqual(camera_handler.CAMERA_LIVE_JPEG_QUALITY, handler._camera.get_quality())
        self.assertLess(handler._camera.get_quality(), camera_handler.CAMERA_JPEG_QUALITY)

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
                frame = bytearray(b"\xff\xd8preview\xff\xd9")
                self.busy = True
                try:
                    return await processor(memoryview(frame), len(frame))
                finally:
                    # The camera can overwrite its only frame while the TFT draws.
                    frame[:] = bytes(len(frame))
                    self.busy = False

        calls = []

        def fake_tft_call(method_name, *args):
            if method_name == "show_jpeg":
                self.assertFalse(camera.busy)
                self.assertEqual(b"\xff\xd8preview\xff\xd9", args[0])
            calls.append((method_name, args))
            return True

        camera = FakePreviewCamera()
        session_state = {"ui_generation": 4}
        frame_sink = {}
        with (
            patch.object(stage7_main, "TFT_ENABLED", True),
            patch.object(stage7_main, "TFT_SHOW_CAMERA_FRAME", True),
            patch.object(stage7_main, "FACE_TFT_PREVIEW_FRAMES", 3),
            patch.object(stage7_main, "FACE_TFT_PREVIEW_INTERVAL_MS", 0),
            patch.object(stage7_main, "_tft_call", fake_tft_call),
        ):
            displayed = asyncio.run(
                stage7_main._show_face_preview(
                    camera, session_state, 4, frame_sink=frame_sink
                )
            )

        self.assertTrue(displayed)
        self.assertEqual(b"\xff\xd8preview\xff\xd9", frame_sink["frame"])
        self.assertEqual(
            [camera_handler.CAPTURE_MODE_TFT_PREVIEW], camera.prepared_modes
        )
        self.assertEqual(
            [camera_handler.CAPTURE_MODE_TFT_PREVIEW] * 3,
            camera.capture_modes,
        )
        self.assertEqual(3, sum(name == "show_jpeg" for name, _args in calls))
        jpeg_probe_flags = [args[1] for name, args in calls if name == "show_jpeg"]
        self.assertEqual([False, False, False], jpeg_probe_flags)
        self.assertEqual(
            1,
            sum(name == "show_camera_overlay" for name, _args in calls),
        )
        self.assertEqual(3, sum(name == "draw_scan_region" for name, _args in calls))

    def test_live_preview_drops_bad_frames_and_preserves_inflight_request(self):
        async def exercise(bad_frames):
            captures, visible, sent = [], [], []
            screen = Mock()
            camera = AsyncMock()
            result = {"employee": {"full_name": "TEST"}, "attendance_action": "CHECK_IN"}

            async def capture(processor, capture_mode=None):
                captures.append(capture_mode)
                data = bytes([len(captures)])
                return await processor(data, len(data))

            def draw(data, probe):
                if data[0] in bad_frames:
                    raise ValueError("bad JPEG")
                visible.append(data[0])

            async def advance(_ms):
                await asyncio.sleep(0)

            async def reply(wifi, frame, *args, **kwargs):
                sent.append(frame[0])
                for _ in range(45):
                    await asyncio.sleep(0)
                return result

            screen.show_jpeg.side_effect = draw
            camera.process_frame.side_effect = capture
            with (
                patch.object(stage7_main, "TFT_ENABLED", True),
                patch.object(stage7_main, "TFT_SHOW_CAMERA_FRAME", True),
                patch.object(stage7_main, "_tft_display", screen),
                patch.object(stage7_main, "_tft_display_failed", False),
                patch.object(stage7_main, "_tft_camera_frame_failed", False),
                patch.object(stage7_main, "_sleep_ms_async", advance),
                patch.object(stage7_main, "_upload_face", reply),
                patch.object(stage7_main, "_led_call"),
            ):
                async def scan():
                    return await stage7_main._run_face_watch_session(
                        camera, Mock(), {"ui_generation": 1, "preview_active": False}
                    )

                self.assertEqual(result, await scan())
                screen.show_attendance_result.assert_called_once_with(result, "FACE")
                if bad_frames == (1, 2, 3):
                    # Nothing was sent yet. Fall back to one fresh capture.
                    self.assertEqual([4], sent)
                    self.assertEqual(stage7_main.CAPTURE_MODE_RECOGNITION, captures[-1])
                elif bad_frames == (2, 3, 4):
                    # A sustained failure must not spin or start another request.
                    self.assertEqual([1], sent)
                    self.assertEqual([1], visible)
                    self.assertEqual(4, len(captures))
                else:
                    self.assertEqual([2 if 1 in bad_frames else 1], sent)
                    self.assertNotIn(stage7_main.CAPTURE_MODE_RECOGNITION, captures)
                    self.assertIn(max(bad_frames) + 1, visible)
                    self.assertFalse(stage7_main._tft_camera_frame_failed)

                # No GPIO2 reset between sessions.
                count = len(visible)
                self.assertEqual(result, await scan())
                self.assertGreater(len(visible), count + 1)
                self.assertFalse(stage7_main._tft_camera_frame_failed)
                self.assertEqual(2, len(sent))
                self.assertEqual(2, camera.shutdown.await_count)

        for faults in ((1,), (2,), (2, 3, 5, 6), (2, 3, 4), (1, 2, 3)):
            with self.subTest(faults=faults):
                asyncio.run(exercise(faults))

    def test_face_button_watch_retries_no_face_then_records_once(self) -> None:
        class FakeCamera:
            def __init__(self):
                self.prepared = []
                self.shutdown_count = 0
                self.capture_count = 0

            async def prepare(self, mode):
                self.prepared.append(mode)

            async def process_frame(self, processor, capture_mode=None):
                self.capture_count += 1
                frame = b"\xff\xd8face\xff\xd9"
                return await processor(frame, len(frame))

            async def shutdown(self):
                self.shutdown_count += 1

        class FakeWifi:
            def __init__(self):
                self.low_latency = []

            def set_low_latency(self, enabled):
                self.low_latency.append(enabled)

            async def ensure_connected(self):
                return None

            async def reconnect(self):
                return None

        preview_start_flags = []
        attempts = []

        async def preview(
            _camera, _state, _generation, start_screen=True, frame_count=None,
            frame_sink=None,
        ):
            preview_start_flags.append(start_screen)
            if frame_sink is not None:
                frame_sink["frame"] = b"\xff\xd8face\xff\xd9"
            await asyncio.sleep(0.001)
            return True

        async def recognize(_frame, _device_id, _event_id, _correlation_id, _url):
            attempts.append(1)
            if len(attempts) == 1:
                self.assertEqual(0, camera.capture_count)
            await asyncio.sleep(0.01)
            if len(attempts) == 1:
                raise stage7_main.RecognitionRejected(422, "NO_FACE", "No face")
            return {"employee": {"full_name": "Sample"}, "attendance_action": "CHECK_IN"}

        camera = FakeCamera()
        wifi = FakeWifi()
        state = {"ui_generation": 1, "tft_preview_active": False, "preview_active": False}
        with (
            patch.object(stage7_main, "TFT_ENABLED", True),
            patch.object(stage7_main, "TFT_SHOW_CAMERA_FRAME", True),
            patch.object(stage7_main, "_show_face_preview", preview),
            patch.object(stage7_main, "post_recognition_async", recognize),
            patch.object(stage7_main, "FACE_AUTO_SCAN_RETRY_DELAY_MS", 0),
            patch.object(stage7_main, "_tft_call") as tft,
            patch.object(stage7_main, "_led_call"),
        ):
            result = asyncio.run(stage7_main._run_face_watch_session(camera, wifi, state))

        self.assertEqual("Sample", result["employee"]["full_name"])
        self.assertTrue(preview_start_flags[0])
        self.assertGreaterEqual(len(preview_start_flags), 2)
        self.assertFalse(preview_start_flags[-1])
        self.assertEqual(2, len(attempts))
        self.assertEqual(0, camera.capture_count)
        tft.assert_any_call("show_face_waiting_overlay", "NO FACE")
        tft.assert_any_call("show_attendance_result", result, "FACE")
        self.assertEqual(1, camera.shutdown_count)
        self.assertEqual([True, False], wifi.low_latency)
        self.assertFalse(state["tft_preview_active"])

    def test_face_button_watch_times_out_without_attendance(self) -> None:
        class FakeCamera:
            async def prepare(self, _mode):
                return None

            async def shutdown(self):
                return None

        class FakeWifi:
            def set_low_latency(self, _enabled):
                return None

        state = {"ui_generation": 1, "tft_preview_active": False, "preview_active": False}
        with (
            patch.object(stage7_main, "TFT_ENABLED", True),
            patch.object(stage7_main, "TFT_SHOW_CAMERA_FRAME", True),
            patch.object(stage7_main, "FACE_AUTO_SCAN_TIMEOUT_SECONDS", 0),
            patch.object(stage7_main, "_tft_call") as tft,
            patch.object(stage7_main, "_led_call"),
        ):
            with self.assertRaises(stage7_main.RecognitionRejected) as context:
                asyncio.run(stage7_main._run_face_watch_session(FakeCamera(), FakeWifi(), state))

        self.assertEqual("SCAN_TIMEOUT", context.exception.code)
        tft.assert_called_with("show_error", "SCAN TIMEOUT", "TRY AGAIN")

    def test_face_watch_shows_name_when_attendance_is_already_complete(self) -> None:
        class FakeCamera:
            async def prepare(self, _mode):
                return None

            async def process_frame(self, processor, capture_mode=None):
                return await processor(b"\xff\xd8face\xff\xd9", 8)

            async def shutdown(self):
                return None

        class FakeWifi:
            def set_low_latency(self, _enabled):
                return None

            async def ensure_connected(self):
                return None

        async def preview(_camera, _state, _generation, **_kwargs):
            if _kwargs["frame_sink"] is not None:
                _kwargs["frame_sink"]["frame"] = b"\xff\xd8face\xff\xd9"
            await asyncio.sleep(0.001)
            return True

        async def completed(_frame, _device_id, _event_id, _correlation_id, _url):
            await asyncio.sleep(0.001)
            raise stage7_main.RecognitionRejected(
                409,
                "ATTENDANCE_ALREADY_COMPLETED",
                "Already checked out",
                employee={"id": 1, "employee_code": "NV01", "full_name": "Sample"},
                confidence=0.72,
            )

        state = {"ui_generation": 1, "tft_preview_active": False, "preview_active": False}
        with (
            patch.object(stage7_main, "TFT_ENABLED", True),
            patch.object(stage7_main, "TFT_SHOW_CAMERA_FRAME", True),
            patch.object(stage7_main, "_show_face_preview", preview),
            patch.object(stage7_main, "post_recognition_async", completed),
            patch.object(stage7_main, "_tft_call") as tft,
            patch.object(stage7_main, "_led_call"),
        ):
            result = asyncio.run(stage7_main._run_face_watch_session(FakeCamera(), FakeWifi(), state))

        self.assertEqual("Sample", result["employee"]["full_name"])
        self.assertEqual("ATTENDANCE_ALREADY_COMPLETED", result["attendance_status"])
        self.assertIsNone(result["attendance_action"])
        tft.assert_called_with("show_message", "Sample", "DONE TODAY")

    def test_async_face_upload_streams_jpeg_and_reads_result(self) -> None:
        seen = []

        async def scenario():
            async def handle(reader, writer):
                head = await reader.readuntil(b"\r\n\r\n")
                length_line = next(
                    line for line in head.split(b"\r\n")
                    if line.lower().startswith(b"content-length:")
                )
                length = int(length_line.split(b":", 1)[1].strip())
                seen.append((head, await reader.readexactly(length)))
                body = b'{"success":true,"data":{"employee":{"full_name":"Sample"}}}'
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                    + b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n"
                    + body
                )
                await writer.drain()
                writer.close()
                await writer.wait_closed()

            server = await asyncio.start_server(handle, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            try:
                return await stage7_main.post_recognition_async(
                    b"\xff\xd8face\xff\xd9",
                    "esp32-s3-cam-01",
                    "11111111-1111-4111-8111-111111111111",
                    "22222222-2222-4222-8222-222222222222",
                    "http://127.0.0.1:{}/api/v1/faces/recognize".format(port),
                )
            finally:
                server.close()
                await server.wait_closed()

        result = asyncio.run(scenario())
        self.assertEqual("Sample", result["employee"]["full_name"])
        self.assertEqual(1, len(seen))
        self.assertIn(b"POST /api/v1/faces/recognize HTTP/1.1", seen[0][0])
        self.assertIn(b"\xff\xd8face\xff\xd9", seen[0][1])

    def test_late_success_is_consumed_before_next_frame_or_timeout(self):
        now = [0]
        camera = AsyncMock()
        wifi = Mock(ensure_connected=AsyncMock())
        state = {"ui_generation": 1}
        expected = {"employee": {"id": 7}, "attendance_action": "CHECK_IN"}

        async def preview(*args, **kwargs):
            kwargs["frame_sink"]["frame"] = b"jpeg"
            return True

        async def reply(*args):
            now[0] = 1001
            return expected

        async def run_io(_duration):
            # Simulate completing the outstanding upload as the timeout expires.
            for _ in range(8):
                await asyncio.sleep(0)

        with (
            patch.object(stage7_main, "TFT_ENABLED", True),
            patch.object(stage7_main, "TFT_SHOW_CAMERA_FRAME", True),
            patch.object(stage7_main, "FACE_AUTO_SCAN_TIMEOUT_SECONDS", 1),
            patch.object(stage7_main, "_ticks_ms", lambda: now[0]),
            patch.object(stage7_main, "_sleep_ms_async", run_io),
            patch.object(stage7_main, "_show_face_preview", AsyncMock(side_effect=preview)) as render,
            patch.object(stage7_main, "post_recognition_async", reply),
            patch.object(stage7_main, "_tft_call") as tft,
            patch.object(stage7_main, "_led_call"),
        ):
            self.assertEqual(expected, asyncio.run(stage7_main._run_face_watch_session(camera, wifi, state)))
        render.assert_awaited_once()
        tft.assert_called_once_with("show_attendance_result", expected, "FACE")

    def test_live_slow_upload_keeps_preview_and_cancels_at_deadline(self):
        camera = AsyncMock()
        wifi = Mock(ensure_connected=AsyncMock())
        now = [0]
        cancelled = []

        async def preview(*args, **kwargs):
            if kwargs["frame_sink"] is not None:
                kwargs["frame_sink"]["frame"] = b"jpeg"
            return True

        async def blocked(*args, **kwargs):
            self.assertEqual(5000, kwargs["timeout_ms"])
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.append(True)

        async def advance(ms):
            now[0] += ms
            await asyncio.sleep(0)

        with (
            patch.object(stage7_main, "TFT_ENABLED", True),
            patch.object(stage7_main, "TFT_SHOW_CAMERA_FRAME", True),
            patch.object(stage7_main, "FACE_AUTO_SCAN_TIMEOUT_SECONDS", 2),
            patch.object(stage7_main, "_ticks_ms", lambda: now[0]),
            patch.object(stage7_main, "_sleep_ms_async", advance),
            patch.object(stage7_main, "_show_face_preview", AsyncMock(side_effect=preview)) as render,
            patch.object(stage7_main, "_upload_face", AsyncMock(side_effect=blocked)) as upload,
            patch.object(stage7_main, "_tft_call") as tft,
            patch.object(stage7_main, "_led_call"),
        ):
            with self.assertRaises(stage7_main.RecognitionRejected) as error:
                asyncio.run(stage7_main._run_face_watch_session(camera, wifi, {"ui_generation": 1}))

        self.assertEqual("SERVER_TIMEOUT", error.exception.code)
        upload.assert_awaited_once()
        self.assertEqual([True], cancelled)
        self.assertGreater(render.await_count, 2)
        tft.assert_any_call("show_face_waiting_overlay", "WAITING SERVER")
        self.assertEqual(2, tft.call_count)
        tft.assert_called_with("show_error", "SERVER TIMEOUT", "CHECK WEB")
        camera.shutdown.assert_awaited_once()
        wifi.set_low_latency.assert_called_with(False)

    def test_upload_retry_preserves_wifi_and_event_id(self):
        wifi = Mock(ensure_connected=AsyncMock(), reconnect=AsyncMock())
        send = AsyncMock(side_effect=[OSError("reset by peer"), {"saved": True}])
        with (
            patch.object(stage7_main, "post_recognition_async", send),
            patch.object(stage7_main, "_wait_for_ms", wraps=stage7_main._wait_for_ms) as wait,
            patch.object(stage7_main, "_sleep_ms_async", AsyncMock()),
            patch.object(stage7_main, "HTTP_RETRY_COUNT", 1),
        ):
            result = asyncio.run(stage7_main._upload_face(
                wifi, b"jpeg", "event", "request", timeout_ms=5000
            ))
        self.assertEqual([5000, 5000], [call.args[1] for call in wait.await_args_list])
        self.assertTrue(result["saved"])
        self.assertEqual(send.await_args_list[0], send.await_args_list[1])
        wifi.reconnect.assert_not_awaited()

    def test_async_http_handles_split_headers_and_bounds_invalid_lengths(self):
        async def read(parts):
            reader = Mock(read=AsyncMock(side_effect=parts))
            return await stage7_main._read_async_http_response(reader)

        head = b"HTTP/1.1 200 OK\r\nContent-Length: "
        parts = [head[:10], head[10:] + b"11\r\n\r", b'\n{"ok":', b'true}']
        self.assertEqual((200, {"ok": True}), asyncio.run(read(parts)))
        for parts in (
            [head + b"9999999\r\n\r\n"],
            [head + b"2\r\n\r\n{", b""],
            [head + b"2\r\nContent-Length: 2\r\n\r\n{}"],
            [b"x" * 512] * 16,
        ):
            with self.assertRaises(OSError):
                asyncio.run(read(parts))

    def test_reset_cancels_inflight_http_and_frees_camera_for_next_scan(self):
        state = {"ui_generation": 1, "operation_busy": False, "reset_requested": False}
        wifi = Mock(ensure_connected=AsyncMock())
        camera = Mock(prepare=AsyncMock(), shutdown=AsyncMock())

        async def frame(processor, capture_mode):
            return await processor(b"jpeg", 4)

        camera.process_frame = frame

        async def exercise():
            sending = asyncio.Event()
            stopped = asyncio.Event()

            async def blocked(*args):
                sending.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()

            with (
                patch.object(stage7_main, "post_recognition_async", side_effect=blocked) as post,
                patch.object(stage7_main, "_send_device_json", new_callable=AsyncMock) as reply,
            ):
                work = asyncio.create_task(stage7_main._handle_device_request(
                    "POST", "/recognize", Mock(), camera, wifi, state
                ))
                await asyncio.wait_for(sending.wait(), 1)
                await stage7_main._reset_camera_and_ui(camera, wifi, state)
                await asyncio.wait_for(work, 1)
                self.assertTrue(stopped.is_set())
                self.assertEqual(1, post.await_count)
                self.assertEqual(409, reply.await_args.args[1])
                self.assertEqual("CAMERA_RESET", reply.await_args.args[2]["error"]["code"])
                self.assertIsNone(state["single_upload"])
                self.assertTrue(stage7_main._claim_camera_operation(state))
                stage7_main._release_camera_operation(state)

        with (
            patch.object(stage7_main, "_active_device_workflow", None),
            patch.object(stage7_main, "_tft_call"),
            patch.object(stage7_main, "_led_call"),
        ):
            asyncio.run(exercise())

    def test_reset_during_wifi_reconnect_prevents_post(self):
        state = {"ui_generation": 1}

        async def reconnect():
            state["ui_generation"] += 1

        def check_reset():
            if state["ui_generation"] != 1:
                raise stage7_main.CameraSessionCancelled()

        with patch.object(stage7_main, "post_recognition_async") as send:
            with self.assertRaises(stage7_main.CameraSessionCancelled):
                asyncio.run(stage7_main._upload_face(
                    Mock(ensure_connected=reconnect), b"jpeg", "event", "request", check_reset
                ))
            send.assert_not_called()

    def test_camera_reset_does_not_interrupt_fingerprint_display(self):
        for workflow in ("fingerprint", "fingerprint-enroll"):
            with (
                patch.object(stage7_main, "_active_device_workflow", workflow),
                patch.object(stage7_main, "_tft_call") as tft,
                patch.object(stage7_main, "_led_call") as led,
            ):
                camera = Mock(shutdown=AsyncMock())
                state = {"ui_generation": 7}
                asyncio.run(stage7_main._reset_camera_and_ui(camera, Mock(), state))
                camera.shutdown.assert_awaited_once()
                tft.assert_not_called()
                led.assert_not_called()
                self.assertFalse(state["reset_requested"])

    def test_single_shot_releases_frame_before_network_and_ignores_reset_reply(self):
        state = {"ui_generation": 3}
        native = FakeConfigurableCamera()
        handler = camera_handler.CameraHandler()
        handler._camera = native
        handler._capture_mode = stage7_main.CAPTURE_MODE_RECOGNITION

        async def upload(*args):
            self.assertEqual(1, native.free_count)
            await asyncio.wait_for(handler.shutdown(), 1)
            state["ui_generation"] += 1
            return {"employee": {"id": 8}, "attendance_action": "CHECK_OUT"}

        with (
            patch.object(stage7_main, "_upload_face", upload),
            patch.object(stage7_main, "_tft_call") as tft,
            patch.object(stage7_main, "_led_call"),
        ):
            with self.assertRaises(stage7_main.CameraSessionCancelled):
                asyncio.run(stage7_main._recognize_with_resources(handler, None, session_state=state))
        self.assertNotIn("show_attendance_result", [call.args[0] for call in tft.call_args_list])

    def test_example_config_contains_no_real_wifi_credentials(self) -> None:
        example = (FIRMWARE_DIR / "config.example.py").read_text(encoding="utf-8")
        self.assertIn('WIFI_SSID = "YOUR_WIFI_SSID"', example)
        self.assertIn('WIFI_PASSWORD = "YOUR_WIFI_PASSWORD"', example)
        self.assertIn("/api/v1/faces/recognize", example)

    def test_camera_applies_orientation_required_by_real_board(self) -> None:
        source = (FIRMWARE_DIR / "camera_handler.py").read_text(encoding="utf-8")
        self.assertIn("CAMERA_VFLIP = False", source)
        self.assertIn("CAMERA_HMIRROR = False", source)
        self.assertIn("camera_instance.set_vflip(CAMERA_VFLIP)", source)
        self.assertIn("camera_instance.set_hmirror(CAMERA_HMIRROR)", source)
        self.assertIn("CAMERA_JPEG_QUALITY = 92", source)
        self.assertIn("CAMERA_SHARPNESS = 2", source)
        self.assertIn("CAMERA_CONTRAST = 1", source)
        self.assertIn("CAMERA_SATURATION = 1", source)
        self.assertIn("CAMERA_DENOISE = 1", source)
        self.assertIn("CAMERA_AEC2 = True", source)
        self.assertIn("CAMERA_WARMUP_FRAMES = 2", source)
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
        self.assertEqual("192.168.1.50", normalize_device_host("192.168.1.50"))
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

        response = request_camera_device("192.168.1.50", "/snapshot")
        second = request_camera_device("192.168.1.50", "/snapshot")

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
            request_camera_device("192.168.1.50", "/snapshot")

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
            request_camera_device("192.168.1.50", "/snapshot")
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
        request_camera_device("192.168.1.50", "/recognize", method="POST")
        mock_reset.assert_called_once_with(pooled, "192.168.1.50", 8080, 45)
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
            request_camera_device("192.168.1.50", "/recognize", method="POST")

        self.assertEqual(1, len(pooled.connection.requests))

    def test_snapshot_rotation_orients_qvga_frames_for_90_and_270(self) -> None:
        import cv2
        import numpy as np

        image = np.zeros((240, 320, 3), dtype=np.uint8)
        image[:120, :160] = (0, 0, 255)    # Top-left red
        image[120:, :160] = (0, 255, 0)   # Bottom-left green
        ok, encoded = cv2.imencode(".jpg", image)
        self.assertTrue(ok)
        raw_jpeg = encoded.tobytes()

        self.assertEqual(raw_jpeg, rotate_jpeg_snapshot(raw_jpeg, 0))

        jpeg_90 = rotate_jpeg_snapshot(raw_jpeg, 90)
        img_90 = cv2.imdecode(np.frombuffer(jpeg_90, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual((320, 240), img_90.shape[:2])
        # Bottom-left green moves to top-left under 90 deg clockwise rotation.
        self.assertGreater(int(img_90[20, 20, 1]), 200)
        self.assertLess(int(img_90[20, 20, 2]), 50)

        jpeg_270 = rotate_jpeg_snapshot(raw_jpeg, 270)
        img_270 = cv2.imdecode(np.frombuffer(jpeg_270, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual((320, 240), img_270.shape[:2])
        # Top-left red moves to bottom-left under 270 deg clockwise (90 CCW).
        self.assertGreater(int(img_270[300, 20, 2]), 200)
        self.assertLess(int(img_270[300, 20, 1]), 50)

    def test_fetch_camera_snapshot_and_route_apply_device_rotation(self) -> None:
        import cv2
        import numpy as np

        image = np.zeros((240, 320, 3), dtype=np.uint8)
        ok, encoded = cv2.imencode(".jpg", image)
        self.assertTrue(ok)
        raw_response = CameraDeviceResponse(200, "image/jpeg", encoded.tobytes())

        with (
            patch("backend.camera_preview_service.request_camera_device", return_value=raw_response),
            patch("backend.camera_preview_service.get_settings") as mock_settings,
        ):
            mock_settings.return_value.camera_device_rotation_deg = 90
            rotated_response = fetch_camera_snapshot("192.168.1.50")

        decoded = cv2.imdecode(
            np.frombuffer(rotated_response.body, dtype=np.uint8),
            cv2.IMREAD_COLOR,
        )
        self.assertEqual((320, 240), decoded.shape[:2])

        with patch("backend.main.fetch_camera_snapshot", return_value=rotated_response) as fetch_mock:
            http_response = camera_snapshot("192.168.1.50")
        fetch_mock.assert_called_once_with("192.168.1.50")
        self.assertEqual(rotated_response.body, http_response.body)


if __name__ == "__main__":
    unittest.main()
