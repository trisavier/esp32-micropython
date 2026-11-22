"""Fail-secure tests for the optional fingerprint door relay."""

import asyncio
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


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


door_lock = load_firmware_module("fingerprint_door_lock", "door_lock.py")


class FakePin:
    OUT = 1

    def __init__(self, number, _mode, *, value=0):
        self.number = number
        self.values = [value]

    def value(self, new_value=None):
        if new_value is None:
            return self.values[-1]
        self.values.append(new_value)


class DoorLockTests(unittest.TestCase):
    def test_disabled_relay_never_claims_to_be_available(self) -> None:
        lock = door_lock.DoorLock(enabled=False)
        self.assertFalse(lock.available)
        self.assertFalse(asyncio.run(lock.unlock_once()))

    def test_enabled_relay_requires_a_verified_gpio(self) -> None:
        with (
            patch.object(door_lock, "DOOR_RELAY_PIN", None),
            self.assertRaises(door_lock.DoorLockConfigurationError),
        ):
            door_lock.DoorLock(enabled=True, pin_factory=FakePin)

    def test_unlock_is_bounded_and_always_returns_to_locked(self) -> None:
        async def no_wait(_seconds):
            return None

        with (
            patch.object(door_lock, "DOOR_RELAY_PIN", 37),
            patch.object(door_lock.asyncio, "sleep", side_effect=no_wait),
        ):
            lock = door_lock.DoorLock(
                enabled=True,
                active_high=True,
                unlock_ms=500,
                pin_factory=FakePin,
            )
            self.assertTrue(asyncio.run(lock.unlock_once()))

        self.assertEqual([0, 1, 0], lock._pin.values)

    def test_invalid_unlock_duration_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            door_lock.DoorLock(enabled=False, unlock_ms=100)


if __name__ == "__main__":
    unittest.main()
