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
        return memoryview(bytearray(320 * 240 * 2))


class RecordingDisplay(tft.ILI9341Display):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.blits = []

    def blit_rgb565(self, data, x, y, width, height):
        self.blits.append((data, x, y, width, height))


class TFTDisplayTests(unittest.TestCase):
    def make_display(self, *, decoder_factory=None, recording=False, rotation=1):
        spi = FakeSPI()
        display_type = RecordingDisplay if recording else tft.ILI9341Display
        display = display_type(
            spi=spi,
            pin_factory=FakePin,
            decoder_factory=decoder_factory,
            sleep_ms=lambda _milliseconds: None,
            rotation=rotation,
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
        self.assertEqual(320, decoder.kwargs["scale_width"])
        self.assertEqual(240, decoder.kwargs["scale_height"])
        self.assertEqual(framebuffer_id, id(display._framebuffer))
        self.assertEqual(2, len(display.blits))
        self.assertEqual((0, 0, 320, 240), display.blits[-1][1:])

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
        self.assertEqual((0, 0, 320, 240), display.blits[-1][1:])

    def test_vietnamese_names_are_transliterated_for_the_builtin_font(self) -> None:
        self.assertEqual("TRI PHUONG LUAN", tft._ascii_upper("Trí Phương Luân"))

    def test_landscape_attendance_footer_stays_inside_the_display(self) -> None:
        display, _spi = self.make_display(rotation=1)
        display.show_camera_overlay()
        display.show_recognizing_overlay()
        display.show_attendance_result(
            {
                "employee": {
                    "id": 9,
                    "employee_code": "NV01",
                    "full_name": "Trí",
                },
                "attendance_action": "CHECK_IN",
            },
            "FINGERPRINT",
        )
        display.show_error("NOT_RECOGNIZED", "TRY AGAIN")

    def test_example_config_keeps_unverified_hardware_disabled(self) -> None:
        source = (FIRMWARE_DIR / "config.example.py").read_text(encoding="utf-8")
        main_source = (FIRMWARE_DIR / "main.py").read_text(encoding="utf-8")
        self.assertIn("TFT_ENABLED = False", source)
        self.assertIn("TFT_SHOW_CAMERA_FRAME = True", source)
        self.assertIn("TFT_ROTATION = 1", source)
        self.assertIn('getattr(device_config, "TFT_ENABLED", False)', main_source)
        self.assertIn('_tft_call("show_jpeg", frame)', main_source)
        self.assertIn('_tft_call("show_attendance_result", result, "FACE")', main_source)


if __name__ == "__main__":
    unittest.main()
