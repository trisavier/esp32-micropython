"""Host-side safety tests for the PCA9685 SG90 door simulator."""

import asyncio
import importlib.util
from pathlib import Path
import sys
import unittest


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
    def test_servo_writes_channel_zero_and_returns_closed(self):
        controller = pca.PCA9685(i2c=FakeI2C())
        servo = pca.DoorServo(controller=controller, open_ms=500)
        asyncio.run(servo.open_once(asyncio))
        channel_writes = [
            payload for _, payload in controller.i2c.writes if payload[0] == 0x06
        ]
        self.assertGreaterEqual(len(channel_writes), 3)
        self.assertEqual(0, channel_writes[-1][1])
        self.assertEqual(0, channel_writes[-1][2])

    def test_invalid_channel_and_duration_are_rejected(self):
        controller = pca.PCA9685(i2c=FakeI2C())
        with self.assertRaises(ValueError):
            controller.set_pwm(16, 0, 0)
        with self.assertRaises(ValueError):
            pca.DoorServo(controller=controller, open_ms=100)


if __name__ == "__main__":
    unittest.main()
