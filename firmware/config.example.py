WIFI_SSID = "YOUR_WIFI_SSID"
WIFI_PASSWORD = "YOUR_WIFI_PASSWORD"
SERVER_URL = "http://xxx.xxx:8000/api/v1/faces/recognize"

DEVICE_ID = "esp32-s3-cam-01"
WIFI_TIMEOUT_SECONDS = 20
HTTP_TIMEOUT_SECONDS = 20
HTTP_RETRY_COUNT = 2

# Mosquitto must be reachable from the ESP32 on the same LAN.
# Leave empty to reuse the PC host already present in SERVER_URL.
MQTT_HOST = "xxx.xxx"
MQTT_PORT = 1883
MQTT_USERNAME = "xxx.xxx"
MQTT_PASSWORD = "xxx.xxx"
MQTT_KEEPALIVE_SECONDS = 30
FINGERPRINT_RESPONSE_TIMEOUT_SECONDS = 30
FINGERPRINT_RESULT_DISPLAY_SECONDS = 5

# 2.8-inch SPI TFT with confirmed ILI9341 controller, landscape 320x240.
# Keep disabled until the supply voltage and wiring are verified.
# Touch and the TFT microSD socket are intentionally not used.
TFT_ENABLED = False
TFT_SHOW_CAMERA_FRAME = True
TFT_ROTATION = 1

# Keep False during development so a reset cannot create attendance by itself.
AUTO_RECOGNIZE_ON_BOOT = False

# Keep False until AS608 wiring, Mosquitto, credential mapping, and MQTT are
# validated. When True it can run alongside the camera control server.
AUTO_START_FINGERPRINT_ACCESS = False

# Momentary active-low button on GPIO39 requests exactly one face scan.
FACE_BUTTON_ENABLED = True
FACE_BUTTON_DEBOUNCE_MS = 50
FACE_RESULT_DISPLAY_SECONDS = 5
# Before recognition, show VGA frames downscaled to the 320x240 TFT for clarity.
FACE_TFT_PREVIEW_FRAMES = 10
FACE_TFT_PREVIEW_INTERVAL_MS = 0

# GPIO2 reset button clears the local UI and forces camera/preview to cool idle.
CAMERA_RESET_BUTTON_ENABLED = True
CAMERA_RESET_BUTTON_DEBOUNCE_MS = 50

# Fingerprint access authorization is active, but a physical relay remains
# disabled until its separate power circuit and GPIO are verified.
DOOR_RELAY_ENABLED = False
DOOR_RELAY_ACTIVE_HIGH = True
DOOR_UNLOCK_MS = 3000

# Optional SG90 door simulation through PCA9685 channel 0.
# I2C is fixed to SDA=GPIO47 and SCL=GPIO48 on this project board.
DOOR_SERVO_ENABLED = False
DOOR_SERVO_CHANNEL = 0
DOOR_SERVO_CLOSED_ANGLE = 90
DOOR_SERVO_OPEN_ANGLE = 0
DOOR_SERVO_OPEN_MS = 3000
STATUS_LEDS_ENABLED = True
STATUS_LED_DRIVER = "gpio"

# Starts a local snapshot server; it never captures until the web page asks.
AUTO_START_DEVICE_SERVER = True
DEVICE_HTTP_PORT = 8080
DEVICE_WRITE_TIMEOUT_MS = 5000
PREVIEW_IDLE_TIMEOUT_MS = 35000
DEVICE_KEEPALIVE_IDLE_MS = 10000
