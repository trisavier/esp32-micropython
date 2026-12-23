"""Central GPIO assignments from PROJECT_CONTEXT.md.

This module contains constants only and performs no hardware initialization.
"""
# OV5640 camera
CAMERA_SIOD_PIN = 4
CAMERA_SIOC_PIN = 5
CAMERA_VSYNC_PIN = 6
CAMERA_HREF_PIN = 7
CAMERA_XCLK_PIN = 15
CAMERA_PCLK_PIN = 13
CAMERA_D0_PIN = 11
CAMERA_D1_PIN = 9
CAMERA_D2_PIN = 8
CAMERA_D3_PIN = 10
CAMERA_D4_PIN = 12
CAMERA_D5_PIN = 18
CAMERA_D6_PIN = 17
CAMERA_D7_PIN = 16
CAMERA_DATA_PINS = (
    CAMERA_D0_PIN,
    CAMERA_D1_PIN,
    CAMERA_D2_PIN,
    CAMERA_D3_PIN,
    CAMERA_D4_PIN,
    CAMERA_D5_PIN,
    CAMERA_D6_PIN,
    CAMERA_D7_PIN,
)
CAMERA_PWDN_PIN = -1
CAMERA_RESET_PIN = -1

# 2.8-inch ILI9341 TFT (landscape 320x240).
#
# Touch and the TFT microSD socket are intentionally not connected.
TFT_SPI_ID = 1
TFT_SCK_PIN = 42
TFT_MOSI_PIN = 41
# The display is write-only. Reuse the former MISO wire for a deterministic
# hardware reset so the controller cannot fall back to portrait addressing.
TFT_MISO_PIN = None
TFT_CS_PIN = 21
TFT_DC_PIN = 1
TFT_RESET_PIN = 40
TFT_BACKLIGHT_PIN = None
# 20 MHz reduces a full 320x240 RGB565 transfer from about 1.23 seconds to a
# theoretical 61 ms. The ILI9341 and the current short SPI wiring support it.
TFT_SPI_BAUDRATE = 20_000_000

# AS608 UART pins from the ESP32 perspective
AS608_UART_ID = 1
AS608_BAUDRATE = 57600
AS608_ESP_RX_PIN = 14
AS608_ESP_TX_PIN = 38

# Indicators. GPIO47/48 are reassigned to the PCA9685 I2C bus because the
# board's GPIO19/20 USB pins do not acknowledge the controller reliably.
# Keep the LED outputs disabled when the servo configuration is enabled.
GREEN_LED_PIN = 47
RED_LED_PIN = 48
LED_ACTIVE_HIGH = True

# Momentary button: GPIO39 -> button -> GND. Internal pull-up makes it active-low.
FACE_SCAN_BUTTON_PIN = 39

# Second momentary button: GPIO2 -> button -> GND.
CAMERA_RESET_BUTTON_PIN = 2

# Door actuator is intentionally unassigned until a relay/lock module and a
# verified safe GPIO are physically connected. Never drive a lock from a GPIO.
DOOR_RELAY_PIN = None

# OV5640's native SCCB driver takes I2C1 on GPIO4/5 during camera init.
# Keep PCA9685 on I2C0 so camera shutdown cannot detach the LEDs or servo.
PCA9685_I2C_ID = 0
PCA9685_SDA_PIN = 47
PCA9685_SCL_PIN = 48
PCA9685_ADDRESS = 0x40
DOOR_SERVO_CHANNEL = 0
GREEN_LED_CHANNEL = 1
RED_LED_CHANNEL = 2
