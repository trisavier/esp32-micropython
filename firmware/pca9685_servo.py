"""Small PCA9685 driver used by the optional SG90 door simulator."""

import time

try:
    from machine import I2C, Pin
except ImportError:  # Host-side tests provide factories explicitly.
    I2C = None
    Pin = None

from hardware_config import (
    DOOR_SERVO_CHANNEL,
    PCA9685_ADDRESS,
    PCA9685_I2C_ID,
    PCA9685_SCL_PIN,
    PCA9685_SDA_PIN,
)


class PCA9685Error(RuntimeError):
    """Raised when the PCA9685 cannot be initialized safely."""


_DEFAULT_CONTROLLER = None


class PCA9685:
    MODE1 = 0x00
    MODE2 = 0x01
    PRESCALE = 0xFE
    LED0_ON_L = 0x06

    def __init__(self, i2c=None, address=PCA9685_ADDRESS, i2c_factory=None, pin_factory=None):
        if i2c is None:
            i2c_factory = i2c_factory or I2C
            pin_factory = pin_factory or Pin
            if i2c_factory is None or pin_factory is None:
                raise PCA9685Error("machine.I2C and machine.Pin are unavailable")
            i2c = i2c_factory(
                PCA9685_I2C_ID,
                sda=pin_factory(PCA9685_SDA_PIN),
                scl=pin_factory(PCA9685_SCL_PIN),
                freq=400000,
            )
        self.i2c = i2c
        self.address = int(address)
        self._write8(self.MODE1, 0x00)
        # Totem-pole outputs are required for stable LED and SG90 pulses.
        self._write8(self.MODE2, 0x04)
        self._set_pwm_frequency(50)
        self.set_pwm(0, 0, 0)

    def _write8(self, register, value):
        self.i2c.writeto(self.address, bytes((register & 0xFF, value & 0xFF)))

    def _read8(self, register):
        self.i2c.writeto(self.address, bytes((register & 0xFF,)))
        return self.i2c.readfrom(self.address, 1)[0]

    def _set_pwm_frequency(self, frequency_hz):
        if frequency_hz <= 0:
            raise ValueError("PCA9685 frequency must be positive")
        prescale = int(round(25000000.0 / (4096.0 * frequency_hz) - 1))
        old_mode = self._read8(self.MODE1)
        self._write8(self.MODE1, (old_mode & 0x7F) | 0x10)
        self._write8(self.PRESCALE, prescale)
        self._write8(self.MODE1, old_mode)
        sleep_ms = getattr(time, "sleep_ms", None)
        if sleep_ms is not None:
            sleep_ms(5)
        else:
            time.sleep(0.005)
        # RESTART + auto-increment + ALLCALL; required after waking oscillator.
        self._write8(self.MODE1, old_mode | 0xA1)

    def set_pwm(self, channel, on, off):
        channel = int(channel)
        if not 0 <= channel <= 15:
            raise ValueError("PCA9685 channel must be between 0 and 15")
        base = self.LED0_ON_L + 4 * channel
        payload = bytes((
            base,
            on & 0xFF,
            (on >> 8) & 0x0F,
            off & 0xFF,
            (off >> 8) & 0x0F,
        ))
        written = self.i2c.writeto(self.address, payload)
        if written is not None and written != len(payload):
            raise OSError("PCA9685 incomplete PWM write")

    def set_servo_angle(self, channel, angle, min_us=500, max_us=2500):
        angle = max(0, min(180, int(angle)))
        pulse_us = min_us + (max_us - min_us) * angle / 180.0
        ticks = int(round(pulse_us * 4096.0 / 20000.0))
        self.set_pwm(channel, 0, ticks)


def get_default_controller():
    """Share one hardware I2C instance between servo and LED channels."""
    global _DEFAULT_CONTROLLER
    if _DEFAULT_CONTROLLER is None:
        _DEFAULT_CONTROLLER = PCA9685()
    return _DEFAULT_CONTROLLER


class DoorServo:
    """Open a SG90 briefly, then always return it to the closed angle."""

    def __init__(
        self,
        *,
        channel=DOOR_SERVO_CHANNEL,
        closed_angle=90,
        open_angle=0,
        open_ms=3000,
        controller=None,
    ):
        if not 500 <= int(open_ms) <= 15000:
            raise ValueError("Servo open duration must be between 500 and 15000 ms")
        self.channel = int(channel)
        self.closed_angle = int(closed_angle)
        self.open_angle = int(open_angle)
        self.open_ms = int(open_ms)
        self.controller = controller or get_default_controller()
        self.close()

    @property
    def available(self):
        return self.controller is not None

    def open(self):
        self.controller.set_servo_angle(self.channel, self.open_angle)

    def close(self):
        # Repeat only the idempotent close command, including at boot and
        # in cancellation cleanup. Limit backoff to 60 ms in total.
        for attempt in range(3):
            try:
                self.controller.set_servo_angle(self.channel, self.closed_angle)
                return
            except OSError as exc:
                if attempt == 2:
                    raise OSError("PCA9685 close failed after 3 attempts: {}".format(exc))
                delay_ms = 20 * (attempt + 1)
                if hasattr(time, "sleep_ms"):
                    time.sleep_ms(delay_ms)
                else:
                    time.sleep(delay_ms / 1000)

    async def open_once(self, asyncio_module):
        if not self.available:
            return False
        try:
            self.open()
            sleep_ms = getattr(asyncio_module, "sleep_ms", None)
            if sleep_ms is not None:
                await sleep_ms(self.open_ms)
            else:
                await asyncio_module.sleep(self.open_ms / 1000)
        finally:
            self.close()
        return True
