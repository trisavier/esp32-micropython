"""Two attendance LEDs driven by spare PCA9685 channels."""

from hardware_config import GREEN_LED_CHANNEL, RED_LED_CHANNEL
from pca9685_servo import get_default_controller


class PCA9685StatusLeds:
    """Keep green and red indicators mutually exclusive."""

    def __init__(self, controller=None):
        self._controller = controller or get_default_controller()

    def _set(self, *, green, red):
        self._controller.set_pwm(GREEN_LED_CHANNEL, 0, 4095 if green else 0)
        self._controller.set_pwm(RED_LED_CHANNEL, 0, 4095 if red else 0)

    def off(self):
        self._set(green=False, red=False)

    def processing(self):
        self.off()

    def success(self):
        self._set(green=True, red=False)

    def error(self):
        self._set(green=False, red=True)
