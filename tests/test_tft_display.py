"""Host-side contract tests for the optional ILI9341 attendance display."""

import importlib.util
from pathlib import Path
import sys
import unittest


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


tft = load_firmware_module("attendance_tft", "tft_display.py")
hardware = load_firmware_module("attendance_hardware", "hardware_config.py")


class FakePin:
    OUT = 1

    def __init__(self, number, _mode, *, value=0):
        self.number = number
        self.values = [value]

    def value(self, new_value=None):
        if new_value is None:
            return self.values[-1]
        self.values.append(new_value)


class FakeSPI:
    def __init__(self):
        self.writes = []

    def write(self, data):
        self.writes.append(bytes(data))


class FakeDecoder:
    def __init__(self, kwargs):
        self.kwargs = kwargs
        self.info_calls = []
        self.decode_calls = []

    def get_img_info(self, data):
        self.info_calls.append(data)
        return [640, 480]

    def decode_into(self, data, framebuffer):
        self.decode_calls.append((data, framebuffer))
        framebuffer[0:4] = b"\x12\x34\x56\x78"
        return True


class FakeLegacyDecoder:
    def __init__(self, kwargs):
        self.kwargs = kwargs
        self.decode_calls = []

    def get_img_info(self, _data):
        return [320, 240]

    def decode(self, data):
        self.decode_calls.append(data)
        return memoryview(
            bytearray(self.kwargs["scale_width"] * self.kwargs["scale_height"] * 2)
        )


class RecordingDisplay(tft.ILI9341Display):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.blits = []

    def blit_rgb565(self, data, x, y, width, height):
        self.blits.append((data, x, y, width, height))


class LayoutRecordingDisplay(tft.ILI9341Display):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.rectangles = []
        self.text_lines = []

    def fill_rect(self, x, y, width, height, color):
        self.rectangles.append((x, y, width, height, color))

    def draw_text(self, text, x, y, color=tft.WHITE, background=tft.BLACK, scale=2):
        self.text_lines.append((text, x, y, color, background, scale))


