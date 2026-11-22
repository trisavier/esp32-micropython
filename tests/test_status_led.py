"""Host-side tests for the two ordinary attendance status LEDs."""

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


hardware = load_firmware_module("status_hardware", "hardware_config.py")
status_led = load_firmware_module("attendance_status_led", "status_led.py")


class FakePin:
    OUT = 1
    instances = {}

    def __init__(self, number, _mode, *, value=0):
        self.number = number
        self.values = [value]
        self.instances[number] = self

    def value(self, new_value=None):
        if new_value is None:
            return self.values[-1]
        self.values.append(new_value)


class StatusLedTests(unittest.TestCase):
    def setUp(self) -> None:
        FakePin.instances = {}

    def test_two_ordinary_leds_use_gpio47_and_gpio48(self) -> None:
        self.assertEqual(47, hardware.GREEN_LED_PIN)
        self.assertEqual(48, hardware.RED_LED_PIN)
        self.assertTrue(hardware.LED_ACTIVE_HIGH)
        self.assertFalse(hasattr(hardware, "WS2812_PIN"))

    def test_success_and_error_are_mutually_exclusive(self) -> None:
        leds = status_led.AttendanceStatusLeds(pin_factory=FakePin)
        green = FakePin.instances[47]
        red = FakePin.instances[48]

        leds.success()
        self.assertEqual((1, 0), (green.value(), red.value()))
        leds.error()
        self.assertEqual((0, 1), (green.value(), red.value()))
        leds.off()
        self.assertEqual((0, 0), (green.value(), red.value()))

    def test_face_and_fingerprint_results_drive_the_leds(self) -> None:
        main_source = (FIRMWARE_DIR / "main.py").read_text(encoding="utf-8")
        self.assertIn('_led_call("success")', main_source)
        self.assertIn('_led_call("error")', main_source)
        self.assertIn("FINGERPRINT_RESULT_DISPLAY_SECONDS", main_source)
        self.assertIn('_try_claim_device_workflow("fingerprint")', main_source)
        self.assertIn('_try_claim_device_workflow("camera")', main_source)
        self.assertIn("shared_wifi = WiFiManager(", main_source)
        self.assertIn("device_server_async(", main_source)
        self.assertIn("fingerprint_access_loop_async(", main_source)
        self.assertIn("mqtt=shared_mqtt", main_source)
        self.assertIn("sensor=shared_sensor", main_source)
        self.assertIn("_block_next_scan_until_finger_removed", main_source)
        self.assertIn("_recover_fingerprint_sensor", main_source)
        self.assertIn("except AS608Error as exc", main_source)
        loop_source = main_source.split(
            "async def fingerprint_access_loop_async", 1
        )[1].split("def enroll_fingerprint", 1)[0]
        self.assertLess(
            loop_source.index("match = sensor.scan_once()"),
            loop_source.index('_try_claim_device_workflow("fingerprint")'),
        )
        self.assertIn(
            'print("[READY] Fingerprint result cleared; both LEDs off")',
            main_source,
        )
        self.assertNotIn("WS2812", main_source)


if __name__ == "__main__":
    unittest.main()
