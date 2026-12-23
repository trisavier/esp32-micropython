"""Host-side safety tests for the PCA9685 SG90 door simulator."""

import asyncio
import importlib.util
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import AsyncMock, Mock, call, patch


ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / "firmware"


def load_module(name, filename):
    sys.path.insert(0, str(FIRMWARE))
    try:
        spec = importlib.util.spec_from_file_location(name, FIRMWARE / filename)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.pop(0)


pca = load_module("test_pca9685_servo", "pca9685_servo.py")
with patch.dict(sys.modules, {"secrets": ModuleType("secrets")}):
    device_main = load_module("test_servo_main", "main.py")


class FakeI2C:
    def __init__(self):
        self.writes = []
        self.registers = {0x00: 0}

    def writeto(self, address, data):
        payload = bytes(data)
        self.writes.append((address, payload))
        if len(payload) == 2:
            self.registers[payload[0]] = payload[1]

    def readfrom(self, _address, length):
        return bytes((self.registers.get(0x00, 0),))[:length]


class PCA9685ServoTests(unittest.TestCase):
    def test_pca_leaves_i2c1_for_the_ov5640_with_existing_wiring(self):
        factory = Mock(return_value=FakeI2C())
        pca.PCA9685(i2c_factory=factory, pin_factory=lambda pin: pin)
        factory.assert_called_once_with(0, sda=47, scl=48, freq=400000)

    def test_servo_writes_channel_zero_and_returns_closed(self):
        controller = pca.PCA9685(i2c=FakeI2C())
        servo = pca.DoorServo(controller=controller, open_ms=500)
        asyncio.run(servo.open_once(asyncio))
        channel_writes = [
            payload for _, payload in controller.i2c.writes if payload[0] == 0x06
        ]
        self.assertGreaterEqual(len(channel_writes), 3)
        # At 50 Hz the installation uses 1.5 ms closed and 0.5 ms open.
        self.assertEqual([307, 102, 307], [
            int.from_bytes(payload[3:5], "little") for payload in channel_writes[-3:]
        ])

    def test_short_write_then_bus_error_retries_only_the_close_pulse(self):
        bus = FakeI2C()
        servo = pca.DoorServo(controller=pca.PCA9685(i2c=bus))
        servo.open()
        with patch.object(bus, "writeto", side_effect=[2, OSError("I2C"), 5]) as send:
            servo.close()
        self.assertEqual([call(0x40, bytes((6, 0, 0, 51, 1)))] * 3, send.call_args_list)

    def test_permanent_close_fault_reports_unknown_door_position_on_tft(self):
        controller = Mock()
        servo = pca.DoorServo(controller=controller)
        controller.set_servo_angle.reset_mock()
        controller.set_servo_angle.side_effect = [None] + [OSError("offline")] * 3
        mqtt = AsyncMock()
        mqtt.wait_for_response.return_value = {
            "status": "COMPLETED", "result": {"access_result": "GRANTED"},
        }
        with (
            patch.object(device_main, "initialize_door_lock", return_value=None),
            patch.object(device_main, "initialize_door_servo", return_value=servo),
            patch.object(device_main, "_sleep_ms_async", AsyncMock()),
            patch.object(device_main, "_wait_for_finger_release_async", AsyncMock()),
            patch.object(device_main, "_reset_fingerprint_result_ui", AsyncMock()),
            patch.object(device_main, "_led_call") as led,
            patch.object(device_main, "_tft_call") as tft,
        ):
            response = asyncio.run(device_main._publish_fingerprint_match(
                Mock(), mqtt, AsyncMock(), {"finger_id": 7, "confidence": 82}
            ))
        self.assertEqual([call(0, 0)] + [call(0, 90)] * 3,
                         controller.set_servo_angle.call_args_list)
        self.assertEqual("SERVO_CLOSE_FAILED", response["result"]["execution_status"])
        tft.assert_called_with("show_error", "SERVO CLOSE FAILED", "CHECK DOOR")
        led.assert_called_with("error")

    def test_invalid_channel_and_duration_are_rejected(self):
        controller = pca.PCA9685(i2c=FakeI2C())
        with self.assertRaises(ValueError):
            controller.set_pwm(16, 0, 0)
        with self.assertRaises(ValueError):
            pca.DoorServo(controller=controller, open_ms=100)


if __name__ == "__main__":
    unittest.main()