class TFTDisplayTests(unittest.TestCase):
    def make_display(
        self,
        *,
        decoder_factory=None,
        recording=False,
        rotation=1,
        camera_rotation_deg=0,
    ):
        spi = FakeSPI()
        display_type = RecordingDisplay if recording else tft.ILI9341Display
        display = display_type(
            spi=spi,
            pin_factory=FakePin,
            decoder_factory=decoder_factory,
            sleep_ms=lambda _milliseconds: None,
            rotation=rotation,
            camera_rotation_deg=camera_rotation_deg,
        )
        return display, spi

    def test_tft_replaces_lcd_pins_without_touch_or_sd(self) -> None:
        self.assertEqual(21, hardware.TFT_CS_PIN)
        self.assertEqual(1, hardware.TFT_DC_PIN)
        self.assertEqual(42, hardware.TFT_SCK_PIN)
        self.assertEqual(41, hardware.TFT_MOSI_PIN)
        self.assertIsNone(hardware.TFT_MISO_PIN)
        self.assertEqual(40, hardware.TFT_RESET_PIN)
        self.assertFalse(hasattr(hardware, "LCD1602_SDA_PIN"))
        self.assertFalse(hasattr(hardware, "LCD1602_SCL_PIN"))
        self.assertFalse(hasattr(hardware, "RC522_CS_SDA_PIN"))

    def test_initialization_uses_ili9341_rgb565_landscape_rgb_order(self) -> None:
        display, spi = self.make_display()
        display.initialize()
        payload = b"".join(spi.writes)

        self.assertTrue(display._initialized)
        self.assertEqual((320, 240), (display.width, display.height))
        self.assertIn(b"\x01", spi.writes)  # Software reset.
        self.assertIn(b"\x28", spi.writes)  # Display off during setup.
        interface_index = spi.writes.index(b"\xF6")
        self.assertEqual(b"\x01\x01\x00", spi.writes[interface_index + 1])
        self.assertIn(b"\x11", spi.writes)  # Sleep out.
        self.assertIn(b"\x29", spi.writes)  # Display on.
        self.assertIn(b"\x55", spi.writes)  # RGB565 pixel format.
        madctl_index = max(
            index for index, write in enumerate(spi.writes) if write == b"\x36"
        )
        self.assertEqual(b"\x40", spi.writes[madctl_index + 1])
        self.assertNotIn(b"\x48", spi.writes)  # BGR bit must remain clear.
        self.assertGreater(len(payload), 320 * 240 * 2)

    def test_clone_landscape_uses_the_full_320x240_address_window(self) -> None:
        display, spi = self.make_display(rotation=1)
        pixels = bytes.fromhex("0001 0002 0003 0004 0005 0006")

        display.blit_rgb565(pixels, 318, 237, 2, 3)

        self.assertFalse(display._software_landscape)
        self.assertIn(b"\x01\x3E\x01\x3F", spi.writes)  # X=318..319.
        self.assertIn(b"\x00\xED\x00\xEF", spi.writes)  # Y=237..239.
        self.assertEqual(pixels, spi.writes[-1])

    def test_rgb565_blit_rejects_a_truncated_buffer(self) -> None:
        display, _spi = self.make_display()
        with self.assertRaisesRegex(ValueError, "buffer length"):
            display.blit_rgb565(b"\x00\x00", 0, 0, 2, 2)

    def test_camera_jpeg_is_scaled_once_into_reusable_big_endian_framebuffer(self) -> None:
        decoder_instances = []

        def decoder_factory(**kwargs):
            decoder = FakeDecoder(kwargs)
            decoder_instances.append(decoder)
            return decoder

        display, _spi = self.make_display(
            decoder_factory=decoder_factory,
            recording=True,
        )
        first = b"\xff\xd8camera-one\xff\xd9"
        second = b"\xff\xd8camera-two\xff\xd9"
        display.show_jpeg(first)
        framebuffer_id = id(display._framebuffer)
        display.show_jpeg(second)

        self.assertEqual(1, len(decoder_instances))
        decoder = decoder_instances[0]
        self.assertEqual("RGB565_BE", decoder.kwargs["pixel_format"])
        self.assertEqual(224, decoder.kwargs["scale_width"])
        self.assertEqual(168, decoder.kwargs["scale_height"])
        self.assertLess(224 * 168, 320 * 240 // 2)
        self.assertEqual(framebuffer_id, id(display._framebuffer))
        self.assertEqual(2, len(display.blits))
        self.assertEqual((48, 12, 224, 168), display.blits[-1][1:])

    def test_incomplete_jpeg_replaces_decoder_but_preserves_last_frame(self):
        class FailingDecoder(FakeDecoder):
            def decode_into(self, data, framebuffer):
                if data == b"incomplete":
                    self.failed = True
                return not getattr(self, "failed", False)

        display, _ = self.make_display(
            decoder_factory=lambda **kwargs: FailingDecoder(kwargs), recording=True
        )
        display.show_jpeg(b"good", probe=False)
        buffer = display._framebuffer
        with self.assertRaises(tft.TFTDisplayError):
            display.show_jpeg(b"incomplete", probe=False)
        self.assertTrue(display._camera_frame_visible)
        self.assertEqual(1, len(display.blits))
        display.show_jpeg(b"next", probe=False)
        self.assertEqual(2, len(display.blits))
        self.assertIs(buffer, display._framebuffer)

    def test_camera_jpeg_supports_legacy_decoder_from_board_firmware(self) -> None:
        decoder_instances = []

        def decoder_factory(**kwargs):
            decoder = FakeLegacyDecoder(kwargs)
            decoder_instances.append(decoder)
            return decoder

        display, _spi = self.make_display(
            decoder_factory=decoder_factory,
            recording=True,
        )
        jpeg = b"\xff\xd8legacy\xff\xd9"
        display.show_jpeg(jpeg)

        self.assertEqual([jpeg], decoder_instances[0].decode_calls)
        self.assertIsNone(display._framebuffer)
        self.assertEqual((48, 12, 224, 168), display.blits[-1][1:])

    def test_show_jpeg_can_skip_pixel_probe_and_uses_16kb_spi_chunks(self) -> None:
        display, spi = self.make_display(
            decoder_factory=lambda **kwargs: FakeDecoder(kwargs),
            recording=False,
        )
        display.show_jpeg(b"\xff\xd8fast-preview\xff\xd9", probe=False)
        self.assertIsNone(display._last_pixel_probe)
        pixel_chunks = [len(chunk) for chunk in spi.writes if len(chunk) > 100]
        self.assertEqual(
            [16384, 16384, 16384, 16384, 9728],
            pixel_chunks,
        )

    def test_vietnamese_names_are_transliterated_for_the_builtin_font(self) -> None:
        self.assertEqual("TU PHUONG LUAN", tft._ascii_upper("Tú Phương Luân"))

    def test_landscape_attendance_footer_stays_inside_the_display(self) -> None:
        display, _spi = self.make_display(rotation=1)
        display.show_camera_overlay()
        display.show_recognizing_overlay()
        display.show_attendance_result(
            {
                "employee": {
                    "id": 9,
                    "employee_code": "NV01",
                    "full_name": "Tú",
                },
                "attendance_action": "CHECK_IN",
            },
            "FINGERPRINT",
        )
        display.show_error("NOT_RECOGNIZED", "TRY AGAIN")

    def test_connection_footer_survives_screen_changes_without_covering_preview(self) -> None:
        display = LayoutRecordingDisplay(
            spi=FakeSPI(), pin_factory=FakePin, sleep_ms=lambda _ms: None,
            rotation=1,
        )
        display.show_ready()
        self.assertEqual("CHECKING CONNECTION", display.text_lines[-1][0])
        before_count = len(display.rectangles)
        display.show_connection_status("CONNECTED")
        footer_rects = display.rectangles[before_count:]
        self.assertIn((0, 222, 320, 18, tft.BG_FOOTER), footer_rects)
        self.assertTrue(all(y >= 222 for _x, y, _w, _h, _c in footer_rects))
        self.assertEqual("CONNECTED", display.text_lines[-1][0])

        for render in (
            lambda: display.show_message("FACE CAMERA", "LOOK AT CAMERA"),
            display.start_camera_preview,
            lambda: display.show_attendance_result({"attendance_action": "CHECK_IN"}),
            lambda: display.show_access_result({"access_result": "GRANTED"}),
            lambda: display.show_error("CAMERA ERROR", "TRY AGAIN"),
        ):
            render()
            self.assertEqual("CONNECTED", display.text_lines[-1][0])

        display.show_camera_overlay()
        self.assertIn((0, 188, 320, 34, tft.BG_SURFACE), display.rectangles)
        display.show_connection_status("DISCONNECTED")
        self.assertEqual("DISCONNECTED", display.text_lines[-1][0])

    def test_camera_overlay_and_fullscreen_modes_stay_inside_display(self) -> None:
        for rotation in (1, 0):
            display, _spi = self.make_display(
                decoder_factory=lambda **kwargs: FakeDecoder(kwargs),
                rotation=rotation,
            )
            display.show_ready()
            display.show_message("FINGERPRINT", "PLACE ENROLLED FINGER")
            display.show_message("RESET CAMERA", "PLEASE WAIT")
            display.show_attendance_result(
                {"employee": {"full_name": "Lê Thị Phương", "employee_code": "NV02"}, "attendance_action": "CHECK_OUT"},
                "FACE",
            )
            display.show_access_result(
                {"access_result": "GRANTED", "full_name": "Tú", "reason": "AUTHORIZED_FINGERPRINT", "execution_status": "UNLOCKING"}
            )
            display.show_access_result(
                {"access_result": "DENIED", "full_name": "UNKNOWN", "reason": "FINGERPRINT_NOT_REGISTERED"}
            )
            display.show_error("NOT ENROLLED", "TRY ANOTHER FINGER")

            # After showing a camera JPEG, attendance/error render as overlays.
            display.start_camera_preview()
            display.show_jpeg(b"\xff\xd8frame\xff\xd9")
            self.assertTrue(display._camera_frame_visible)
            display.show_camera_overlay()
            display.show_recognizing_overlay()
            display.show_attendance_result(
                {"employee": {"full_name": "Nguyễn Minh Tú", "employee_code": "NV01"}, "attendance_action": "CHECK_IN"},
                "FACE",
            )
            display.show_error("NOT_RECOGNIZED", "Face was not recognized.")

    def test_extended_punctuation_glyphs_render_without_fallback(self) -> None:
        for symbol in ("_", "(", ")", ",", "+", "%", "#", "'", "=", "[", "]"):
            self.assertIn(symbol, tft._FONT)
        self.assertEqual("CHECK IN", tft._humanize_label("CHECK_IN"))
        self.assertEqual("NOT RECOGNIZED", tft._humanize_label("NOT_RECOGNIZED"))

    def test_example_config_keeps_unverified_hardware_disabled(self) -> None:
        source = (FIRMWARE_DIR / "config.example.py").read_text(encoding="utf-8")
        main_source = (FIRMWARE_DIR / "main.py").read_text(encoding="utf-8")
        self.assertIn("TFT_ENABLED = False", source)
        self.assertIn("TFT_SHOW_CAMERA_FRAME = True", source)
        self.assertIn("TFT_ROTATION = 1", source)
        # The example pair targets the mounted OV5640. Missing settings on
        # older boards still use the unrotated fallback in main.py.
        backend_example = (FIRMWARE_DIR.parent / ".env.example").read_text(encoding="utf-8")
        self.assertIn("CAMERA_ROTATION_DEG = 90", source.splitlines())
        self.assertIn("CAMERA_DEVICE_ROTATION_DEG=90", backend_example.splitlines())
        self.assertIn('getattr(device_config, "TFT_ENABLED", False)', main_source)
        self.assertIn('getattr(device_config, "CAMERA_ROTATION_DEG", 0)', main_source)
        self.assertIn('_tft_call("show_jpeg", frame)', main_source)
        self.assertIn('_tft_call("show_attendance_result", result, "FACE")', main_source)

    def test_camera_quarter_turn_keeps_224x168_layout_and_center_crops_rotated_frame(self) -> None:
        class CenterMarkedLegacyDecoder:
            def __init__(self, kwargs):
                self.kwargs = kwargs

            def get_img_info(self, _data):
                return [640, 480]

            def decode(self, _data):
                width = self.kwargs["scale_height"]  # 224 after 90/270 rotation
                height = self.kwargs["scale_width"]  # 296 after 90/270 rotation
                buf = bytearray(width * height * 2)
                row_bytes = width * 2
                # Paint top band 0x1111, center band 0x2222, bottom band 0x3333.
                for y in range(height):
                    val = 0x1111 if y < 64 else (0x2222 if y < 232 else 0x3333)
                    pixel = bytes(((val >> 8) & 0xFF, val & 0xFF))
                    buf[y * row_bytes:(y + 1) * row_bytes] = pixel * width
                return memoryview(buf)

        for cam_deg in (90, 270):
            decoder_instances = []

            def decoder_factory(**kwargs):
                decoder = CenterMarkedLegacyDecoder(kwargs)
                decoder_instances.append(decoder)
                return decoder

            display, _spi = self.make_display(
                decoder_factory=decoder_factory,
                recording=True,
                rotation=1,
                camera_rotation_deg=cam_deg,
            )
            display.start_camera_preview()
            display.show_jpeg(b"\xff\xd8portrait-frame\xff\xd9")
            blitted_bytes, bx, by, bw, bh = display.blits[-1]
            display.show_camera_overlay()
            display.show_recognizing_overlay()
            display.show_attendance_result(
                {"employee": {"full_name": "Nguyễn Minh Tú", "employee_code": "NV01"}, "attendance_action": "CHECK_IN"},
                "FACE",
            )
            display.show_error("NOT_RECOGNIZED", "Face was not recognized.")

            self.assertEqual((48, 12, 224, 168), (display.preview_x, display.preview_y, display.preview_width, display.preview_height))
            self.assertEqual((48, 12, 224, 168), (bx, by, bw, bh))
            self.assertEqual(224 * 168 * 2, len(blitted_bytes))
            self.assertEqual(b"\x22\x22", bytes(blitted_bytes[:2]))
            self.assertEqual(b"\x22\x22", bytes(blitted_bytes[-2:]))

            decoder = decoder_instances[0]
            self.assertEqual(cam_deg, decoder.kwargs["rotation"])
            self.assertEqual(296, decoder.kwargs["scale_width"])
            self.assertEqual(224, decoder.kwargs["scale_height"])

        # Portrait TFT (rotation=0) + 90 deg camera also keeps 224x168 layout.
        portrait_display, _spi = self.make_display(
            decoder_factory=lambda **kwargs: CenterMarkedLegacyDecoder(kwargs),
            recording=True,
            rotation=0,
            camera_rotation_deg=90,
        )
        self.assertEqual((8, 0, 224, 168), (portrait_display.preview_x, portrait_display.preview_y, portrait_display.preview_width, portrait_display.preview_height))
        portrait_display.start_camera_preview()
        portrait_display.show_jpeg(b"\xff\xd8portrait-tft\xff\xd9")
        self.assertEqual((8, 0, 224, 168), portrait_display.blits[-1][1:])

        # Invalid camera rotation must be rejected.
        with self.assertRaisesRegex(ValueError, "Camera rotation"):
            self.make_display(rotation=1, camera_rotation_deg=45)


if __name__ == "__main__":
    unittest.main()
