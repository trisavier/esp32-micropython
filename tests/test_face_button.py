"""Host-side tests for the active-low face scan button."""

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


hardware = load_firmware_module("button_hardware", "hardware_config.py")
face_button = load_firmware_module("face_scan_button", "face_button.py")


class FakePin:
    IN = 0
    PULL_UP = 2
    IRQ_FALLING = 4

    def __init__(self, number, mode, pull):
        self.number = number
        self.mode = mode
        self.pull = pull
        self.level = 1
        self.irq_handler = None
        self.irq_trigger = None
        self.irq_hard = None

    def value(self):
        return self.level

    def irq(self, *, handler, trigger, hard=False):
        self.irq_handler = handler
        self.irq_trigger = trigger
        self.irq_hard = hard
        return self

    def press_and_release_during_blocking_work(self):
        self.level = 0
        self.irq_handler(self)
        self.level = 1


class FaceButtonTests(unittest.TestCase):
    def test_button_uses_free_gpio39_with_internal_pull_up(self) -> None:
        self.assertEqual(39, hardware.FACE_SCAN_BUTTON_PIN)
        button = face_button.FaceScanButton(pin_factory=FakePin)
        self.assertEqual(39, button._pin.number)
        self.assertEqual(FakePin.IN, button._pin.mode)
        self.assertEqual(FakePin.PULL_UP, button._pin.pull)

    def test_reset_button_replaces_buzzer_on_gpio2(self) -> None:
        self.assertEqual(2, hardware.CAMERA_RESET_BUTTON_PIN)
        self.assertFalse(hasattr(hardware, "ACTIVE_BUZZER_PIN"))
        button = face_button.CameraResetButton(pin_factory=FakePin)
        self.assertEqual(2, button._pin.number)
        self.assertEqual(FakePin.PULL_UP, button._pin.pull)

    def test_button_is_active_low(self) -> None:
        button = face_button.FaceScanButton(pin_factory=FakePin)
        self.assertFalse(button.is_pressed())
        button._pin.level = 0
        self.assertTrue(button.is_pressed())

    def test_reset_button_latches_a_short_press_until_async_loop_consumes_it(self) -> None:
        button = face_button.CameraResetButton(pin_factory=FakePin)

        button._pin.press_and_release_during_blocking_work()

        self.assertFalse(button.is_pressed())
        self.assertTrue(button.consume_press())
        self.assertFalse(button.consume_press())
        self.assertEqual(FakePin.IRQ_FALLING, button._pin.irq_trigger)
        self.assertTrue(button._pin.irq_hard)

    def test_gpio39_short_press_is_consumed_once(self):
        button = face_button.FaceScanButton(pin_factory=FakePin)
        button._pin.press_and_release_during_blocking_work()
        self.assertTrue(button.consume_press())
        self.assertFalse(button.consume_press())
        button._pin.press_and_release_during_blocking_work()
        button.clear_press_latch()
        self.assertFalse(button.consume_press())

    def test_firmware_debounces_and_requires_release(self) -> None:
        source = (FIRMWARE_DIR / "main.py").read_text(encoding="utf-8")
        self.assertIn("FACE_BUTTON_DEBOUNCE_MS", source)
        self.assertIn("20 <= FACE_BUTTON_DEBOUNCE_MS <= 500", source)
        self.assertIn("while button.is_pressed()", source)
        self.assertIn("_claim_camera_operation", source)
        self.assertIn("_run_face_recognition_session", source)
        self.assertIn("_show_face_preview", source)
        self.assertIn("run_tft_camera_preview_test", source)
        self.assertIn("FACE_TFT_PREVIEW_FRAMES", source)
        self.assertIn("CAPTURE_MODE_PREVIEW", source)
        self.assertIn("FACE_RESULT_DISPLAY_SECONDS", source)
        self.assertIn("_schedule_ready_reset", source)
        self.assertIn('_led_call("off")', source)
        self.assertIn('_tft_call("show_ready")', source)
        self.assertIn("_camera_reset_button_loop", source)
        self.assertIn("button.consume_press()", source)
        self.assertIn("_reset_camera_and_ui", source)
        self.assertIn('await camera.shutdown()', source)
        self.assertIn('session_state["reset_requested"]', source)
        preview_block = source.split(
            'if method == "POST" and path == "/preview/start":', 1
        )[1].split('if method == "POST" and path == "/preview/stop":', 1)[0]
        recognize_block = source.split(
            'if method == "POST" and path == "/recognize":', 1
        )[1].split("response_started = True\n        await _send_device_json", 1)[0]
        self.assertNotIn("_schedule_ready_reset", preview_block)
        self.assertIn("_schedule_ready_reset", recognize_block)


if __name__ == "__main__":
    unittest.main()
