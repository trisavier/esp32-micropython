"""Active-low physical button used to request one face scan."""

try:
    from machine import Pin
except ImportError:  # Host-side tests inject a fake pin factory.
    Pin = None

from hardware_config import CAMERA_RESET_BUTTON_PIN, FACE_SCAN_BUTTON_PIN


class ActiveLowButton:
    """Read one button wired between a GPIO and GND with an internal pull-up."""

    def __init__(self, pin_number, pin_factory=None):
        pin_factory = pin_factory or Pin
        if pin_factory is None:
            raise RuntimeError("machine.Pin is unavailable")
        input_mode = getattr(pin_factory, "IN", 0)
        pull_up = getattr(pin_factory, "PULL_UP", None)
        if pull_up is None:
            raise RuntimeError("machine.Pin.PULL_UP is unavailable")
        self._pin_factory = pin_factory
        self._pin = pin_factory(pin_number, input_mode, pull_up)
        self._press_latched = False
        self._irq = None

    def is_pressed(self):
        return self._pin.value() == 0

    def _latch_press(self, _pin):
        # Keep the IRQ handler allocation-free: record only one boolean.  The
        # asyncio task performs debounce, camera shutdown, and UI updates.
        self._press_latched = True

    def enable_press_latch(self):
        """Remember a falling edge even while camera/TFT code blocks asyncio."""
        irq = getattr(self._pin, "irq", None)
        trigger = getattr(self._pin_factory, "IRQ_FALLING", None)
        if irq is None or trigger is None:
            return False
        try:
            self._irq = irq(
                handler=self._latch_press,
                trigger=trigger,
                hard=True,
            )
        except TypeError:
            self._irq = irq(handler=self._latch_press, trigger=trigger)
        return True

    def consume_press(self):
        """Consume one latched edge, falling back to the current pin level."""
        if self._press_latched:
            self._press_latched = False
            return True
        return self.is_pressed()

    def clear_press_latch(self):
        self._press_latched = False


class FaceScanButton(ActiveLowButton):
    def __init__(self, pin_factory=None):
        super().__init__(FACE_SCAN_BUTTON_PIN, pin_factory=pin_factory)
        self.enable_press_latch()


class CameraResetButton(ActiveLowButton):
    def __init__(self, pin_factory=None):
        super().__init__(CAMERA_RESET_BUTTON_PIN, pin_factory=pin_factory)
        self.enable_press_latch()
