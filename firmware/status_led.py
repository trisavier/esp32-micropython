"""Fail-open driver for two ordinary attendance status LEDs."""

try:
    from machine import Pin
except ImportError:  # Host-side tests inject a fake pin factory.
    Pin = None

from hardware_config import GREEN_LED_PIN, LED_ACTIVE_HIGH, RED_LED_PIN


class AttendanceStatusLeds:
    """Drive mutually exclusive green-success and red-error LEDs."""

    def __init__(self, pin_factory=None, active_high=LED_ACTIVE_HIGH):
        pin_factory = pin_factory or Pin
        if pin_factory is None:
            raise RuntimeError("machine.Pin is unavailable")

        self._on_level = 1 if active_high else 0
        self._off_level = 0 if active_high else 1
        output_mode = getattr(pin_factory, "OUT", 1)
        self._green = pin_factory(
            GREEN_LED_PIN,
            output_mode,
            value=self._off_level,
        )
        self._red = pin_factory(
            RED_LED_PIN,
            output_mode,
            value=self._off_level,
        )

    def _set(self, *, green, red):
        # Turn the opposite color off first so both LEDs never indicate at once.
        if green:
            self._red.value(self._off_level)
            self._green.value(self._on_level)
        elif red:
            self._green.value(self._off_level)
            self._red.value(self._on_level)
        else:
            self._green.value(self._off_level)
            self._red.value(self._off_level)

    def off(self):
        self._set(green=False, red=False)

    def processing(self):
        self.off()

    def success(self):
        self._set(green=True, red=False)

    def error(self):
        self._set(green=False, red=True)
