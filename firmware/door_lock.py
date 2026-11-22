"""Fail-secure relay abstraction for fingerprint door access."""

try:
    import uasyncio as asyncio
except ImportError:  # Host-side tests.
    import asyncio

try:
    from machine import Pin
except ImportError:  # Host-side tests inject a fake pin factory.
    Pin = None

from hardware_config import DOOR_RELAY_PIN


class DoorLockConfigurationError(RuntimeError):
    """The relay was enabled without a verified GPIO configuration."""


class DoorLock:
    """Pulse one low-voltage relay while keeping the default state locked."""

    def __init__(
        self,
        *,
        enabled=False,
        active_high=True,
        unlock_ms=3000,
        pin_factory=None,
    ):
        self.enabled = bool(enabled)
        self.unlock_ms = int(unlock_ms)
        if not 500 <= self.unlock_ms <= 15000:
            raise ValueError("Door unlock duration must be between 500 and 15000 ms")
        self._on_level = 1 if active_high else 0
        self._off_level = 0 if active_high else 1
        self._pin = None
        if not self.enabled:
            return
        if DOOR_RELAY_PIN is None:
            raise DoorLockConfigurationError(
                "Door relay is enabled but DOOR_RELAY_PIN is not assigned"
            )
        pin_factory = pin_factory or Pin
        if pin_factory is None:
            raise DoorLockConfigurationError("machine.Pin is unavailable")
        output_mode = getattr(pin_factory, "OUT", 1)
        self._pin = pin_factory(
            DOOR_RELAY_PIN,
            output_mode,
            value=self._off_level,
        )

    @property
    def available(self):
        return self.enabled and self._pin is not None

    def lock(self):
        if self._pin is not None:
            self._pin.value(self._off_level)

    async def unlock_once(self):
        """Unlock for a bounded interval and always return to the locked state."""
        if not self.available:
            return False
        self._pin.value(self._on_level)
        try:
            sleep_ms = getattr(asyncio, "sleep_ms", None)
            if sleep_ms is not None:
                await sleep_ms(self.unlock_ms)
            else:
                await asyncio.sleep(self.unlock_ms / 1000)
        finally:
            self.lock()
        return True
