"""ESP32 face-attendance and fingerprint-access client.

Face images use the Stage 7 HTTP path. AS608 matches publish only a finger ID
over MQTT. The backend owns all employee mappings and access decisions.
"""

import gc
import os
import socket
import sys
import time

try:
    import uasyncio as asyncio
except ImportError:  # Allows host-side contract tests.
    import asyncio

try:
    import ujson as json
except ImportError:
    import json

import secrets as device_config

from camera_handler import (
    CAPTURE_MODE_PREVIEW,
    CAPTURE_MODE_TFT_PREVIEW,
    CAPTURE_MODE_RECOGNITION,
    CameraHandler,
)
from door_lock import DoorLock
from face_button import CameraResetButton, FaceScanButton
from fingerprint import (
    AS608Error,
    AS608Sensor,
    AS608TimeoutError,
    STATUS_NO_FINGER,
)
from mqtt_client import DeviceMqttClient
from pca9685_servo import DoorServo
from pca9685_status_leds import PCA9685StatusLeds
from status_led import AttendanceStatusLeds
from tft_display import ILI9341Display, display_smoke_test
from wifi_manager import WiFiManager


WIFI_SSID = getattr(device_config, "WIFI_SSID", "")
WIFI_PASSWORD = getattr(device_config, "WIFI_PASSWORD", "")
SERVER_URL = getattr(device_config, "SERVER_URL", "")
DEVICE_ID = getattr(device_config, "DEVICE_ID", "esp32-s3-cam-01")
WIFI_TIMEOUT_SECONDS = int(getattr(device_config, "WIFI_TIMEOUT_SECONDS", 20))
HTTP_TIMEOUT_SECONDS = int(getattr(device_config, "HTTP_TIMEOUT_SECONDS", 20))
HTTP_RETRY_COUNT = int(getattr(device_config, "HTTP_RETRY_COUNT", 2))
MQTT_HOST = getattr(device_config, "MQTT_HOST", "")
MQTT_PORT = int(getattr(device_config, "MQTT_PORT", 1883))
MQTT_USERNAME = getattr(device_config, "MQTT_USERNAME", "")
MQTT_PASSWORD = getattr(device_config, "MQTT_PASSWORD", "")
MQTT_KEEPALIVE_SECONDS = int(
    getattr(device_config, "MQTT_KEEPALIVE_SECONDS", 30)
)
FINGERPRINT_RESPONSE_TIMEOUT_SECONDS = int(
    getattr(device_config, "FINGERPRINT_RESPONSE_TIMEOUT_SECONDS", 30)
)
FINGERPRINT_RESULT_DISPLAY_SECONDS = int(
    getattr(device_config, "FINGERPRINT_RESULT_DISPLAY_SECONDS", 5)
)
TFT_ENABLED = bool(getattr(device_config, "TFT_ENABLED", False))
TFT_SHOW_CAMERA_FRAME = bool(
    getattr(device_config, "TFT_SHOW_CAMERA_FRAME", True)
)
TFT_ROTATION = int(getattr(device_config, "TFT_ROTATION", 1))
CAMERA_ROTATION_DEG = int(getattr(device_config, "CAMERA_ROTATION_DEG", 0))
AUTO_RECOGNIZE_ON_BOOT = bool(
    getattr(device_config, "AUTO_RECOGNIZE_ON_BOOT", False)
)
AUTO_START_DEVICE_SERVER = bool(
    getattr(device_config, "AUTO_START_DEVICE_SERVER", False)
)
AUTO_START_FINGERPRINT_ACCESS = bool(
    getattr(device_config, "AUTO_START_FINGERPRINT_ACCESS", False)
)
DOOR_RELAY_ENABLED = bool(getattr(device_config, "DOOR_RELAY_ENABLED", False))
DOOR_RELAY_ACTIVE_HIGH = bool(
    getattr(device_config, "DOOR_RELAY_ACTIVE_HIGH", True)
)
DOOR_UNLOCK_MS = int(getattr(device_config, "DOOR_UNLOCK_MS", 3000))
DOOR_SERVO_ENABLED = bool(getattr(device_config, "DOOR_SERVO_ENABLED", False))
DOOR_SERVO_CHANNEL = int(getattr(device_config, "DOOR_SERVO_CHANNEL", 0))
DOOR_SERVO_CLOSED_ANGLE = int(getattr(device_config, "DOOR_SERVO_CLOSED_ANGLE", 90))
DOOR_SERVO_OPEN_ANGLE = int(getattr(device_config, "DOOR_SERVO_OPEN_ANGLE", 0))
DOOR_SERVO_OPEN_MS = int(getattr(device_config, "DOOR_SERVO_OPEN_MS", 3000))
STATUS_LEDS_ENABLED = bool(getattr(device_config, "STATUS_LEDS_ENABLED", True))
STATUS_LED_DRIVER = str(getattr(device_config, "STATUS_LED_DRIVER", "gpio"))
if DOOR_SERVO_ENABLED:
    # GPIO47/48 carry I2C for the servo board. Never drive them as LEDs.
    STATUS_LED_DRIVER = "pca9685"
FACE_BUTTON_ENABLED = bool(getattr(device_config, "FACE_BUTTON_ENABLED", True))
FACE_BUTTON_DEBOUNCE_MS = int(
    getattr(device_config, "FACE_BUTTON_DEBOUNCE_MS", 50)
)
FACE_RESULT_DISPLAY_SECONDS = int(
    getattr(device_config, "FACE_RESULT_DISPLAY_SECONDS", 5)
)
FACE_TFT_PREVIEW_FRAMES = int(
    getattr(device_config, "FACE_TFT_PREVIEW_FRAMES", 3)
)
FACE_TFT_PREVIEW_INTERVAL_MS = int(
    getattr(device_config, "FACE_TFT_PREVIEW_INTERVAL_MS", 80)
)
FACE_AUTO_SCAN_TIMEOUT_SECONDS = int(
    getattr(device_config, "FACE_AUTO_SCAN_TIMEOUT_SECONDS", 30)
)
FACE_AUTO_SCAN_RETRY_DELAY_MS = int(
    getattr(device_config, "FACE_AUTO_SCAN_RETRY_DELAY_MS", 300)
)
# Bound each live request on the LAN. Retries reuse the same event ID.
FACE_LIVE_REQUEST_MS = 5000
FACE_LIVE_WAIT_HINT_MS = 1500
FACE_PREVIEW_FAILURE_LIMIT = 3
CAMERA_RESET_BUTTON_ENABLED = bool(
    getattr(device_config, "CAMERA_RESET_BUTTON_ENABLED", True)
)
CAMERA_RESET_BUTTON_DEBOUNCE_MS = int(
    getattr(device_config, "CAMERA_RESET_BUTTON_DEBOUNCE_MS", 50)
)
DEVICE_HTTP_PORT = int(getattr(device_config, "DEVICE_HTTP_PORT", 8080))
DEVICE_WRITE_TIMEOUT_MS = int(
    getattr(device_config, "DEVICE_WRITE_TIMEOUT_MS", 5000)
)
PREVIEW_IDLE_TIMEOUT_MS = int(
    getattr(device_config, "PREVIEW_IDLE_TIMEOUT_MS", 35000)
)
DEVICE_KEEPALIVE_IDLE_MS = int(
    getattr(device_config, "DEVICE_KEEPALIVE_IDLE_MS", 10000)
)

MAX_HTTP_HEADER_BYTES = 8192
MAX_HTTP_RESPONSE_BYTES = 65536
MAX_DEVICE_REQUEST_HEADER_BYTES = 2048

_tft_display = None
_tft_display_failed = False
_tft_camera_frame_failed = False
_status_leds = None
_status_leds_failed = False
_door_lock = None
_door_lock_failed = False
_door_servo = None
_door_servo_failed = False
_active_device_workflow = None


def _try_claim_device_workflow(owner):
    """Serialize face and fingerprint use of the shared TFT/status LEDs."""
    global _active_device_workflow
    if _active_device_workflow is not None:
        return False
    _active_device_workflow = owner
    return True


def _release_device_workflow(owner):
    global _active_device_workflow
    if _active_device_workflow == owner:
        _active_device_workflow = None


def initialize_status_leds():
    """Initialize two ordinary LEDs without making attendance depend on them."""
    global _status_leds, _status_leds_failed
    if not STATUS_LEDS_ENABLED:
        return None
    if _status_leds_failed:
        return None
    if _status_leds is not None:
        return _status_leds
    try:
        leds = (
            PCA9685StatusLeds()
            if STATUS_LED_DRIVER.lower() == "pca9685"
            else AttendanceStatusLeds()
        )
        leds.off()
        _status_leds = leds
        if STATUS_LED_DRIVER.lower() == "pca9685":
            print("[LED] PCA9685 green=CH1 red=CH2 ready")
        else:
            print("[LED] Green=GPIO47 Red=GPIO48 ready")
        return leds
    except Exception as exc:
        _status_leds_failed = True
        print("[LED] Disabled after initialization error: {}".format(exc))
        return None


def _led_call(method_name):
    """Update status LEDs fail-open so a wiring fault cannot block attendance."""
    global _status_leds_failed
    leds = initialize_status_leds()
    if leds is None:
        return False
    try:
        getattr(leds, method_name)()
        return True
    except Exception as exc:
        _status_leds_failed = True
        print("[LED] Disabled after output error: {}".format(exc))
        return False


def initialize_door_lock():
    """Initialize the optional relay fail-secure; never guess an output GPIO."""
    global _door_lock, _door_lock_failed
    if _door_lock_failed:
        return None
    if _door_lock is not None:
        return _door_lock
    try:
        door_lock = DoorLock(
            enabled=DOOR_RELAY_ENABLED,
            active_high=DOOR_RELAY_ACTIVE_HIGH,
            unlock_ms=DOOR_UNLOCK_MS,
        )
        _door_lock = door_lock
        if door_lock.available:
            print("[DOOR] Relay ready; default state=LOCKED")
        else:
            print("[DOOR] Relay disabled; authorization display only")
        return door_lock
    except Exception as exc:
        _door_lock_failed = True
        print("[DOOR] Relay disabled after safe configuration error: {}".format(exc))
        return None


def initialize_door_servo():
    """Initialize the PCA9685 servo fail-open for attendance services."""
    global _door_servo, _door_servo_failed
    if _door_servo_failed or not DOOR_SERVO_ENABLED:
        return None
    if _door_servo is not None:
        return _door_servo
    try:
        servo = DoorServo(
            channel=DOOR_SERVO_CHANNEL,
            closed_angle=DOOR_SERVO_CLOSED_ANGLE,
            open_angle=DOOR_SERVO_OPEN_ANGLE,
            open_ms=DOOR_SERVO_OPEN_MS,
        )
        _door_servo = servo
        print(
            "[DOOR] PCA9685 servo ready; I2C SDA=GPIO47 SCL=GPIO48 channel={}".format(
                DOOR_SERVO_CHANNEL
            )
        )
        return servo
    except Exception as exc:
        _door_servo_failed = True
        print("[DOOR] Servo disabled after safe configuration error: {}".format(exc))
        return None


async def _open_door_servo_once():
    servo = initialize_door_servo()
    if servo is None or not servo.available:
        return False
    try:
        opened = await servo.open_once(asyncio)
        if opened:
            print("[DOOR] Servo opened; state=CLOSED_AFTER_PULSE")
        return opened
    except Exception as exc:
        print("[DOOR] Servo pulse failed; keeping attendance available: {}".format(exc))
        return False


def initialize_tft():
    """Initialize the optional TFT without making attendance depend on it."""
    global _tft_display, _tft_display_failed
    if not TFT_ENABLED or _tft_display_failed:
        return None
    if _tft_display is not None:
        return _tft_display
    try:
        display = ILI9341Display(
            rotation=TFT_ROTATION,
            camera_rotation_deg=CAMERA_ROTATION_DEG,
        )
        display.initialize()
        display.show_ready()
        _tft_display = display
        print(
            "[TFT] ILI9341 ready {}x{} rotation={} camera_rotation_deg={}".format(
                display.width, display.height, TFT_ROTATION, CAMERA_ROTATION_DEG
            )
        )
        return display
    except Exception as exc:
        _tft_display_failed = True
        print("[TFT] Disabled after initialization error: {}".format(exc))
        return None


def _tft_call(method_name, *args):
    """Call one display method fail-open so attendance remains available."""
    global _tft_display_failed, _tft_camera_frame_failed
    if method_name == "show_jpeg" and not TFT_SHOW_CAMERA_FRAME:
        return False
    display = initialize_tft()
    if display is None:
        return False
    try:
        getattr(display, method_name)(*args)
        if method_name == "show_jpeg":
            # Health reports the last frame. A bad JPEG must not lock out the next one.
            _tft_camera_frame_failed = False
        return True
    except Exception as exc:
        if method_name == "show_jpeg":
            _tft_camera_frame_failed = True
            print("[TFT] Skipped preview frame: {}".format(exc))
        else:
            _tft_display_failed = True
            print("[TFT] Disabled after render error: {}".format(exc))
        return False


def run_tft_smoke_test():
    """REPL helper: color cycle and text, without camera or attendance writes."""
    global _tft_display, _tft_display_failed, _tft_camera_frame_failed
    display = ILI9341Display(
        rotation=TFT_ROTATION,
        camera_rotation_deg=CAMERA_ROTATION_DEG,
    )
    result = display_smoke_test(display)
    _tft_display = display
    _tft_display_failed = False
    _tft_camera_frame_failed = False
    print("[RESULT] TFT_SMOKE=PASS")
    return result


async def _wait_for_ms(awaitable, timeout_ms):
    """Use MicroPython millisecond timeout with a CPython test fallback."""
    wait_for_ms = getattr(asyncio, "wait_for_ms", None)
    if wait_for_ms is not None:
        return await wait_for_ms(awaitable, timeout_ms)
    return await asyncio.wait_for(awaitable, timeout=timeout_ms / 1000)


def _ticks_ms():
    ticks_ms = getattr(time, "ticks_ms", None)
    if ticks_ms is not None:
        return ticks_ms()
    return int(time.monotonic() * 1000)


def _elapsed_ms(start):
    ticks_diff = getattr(time, "ticks_diff", None)
    now = _ticks_ms()
    if ticks_diff is not None:
        return ticks_diff(now, start)
    return now - start


class RecognitionRejected(Exception):
    """A structured FastAPI rejection such as NO_FACE or NOT_RECOGNIZED."""

    def __init__(
        self, status_code, code, message, employee=None, confidence=None
    ):
        self.status_code = status_code
        self.code = code
        self.message = message
        self.employee = employee
        self.confidence = confidence
        super().__init__("HTTP {} {}: {}".format(status_code, code, message))


class CameraSessionCancelled(Exception):
    """The local RESET button invalidated the current camera UI session."""


def new_uuid4():
    """Create an RFC 4122 UUID v4 using the board's random source."""
    raw = bytearray(os.urandom(16))
    raw[6] = (raw[6] & 0x0F) | 0x40
    raw[8] = (raw[8] & 0x3F) | 0x80
    hexadecimal = "".join("{:02x}".format(value) for value in raw)
    return "{}-{}-{}-{}-{}".format(
        hexadecimal[0:8],
        hexadecimal[8:12],
        hexadecimal[12:16],
        hexadecimal[16:20],
        hexadecimal[20:32],
    )


def _new_fingerprint_mqtt_client():
    mqtt_host = MQTT_HOST
    if not mqtt_host or mqtt_host == "YOUR_PC_IP":
        if not SERVER_URL:
            raise ValueError("MQTT_HOST is missing from secrets.py")
        # Stage 7 secrets already contain the current FastAPI LAN host. The
        # MVP runs Mosquitto on that same machine, so older secrets files can
        # upgrade to Stage 8 without exposing or rewriting Wi-Fi credentials.
        mqtt_host = parse_http_url(SERVER_URL)[0]
    return DeviceMqttClient(
        device_id=DEVICE_ID,
        host=mqtt_host,
        port=MQTT_PORT,
        username=MQTT_USERNAME,
        password=MQTT_PASSWORD,
        keepalive=MQTT_KEEPALIVE_SECONDS,
    )


async def _sleep_ms_async(milliseconds):
    sleep_ms = getattr(asyncio, "sleep_ms", None)
    if sleep_ms is not None:
        await sleep_ms(milliseconds)
    else:
        await asyncio.sleep(milliseconds / 1000)


async def _wait_for_finger_release_async(sensor, timeout_ms=10000):
    started = _ticks_ms()
    while _elapsed_ms(started) < timeout_ms:
        try:
            if sensor.get_image() == STATUS_NO_FINGER:
                return True
        except AS608Error as exc:
            await _recover_fingerprint_sensor(sensor, exc)
            return False
        await _sleep_ms_async(100)
    return False


async def _block_next_scan_until_finger_removed(sensor):
    """Observe a quick release. AS608Sensor keeps the latch for longer holds."""
    return await _wait_for_finger_release_async(sensor, timeout_ms=300)


async def _reset_fingerprint_result_ui(sensor=None):
    """Observe removal during the display interval without adding another wait."""
    started = _ticks_ms()
    display_ms = FINGERPRINT_RESULT_DISPLAY_SECONDS * 1000
    if sensor is not None:
        await _wait_for_finger_release_async(sensor, timeout_ms=display_ms)
    remaining = display_ms - _elapsed_ms(started)
    if remaining > 0:
        await _sleep_ms_async(remaining)
    _led_call("off")
    _tft_call("show_ready")
    print("[READY] Fingerprint result cleared; both LEDs off")


async def _capture_enrollment_sample_async(sensor, slot, timeout_ms=30000):
    started = _ticks_ms()
    while _elapsed_ms(started) < timeout_ms:
        status = sensor.get_image()
        if status == STATUS_NO_FINGER:
            await _sleep_ms_async(100)
            continue
        sensor.image_to_template(slot)
        return
    raise AS608TimeoutError("Timed out waiting for enrollment scan")


async def _enroll_fingerprint_async(sensor, finger_id, timeout_ms=30000):
    """Enroll without blocking heartbeat/button tasks while waiting for a finger."""
    finger_id = sensor.require_free_slot(finger_id)
    _tft_call("show_message", "FINGERPRINT", "PLACE FINGER - SAMPLE 1")
    await _capture_enrollment_sample_async(sensor, 1, timeout_ms)
    _tft_call("show_message", "FINGERPRINT", "REMOVE FINGER")
    if not await _wait_for_finger_release_async(sensor, timeout_ms):
        raise AS608TimeoutError("Timed out waiting for finger removal")
    _tft_call("show_message", "FINGERPRINT", "PLACE SAME FINGER")
    await _capture_enrollment_sample_async(sensor, 2, timeout_ms)
    sensor.create_model()
    sensor.store_model(finger_id)
    print("[AS608] MQTT enrollment completed finger_id={}".format(finger_id))
    return finger_id


async def _recover_fingerprint_sensor(sensor, error):
    """Recover a transient AS608 UART timeout without stopping other services."""
    print("[AS608] Scan error; recovering sensor: {}".format(error))
    _led_call("error")
    _tft_call("show_error", "FINGERPRINT", "SENSOR RETRY")
    await _sleep_ms_async(300)
    try:
        sensor.initialize(boot_delay_ms=0)
        _led_call("off")
        _tft_call("show_message", "FINGERPRINT", "PLACE ENROLLED FINGER")
        print("[AS608] Sensor recovered")
    except Exception as recovery_error:
        print("[AS608] Recovery failed; retrying: {}".format(recovery_error))
        # Do not leave the red indicator latched when the sensor is temporarily unavailable.
        _led_call("off")
        _tft_call("show_ready")
    await _sleep_ms_async(300)


async def _connect_fingerprint_mqtt_with_retry(mqtt, wifi):
    """Keep fingerprint offline without blocking camera/button services."""
    retry_seconds = 2
    while True:
        try:
            await wifi.ensure_connected()
            await mqtt.connect_async(timeout_ms=3000)
            return
        except Exception as exc:
            print(
                "[MQTT] Broker unavailable; retry in {}s: {}".format(
                    retry_seconds,
                    exc,
                )
            )
            await asyncio.sleep(retry_seconds)
            retry_seconds = min(retry_seconds * 2, 30)


async def _connect_wifi_with_retry(wifi):
    """Keep the firmware alive while the hotspot is unavailable."""
    retry_seconds = 2
    while True:
        try:
            if not wifi.is_connected():
                _tft_call("show_connection_status", "CHECKING CONNECTION")
            return await wifi.connect()
        except Exception as exc:
            _tft_call("show_connection_status", "DISCONNECTED")
            print(
                "[WIFI] Connection failed; retry in {}s: {}".format(
                    retry_seconds,
                    exc,
                )
            )
            await asyncio.sleep(retry_seconds)
            retry_seconds = min(retry_seconds * 2, 30)


async def _server_health_ok(host, port):
    """Check that FastAPI responds, with bounded nonblocking network waits."""
    writer = None
    try:
        reader, writer = await _wait_for_ms(asyncio.open_connection(host, port), 2000)
        writer.write(
            (
                "GET /api/v1/health HTTP/1.0\r\n"
                "Host: {}\r\n"
                "Connection: close\r\n\r\n"
            ).format(host).encode()
        )
        await _wait_for_ms(writer.drain(), 2000)
        status_line = await _wait_for_ms(reader.readline(), 2000)
        return b" 200 " in status_line
    except asyncio.CancelledError:
        raise
    except Exception:
        return False
    finally:
        if writer is not None:
            try:
                writer.close()
            except Exception:
                pass


async def _connection_status_loop(wifi, mqtt):
    """Keep the TFT footer aligned with Wi-Fi, MQTT, and FastAPI health."""
    host, port, _path = parse_http_url(SERVER_URL)
    last_status = None
    checks = 0
    while True:
        if not wifi.is_connected() or (mqtt is not None and not mqtt.is_connected()):
            status = "CHECKING CONNECTION" if checks == 0 else "DISCONNECTED"
        else:
            status = (
                "CONNECTED" if await _server_health_ok(host, port)
                else "DISCONNECTED"
            )
        if status != last_status:
            _tft_call("show_connection_status", status)
            last_status = status
            print("[CONNECTION] {}".format(status))
        checks += 1
        await asyncio.sleep(5)


async def _publish_fingerprint_match(sensor, mqtt, wifi, match):
    event_id = new_uuid4()
    correlation_id = new_uuid4()
    finger_id = match["finger_id"]
    print(
        "[STAGE9] finger_id={} confidence={} access_event_id={}".format(
            finger_id,
            match["confidence"],
            event_id,
        )
    )
    _led_call("processing")
    _tft_call("show_message", "FINGERPRINT", "VERIFYING FINGERPRINT")
    await wifi.ensure_connected()
    await mqtt.publish_fingerprint_access_event(
        finger_id,
        event_id,
        correlation_id,
        _ticks_ms(),
    )
    response = await mqtt.wait_for_response(
        event_id,
        timeout_seconds=FINGERPRINT_RESPONSE_TIMEOUT_SECONDS,
    )
    status_value = response.get("status")
    result = response.get("result") or {}
    print(
        "[RESULT] STAGE9_ACCESS={} finger_id={} employee={} decision={} message={}".format(
            status_value,
            finger_id,
            result.get("employee_id", "unknown"),
            result.get("access_result", "none"),
            response.get("message", ""),
        )
    )
    if status_value == "COMPLETED" and result.get("access_result") == "GRANTED":
        door_lock = initialize_door_lock()
        if door_lock is not None and door_lock.available:
            result["execution_status"] = "UNLOCKING"
            _led_call("success")
            _tft_call("show_access_result", result)
            await door_lock.unlock_once()
            result["execution_status"] = "LOCKED_AFTER_PULSE"
            print("[DOOR] Unlock pulse completed; state=LOCKED")
        else:
            servo = initialize_door_servo()
            if servo is None or not servo.available:
                result["execution_status"] = "AUTHORIZED_PENDING_ACTUATOR"
                _led_call("success")
                _tft_call("show_access_result", result)
            else:
                # Show the employee while the door is open; do not wait for
                # the closing delay before updating the TFT.
                try:
                    servo.open()
                    result["execution_status"] = "UNLOCKING"
                    _led_call("success")
                    _tft_call("show_access_result", result)
                    await _sleep_ms_async(servo.open_ms)
                finally:
                    try:
                        servo.close()
                    except OSError as exc:
                        result["execution_status"] = "SERVO_CLOSE_FAILED"
                        print("[DOOR] Check door manually: {}".format(exc))
                        _led_call("error")
                        _tft_call("show_error", "SERVO CLOSE FAILED", "CHECK DOOR")
                    else:
                        result["execution_status"] = "SERVO_CLOSED_AFTER_PULSE"
                        print("[DOOR] Servo pulse completed; close command sent")
    elif status_value == "COMPLETED" and result.get("access_result") == "DENIED":
        _led_call("error")
        _tft_call("show_access_result", result)
    else:
        _led_call("error")
        _tft_call(
            "show_error",
            response.get("error_code", status_value or "ERROR"),
            response.get("message", "TRY AGAIN"),
        )
    await _reset_fingerprint_result_ui(sensor)
    return response


async def fingerprint_access_once_async(sensor=None, mqtt=None, wifi=None):
    """Wait for one matched finger and request one backend access decision."""
    if not 1 <= FINGERPRINT_RESULT_DISPLAY_SECONDS <= 15:
        raise ValueError(
            "FINGERPRINT_RESULT_DISPLAY_SECONDS must be between 1 and 15"
        )
    initialize_tft()
    initialize_status_leds()
    wifi = wifi or WiFiManager(
        WIFI_SSID,
        WIFI_PASSWORD,
        timeout_seconds=WIFI_TIMEOUT_SECONDS,
    )
    sensor = sensor or AS608Sensor()
    mqtt = mqtt or _new_fingerprint_mqtt_client()
    poll_task = None
    try:
        await wifi.connect()
        sensor.initialize()
        await _connect_fingerprint_mqtt_with_retry(mqtt, wifi)
        poll_task = asyncio.create_task(mqtt.poll_forever(wifi))
        print("[STAGE9] Place one enrolled finger on AS608 for door access")
        _tft_call("show_message", "FINGERPRINT", "PLACE ENROLLED FINGER")
        while True:
            if not _try_claim_device_workflow("fingerprint-scan"):
                await _sleep_ms_async(50)
                continue
            try:
                try:
                    match = sensor.scan_once()
                except AS608Error as exc:
                    await _recover_fingerprint_sensor(sensor, exc)
                    continue
            finally:
                _release_device_workflow("fingerprint-scan")
            if match is None:
                await _sleep_ms_async(120)
                continue
            while not _try_claim_device_workflow("fingerprint"):
                await _sleep_ms_async(50)
            finger_seen = False
            try:
                finger_seen = True
                if not match["matched"]:
                    print("[STAGE9] Fingerprint not enrolled in AS608")
                    _led_call("error")
                    _tft_call("show_error", "NOT ENROLLED", "TRY ANOTHER FINGER")
                    await _reset_fingerprint_result_ui(sensor)
                    continue
                return await _publish_fingerprint_match(sensor, mqtt, wifi, match)
            finally:
                _release_device_workflow("fingerprint")
                if finger_seen:
                    await _block_next_scan_until_finger_removed(sensor)
    finally:
        if poll_task is not None:
            poll_task.cancel()
        mqtt.disconnect()
        gc.collect()


async def fingerprint_access_loop_async(sensor=None, mqtt=None, wifi=None):
    """Continuously request idempotent access decisions for matched fingers."""
    if not 1 <= FINGERPRINT_RESULT_DISPLAY_SECONDS <= 15:
        raise ValueError(
            "FINGERPRINT_RESULT_DISPLAY_SECONDS must be between 1 and 15"
        )
    initialize_tft()
    initialize_status_leds()
    wifi = wifi or WiFiManager(
        WIFI_SSID,
        WIFI_PASSWORD,
        timeout_seconds=WIFI_TIMEOUT_SECONDS,
    )
    sensor = sensor or AS608Sensor()
    mqtt = mqtt or _new_fingerprint_mqtt_client()
    poll_task = None
    try:
        await wifi.connect()
        await _connect_fingerprint_mqtt_with_retry(mqtt, wifi)
        poll_task = asyncio.create_task(mqtt.poll_forever(wifi))
        # Keep the device heartbeat and face service alive while a disconnected
        # AS608 is being repaired; retry sensor initialization in the background.
        while True:
            if not _try_claim_device_workflow("fingerprint-scan"):
                await _sleep_ms_async(100)
                continue
            try:
                sensor.initialize()
                break
            except Exception as exc:
                print("[AS608] Sensor unavailable; retry in 5s: {}".format(exc))
            finally:
                _release_device_workflow("fingerprint-scan")
            await asyncio.sleep(5)
        print("[STAGE9] AS608 door-access loop ready")
        _tft_call("show_message", "FINGERPRINT", "PLACE ENROLLED FINGER")
        while True:
            if not _try_claim_device_workflow("fingerprint-scan"):
                await _sleep_ms_async(50)
                continue
            retry_sensor = False
            try:
                match = sensor.scan_once()
            except AS608Error as exc:
                print("[AS608] Scan failed, pausing sensor: {}".format(exc))
                retry_sensor = True
            finally:
                _release_device_workflow("fingerprint-scan")
            if retry_sensor:
                # Keep GPIO39 usable between retries on a disconnected reader.
                await asyncio.sleep(2)
                if _try_claim_device_workflow("fingerprint-scan"):
                    try:
                        sensor.initialize(boot_delay_ms=0)
                    except Exception as exc:
                        print("[AS608] Retry failed: {}".format(exc))
                    finally:
                        _release_device_workflow("fingerprint-scan")
                await _sleep_ms_async(300)
                continue
            if match is None:
                await _sleep_ms_async(120)
                continue
            while not _try_claim_device_workflow("fingerprint"):
                await _sleep_ms_async(50)
            try:
                if not match["matched"]:
                    print("[STAGE9] Fingerprint not enrolled in AS608")
                    _led_call("error")
                    _tft_call("show_error", "NOT ENROLLED", "TRY ANOTHER FINGER")
                    await _reset_fingerprint_result_ui(sensor)
                    continue
                try:
                    await _publish_fingerprint_match(sensor, mqtt, wifi, match)
                except Exception as exc:
                    print("[STAGE9] Access request failed: {}".format(exc))
                    _led_call("error")
                    _tft_call("show_error", "FINGERPRINT ERROR", str(exc))
                    await _reset_fingerprint_result_ui(sensor)
            finally:
                _release_device_workflow("fingerprint")
            await _sleep_ms_async(120)
    finally:
        if poll_task is not None:
            poll_task.cancel()
        mqtt.disconnect()
        gc.collect()


def enroll_fingerprint(finger_id):
    """REPL helper: enroll locally before binding the ID through FastAPI."""
    sensor = AS608Sensor()
    sensor.initialize()
    return sensor.enroll(finger_id)


def run_fingerprint_once():
    """REPL helper for one real AS608 -> MQTT -> door-access test."""
    return asyncio.run(fingerprint_access_once_async())


def run_fingerprint_loop():
    """Run fingerprint access scanning until reset or Ctrl+C."""
    try:
        return asyncio.run(fingerprint_access_loop_async())
    except KeyboardInterrupt:
        print("[STAGE9] Fingerprint access loop stopped")
        return None


def parse_http_url(url):
    """Parse the local plain-HTTP endpoint used by the ESP32."""
    prefix = "http://"
    if not url.startswith(prefix):
        raise ValueError("Stage 7 SERVER_URL must start with http://")

    remainder = url[len(prefix):]
    slash_index = remainder.find("/")
    if slash_index < 0:
        authority = remainder
        path = "/"
    else:
        authority = remainder[:slash_index]
        path = remainder[slash_index:]

    if not authority:
        raise ValueError("SERVER_URL has no host")
    if ":" in authority:
        host, port_text = authority.rsplit(":", 1)
        port = int(port_text)
    else:
        host = authority
        port = 80
    if not host or not 1 <= port <= 65535:
        raise ValueError("SERVER_URL host or port is invalid")
    if path.split("?", 1)[0] != "/api/v1/faces/recognize":
        raise ValueError("SERVER_URL must target /api/v1/faces/recognize")
    return host, port, path


def build_multipart(frame, device_id, event_id, correlation_id):
    """Return multipart head/tail while leaving the JPEG frame un-copied."""
    boundary = "----mpy-stage7-{}".format(event_id.replace("-", ""))
    multipart_head = (
        "--{0}\r\n"
        'Content-Disposition: form-data; name="device_id"\r\n\r\n'
        "{1}\r\n"
        "--{0}\r\n"
        'Content-Disposition: form-data; name="event_id"\r\n\r\n'
        "{2}\r\n"
        "--{0}\r\n"
        'Content-Disposition: form-data; name="correlation_id"\r\n\r\n'
        "{3}\r\n"
        "--{0}\r\n"
        'Content-Disposition: form-data; name="file"; filename="capture.jpg"\r\n'
        "Content-Type: image/jpeg\r\n\r\n"
    ).format(boundary, device_id, event_id, correlation_id).encode()
    multipart_tail = "\r\n--{}--\r\n".format(boundary).encode()
    content_length = len(multipart_head) + len(frame) + len(multipart_tail)
    return boundary, multipart_head, multipart_tail, content_length


def _send_all(sock, data):
    view = memoryview(data)
    sent_total = 0
    while sent_total < len(view):
        sent = sock.send(view[sent_total:])
        if sent is None or sent <= 0:
            raise OSError("Socket closed while sending HTTP request")
        sent_total += sent


def _read_http_response(sock):
    received = bytearray()
    separator = b"\r\n\r\n"
    while separator not in received:
        chunk = sock.recv(512)
        if not chunk:
            raise OSError("Server closed before HTTP headers were complete")
        received.extend(chunk)
        if len(received) > MAX_HTTP_HEADER_BYTES:
            raise OSError("HTTP response headers are too large")

    raw_headers, body = bytes(received).split(separator, 1)
    header_lines = raw_headers.split(b"\r\n")
    status_parts = header_lines[0].split(b" ", 2)
    if len(status_parts) < 2:
        raise OSError("Invalid HTTP status line")
    status_code = int(status_parts[1])

    headers = {}
    for line in header_lines[1:]:
        if b":" in line:
            name, value = line.split(b":", 1)
            headers[name.strip().lower()] = value.strip()

    content_length_value = headers.get(b"content-length")
    if content_length_value is not None:
        expected_length = int(content_length_value)
        if expected_length > MAX_HTTP_RESPONSE_BYTES:
            raise OSError("HTTP response body is too large")
        body_buffer = bytearray(body)
        while len(body_buffer) < expected_length:
            chunk = sock.recv(min(1024, expected_length - len(body_buffer)))
            if not chunk:
                raise OSError("Server closed before HTTP body was complete")
            body_buffer.extend(chunk)
        body = bytes(body_buffer[:expected_length])
    elif len(body) > MAX_HTTP_RESPONSE_BYTES:
        raise OSError("HTTP response body is too large")

    if not body:
        raise OSError("FastAPI returned an empty HTTP body")
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception as exc:
        raise OSError("FastAPI returned invalid JSON: {}".format(exc))
    return status_code, payload


def post_recognition(frame, device_id, event_id, correlation_id, server_url):
    """Stream one JPEG multipart request and return the successful data object."""
    host, port, path = parse_http_url(server_url)
    boundary, multipart_head, multipart_tail, content_length = build_multipart(
        frame, device_id, event_id, correlation_id
    )
    request_head = (
        "POST {} HTTP/1.1\r\n"
        "Host: {}:{}\r\n"
        "Accept: application/json\r\n"
        "X-Face-Scan-Region: center\r\n"
        "Content-Type: multipart/form-data; boundary={}\r\n"
        "Content-Length: {}\r\n"
        "Connection: close\r\n\r\n"
    ).format(path, host, port, boundary, content_length).encode()

    address = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)[0][-1]
    sock = socket.socket()
    try:
        sock.settimeout(HTTP_TIMEOUT_SECONDS)
        sock.connect(address)
        _send_all(sock, request_head)
        _send_all(sock, multipart_head)
        _send_all(sock, frame)
        _send_all(sock, multipart_tail)
        status_code, payload = _read_http_response(sock)
    finally:
        sock.close()

    if 200 <= status_code < 300 and payload.get("success") is True:
        return payload.get("data")

    error = payload.get("error") or {}
    raise RecognitionRejected(
        status_code,
        error.get("code", "HTTP_ERROR"),
        error.get("message", "FastAPI rejected the image"),
        employee=error.get("employee"),
        confidence=error.get("confidence"),
    )


async def _read_async_http_response(reader):
    """Read headers and any buffered JSON together, within bounded memory."""
    received = bytearray()
    while True:
        chunk = await reader.read(512)
        if not chunk:
            raise OSError("Incomplete HTTP headers")
        received.extend(chunk)
        end = received.find(b"\r\n\r\n")
        if end >= 0:
            if end + 4 > MAX_HTTP_HEADER_BYTES:
                raise OSError("HTTP response headers are too large")
            break
        if len(received) >= MAX_HTTP_HEADER_BYTES:
            raise OSError("HTTP response headers are too large")
    lines = bytes(received[:end]).split(b"\r\n")
    status_parts = lines[0].split(b" ", 2)
    if len(lines[0]) > 256 or len(status_parts) < 2 or not lines[0].startswith(b"HTTP/"):
        raise OSError("Invalid HTTP status line")
    status_code = int(status_parts[1])
    content_length = None
    for line in lines[1:]:
        if line.lower().startswith(b"content-length:"):
            if content_length is not None:
                raise OSError("Duplicate HTTP Content-Length")
            content_length = int(line.split(b":", 1)[1].strip())
    if content_length is None or not 0 < content_length <= MAX_HTTP_RESPONSE_BYTES:
        raise OSError("FastAPI returned invalid Content-Length")
    body = received[end + 4:]
    if len(body) > content_length:
        raise OSError("Unexpected data after HTTP body")
    while len(body) < content_length:
        part = await reader.read(min(1024, content_length - len(body)))
        if not part:
            raise OSError("Server closed before HTTP body was complete")
        body.extend(part)
    try:
        return status_code, json.loads(body.decode("utf-8"))
    except Exception as exc:
        raise OSError("FastAPI returned invalid JSON: {}".format(exc))


async def post_recognition_async(frame, device_id, event_id, correlation_id, server_url):
    """Upload a copied JPEG cooperatively so TFT frames continue rendering."""
    host, port, path = parse_http_url(server_url)
    boundary, multipart_head, multipart_tail, content_length = build_multipart(
        frame, device_id, event_id, correlation_id
    )
    request_head = (
        "POST {} HTTP/1.1\r\n"
        "Host: {}:{}\r\n"
        "Accept: application/json\r\n"
        "X-Face-Scan-Region: center\r\n"
        "Content-Type: multipart/form-data; boundary={}\r\n"
        "Content-Length: {}\r\n"
        "Connection: close\r\n\r\n"
    ).format(path, host, port, boundary, content_length).encode()
    reader = None
    writer = None
    try:
        reader, writer = await asyncio.open_connection(host, port)
        # Batch the small headers and trailer with JPEG writes. Drain at
        # most one 16 KiB slice at a time on boards with a small TCP buffer.
        writer.write(request_head + multipart_head)
        view = memoryview(frame)
        for offset in range(0, len(view), 16384):
            writer.write(view[offset:offset + 16384])
            if offset + 16384 < len(view):
                await writer.drain()
        writer.write(multipart_tail)
        await writer.drain()
        status_code, payload = await _read_async_http_response(reader)
    finally:
        if writer is not None:
            await _close_device_writer(writer)
    if 200 <= status_code < 300 and payload.get("success") is True:
        return payload.get("data")
    error = payload.get("error") or {}
    raise RecognitionRejected(
        status_code,
        error.get("code", "HTTP_ERROR"),
        error.get("message", "FastAPI rejected the image"),
        employee=error.get("employee"),
        confidence=error.get("confidence"),
    )


async def _upload_face(wifi, frame, event_id, correlation_id, check_reset=None, timeout_ms=None):
    """Retry transport errors with the same event, preserving a healthy Wi-Fi link."""
    request_ms = HTTP_TIMEOUT_SECONDS * 1000
    if timeout_ms is not None:
        request_ms = min(request_ms, timeout_ms)
    for attempt in range(HTTP_RETRY_COUNT + 1):
        try:
            if check_reset is not None:
                check_reset()
            await wifi.ensure_connected()
            if check_reset is not None:
                check_reset()
            return await _wait_for_ms(
                post_recognition_async(frame, DEVICE_ID, event_id, correlation_id, SERVER_URL),
                request_ms,
            )
        except (OSError, asyncio.TimeoutError) as exc:
            if attempt >= HTTP_RETRY_COUNT:
                raise
            print("[FACE] Transport retry {}: {}".format(attempt + 1, exc))
            await _sleep_ms_async(150 * (attempt + 1))


async def _recognize_with_resources(
    camera, wifi, show_prompt=True, quiet_rejections=(), session_state=None
):
    """Release the native frame before waiting for HTTP, including web/MQTT scans."""
    generation = session_state["ui_generation"] if session_state is not None else None

    def check_reset():
        if session_state is not None and session_state["ui_generation"] != generation:
            raise CameraSessionCancelled("Camera reset during recognition")

    _led_call("processing")
    if show_prompt:
        _tft_call("show_message", "FACE CAMERA", "LOOK AT CAMERA")

    async def copy_frame(frame, size):
        check_reset()
        if _tft_call("show_jpeg", frame, False):
            _tft_call("show_recognizing_overlay")
        else:
            _tft_call("show_message", "FACE CAMERA", "RECOGNIZING")
        return bytes(frame)

    try:
        frame = await camera.process_frame(copy_frame, capture_mode=CAPTURE_MODE_RECOGNITION)
        check_reset()
        if session_state is None:
            result = await _upload_face(wifi, frame, new_uuid4(), new_uuid4())
        else:
            # Only cancel the upload on GPIO2. Keep the web/MQTT handler alive
            # to return CAMERA_RESET and release the shared camera workflow.
            task = asyncio.create_task(
                _upload_face(wifi, frame, new_uuid4(), new_uuid4(), check_reset)
            )
            session_state["single_upload"] = task
            try:
                result = await task
            except asyncio.CancelledError:
                check_reset()
                raise
            finally:
                session_state["single_upload"] = None
        check_reset()
    except RecognitionRejected as exc:
        check_reset()
        if exc.code in quiet_rejections:
            _led_call("off")
        else:
            _led_call("error")
            _tft_call("show_error", exc.code, exc.message)
        raise
    except CameraSessionCancelled:
        raise
    except Exception as exc:
        check_reset()
        _led_call("error")
        _tft_call("show_error", "CAMERA ERROR", str(exc))
        raise
    employee = result.get("employee") or {}
    print(
        "[RESULT] STAGE7_HTTP=PASS employee={} action={} confidence={}".format(
            employee.get("full_name", employee.get("id", "unknown")),
            result.get("attendance_action"),
            result.get("confidence"),
        )
    )
    _led_call("success")
    _tft_call("show_attendance_result", result, "FACE")
    return result


async def recognize_once_async():
    """Connect, capture once and send one idempotent recognition event."""
    if not SERVER_URL:
        raise ValueError("SERVER_URL is missing from secrets.py")

    initialize_tft()
    wifi = WiFiManager(
        WIFI_SSID,
        WIFI_PASSWORD,
        timeout_seconds=WIFI_TIMEOUT_SECONDS,
    )
    camera = CameraHandler()
    try:
        await wifi.connect()
        camera.initialize()
        return await _recognize_with_resources(camera, wifi)
    finally:
        camera.deinitialize()
        gc.collect()


def build_device_http_head(status_code, content_type, content_length):
    """Build a no-cache CORS response for the local preview page."""
    reasons = {
        200: "OK",
        204: "No Content",
        400: "Bad Request",
        404: "Not Found",
        405: "Method Not Allowed",
        409: "Conflict",
        422: "Unprocessable Content",
        500: "Internal Server Error",
        502: "Bad Gateway",
        503: "Service Unavailable",
    }
    reason = reasons.get(status_code, "Error")
    return (
        "HTTP/1.1 {} {}\r\n"
        "Content-Type: {}\r\n"
        "Content-Length: {}\r\n"
        "Access-Control-Allow-Origin: *\r\n"
        "Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
        "Access-Control-Allow-Headers: Content-Type\r\n"
        "Cache-Control: no-store, max-age=0\r\n"
        "Connection: keep-alive\r\n"
        "Keep-Alive: timeout=10, max=64\r\n\r\n"
    ).format(status_code, reason, content_type, content_length).encode()


async def _send_device_response(writer, status_code, content_type, body):
    writer.write(build_device_http_head(status_code, content_type, len(body)))
    if body:
        writer.write(body)
    await _wait_for_ms(writer.drain(), DEVICE_WRITE_TIMEOUT_MS)


async def _send_device_json(writer, status_code, payload):
    body = json.dumps(payload).encode("utf-8")
    await _send_device_response(writer, status_code, "application/json; charset=utf-8", body)


async def _read_device_request(reader):
    request_line = await reader.readline()
    if not request_line:
        raise ValueError("Empty HTTP request")
    total_header_bytes = len(request_line)
    parts = request_line.decode("utf-8").strip().split()
    if len(parts) != 3:
        raise ValueError("Invalid HTTP request line")

    while True:
        line = await reader.readline()
        if not line or line == b"\r\n":
            break
        total_header_bytes += len(line)
        if total_header_bytes > MAX_DEVICE_REQUEST_HEADER_BYTES:
            raise ValueError("HTTP request headers are too large")
    return parts[0].upper(), parts[1].split("?", 1)[0]


async def _close_device_writer(writer):
    try:
        writer.close()
        wait_closed = getattr(writer, "wait_closed", None)
        if wait_closed is not None:
            await wait_closed()
    except Exception:
        pass


async def _cool_down_device(camera, wifi, session_state):
    """Stop the sensor clock and restore balanced Wi-Fi power management."""
    session_state["preview_active"] = False
    try:
        await camera.shutdown()
    finally:
        wifi.set_low_latency(False)


def _claim_camera_operation(session_state):
    """Atomically claim the cooperative camera workflow without blocking tasks."""
    if session_state["operation_busy"] or session_state["reset_requested"]:
        return False
    if not _try_claim_device_workflow("camera"):
        return False
    session_state["operation_busy"] = True
    session_state["ui_generation"] += 1
    return True


def _release_camera_operation(session_state):
    session_state["operation_busy"] = False
    _release_device_workflow("camera")


async def _return_to_ready_after_delay(session_state, ui_generation):
    """Keep the result visible briefly, then clearly signal camera idle."""
    await asyncio.sleep(FACE_RESULT_DISPLAY_SECONDS)
    if (
        session_state["ui_generation"] != ui_generation
        or session_state["operation_busy"]
        or _active_device_workflow in ("fingerprint", "fingerprint-enroll")
    ):
        return
    _led_call("off")
    _tft_call("show_ready")
    print("[READY] Camera idle; press GPIO39 button for the next face scan")


def _schedule_ready_reset(session_state):
    previous_task = session_state.get("ready_task")
    if previous_task is not None:
        previous_task.cancel()
    session_state["ready_task"] = asyncio.create_task(
        _return_to_ready_after_delay(
            session_state,
            session_state["ui_generation"],
        )
    )


async def _reset_camera_and_ui(camera, wifi, session_state):
    """Force local camera/UI idle without pretending to undo attendance."""
    global _tft_camera_frame_failed
    session_state["reset_requested"] = True
    session_state["ui_generation"] += 1
    upload = session_state.get("single_upload")
    if upload is not None:
        upload.cancel()
    ready_task = session_state.get("ready_task")
    if ready_task is not None:
        ready_task.cancel()
        session_state["ready_task"] = None
    if _active_device_workflow in (None, "camera"):
        _led_call("off")
        _tft_call("show_message", "RESET CAMERA", "PLEASE WAIT")
    print("[RESET] Camera/UI reset requested on GPIO2")
    try:
        await camera.shutdown()
    except Exception as exc:
        print("[RESET] Camera shutdown error: {}".format(exc))
    finally:
        _tft_camera_frame_failed = False
        session_state["preview_active"] = False
        session_state["tft_preview_active"] = False
        wifi.set_low_latency(False)
        if _active_device_workflow in (None, "camera"):
            _led_call("off")
            _tft_call("show_ready")
        session_state["reset_requested"] = False
    print("[RESET] Camera idle and UI ready")


async def _show_face_preview(
    camera, session_state, ui_generation, start_screen=True, frame_count=None,
    frame_sink=None,
):
    """Draw a VGA frame and optionally share that exact JPEG with the uploader."""
    if not TFT_ENABLED or not TFT_SHOW_CAMERA_FRAME:
        return False

    if start_screen:
        _tft_call("start_camera_preview")
        _tft_call("show_camera_overlay")
    # Paint the viewfinder before powering the sensor, so the button gives
    # visible feedback immediately even if OV5640 initialization takes time.
    await camera.prepare(CAPTURE_MODE_TFT_PREVIEW)
    displayed = False
    frames = FACE_TFT_PREVIEW_FRAMES if frame_count is None else frame_count

    async def copy_frame(frame, size):
        # Return the sole native buffer BEFORE JPEG decode and SPI transfer.
        # The sensor can then expose the next frame while the TFT draws.
        return bytes(frame)

    try:
        for frame_index in range(frames):
            if session_state["ui_generation"] != ui_generation:
                raise CameraSessionCancelled("Camera reset during TFT preview")
            frame_started_ms = _ticks_ms()
            jpeg = await camera.process_frame(
                copy_frame,
                capture_mode=CAPTURE_MODE_TFT_PREVIEW,
            )
            if session_state["ui_generation"] != ui_generation:
                raise CameraSessionCancelled("Camera reset during TFT preview")
            if not _tft_call("show_jpeg", jpeg, False):
                break
            if frame_sink is not None:
                frame_sink["frame"] = jpeg
            jpeg = None
            _tft_call("draw_scan_region")
            displayed = True
            if start_screen and (frame_index == 0 or frame_index + 1 == frames):
                print(
                    "[TFT] Live preview frame {}/{} render_ms={}".format(
                        frame_index + 1,
                        frames,
                        _elapsed_ms(frame_started_ms),
                    )
                )
            if session_state["ui_generation"] != ui_generation:
                raise CameraSessionCancelled("Camera reset during TFT preview")
            if frame_index + 1 < frames:
                await _sleep_ms_async(FACE_TFT_PREVIEW_INTERVAL_MS)
    finally:
        # Reclaim preview allocations once at the end instead of stalling after
        # every individual frame across the 8 MB PSRAM heap.
        if frame_count != 1:
            gc.collect()
    return displayed


async def tft_camera_preview_test_async():
    """Show the real camera on TFT without contacting attendance services."""
    initialize_tft()
    camera = CameraHandler()
    session_state = {"ui_generation": 0}
    try:
        displayed = await _show_face_preview(camera, session_state, 0)
        print(
            "[RESULT] TFT_LIVE_PREVIEW={}".format(
                "PASS" if displayed else "FAIL"
            )
        )
        return displayed
    finally:
        await camera.shutdown()


def run_tft_camera_preview_test():
    """Synchronous REPL helper for a safe local camera/TFT test."""
    return asyncio.run(tft_camera_preview_test_async())


async def _run_face_recognition_session(camera, wifi, session_state):
    """Take one requested shot. The captured VGA JPEG is also the TFT image."""
    session_state["preview_active"] = False
    session_state["tft_preview_active"] = False
    generation = session_state["ui_generation"]
    wifi.set_low_latency(True)
    try:
        _tft_call("start_camera_preview")
        _tft_call("show_camera_overlay")
        await camera.prepare(CAPTURE_MODE_RECOGNITION)
        if session_state["ui_generation"] != generation:
            raise CameraSessionCancelled("Camera reset before recognition")
        return await _recognize_with_resources(
            camera, wifi, show_prompt=False, session_state=session_state
        )
    finally:
        await _cool_down_device(camera, wifi, session_state)


async def _run_face_watch_session(camera, wifi, session_state):
    """Preview until one known face is recorded or the scan times out."""
    if not TFT_ENABLED or not TFT_SHOW_CAMERA_FRAME:
        return await _run_face_recognition_session(camera, wifi, session_state)

    ui_generation = session_state["ui_generation"]
    started_ms = _ticks_ms()
    preview_started = False
    upload = None
    upload_state = None
    last_attempt_ms = None

    def show_completed_identity(error):
        if not (
            isinstance(error, RecognitionRejected)
            and error.code in ("ATTENDANCE_ALREADY_COMPLETED", "DUPLICATE_ATTENDANCE")
        ):
            return None
        employee = error.employee if isinstance(error.employee, dict) else {}
        name = employee.get("full_name") or employee.get("employee_code") or "ATTENDANCE"
        label = "DONE TODAY" if error.code == "ATTENDANCE_ALREADY_COMPLETED" else "ALREADY SCANNED"
        _led_call("off")
        _tft_call("show_message", name, label)
        print("[FACE] Recognized {} but attendance is {}".format(name, error.code))
        return {
            "employee": employee,
            "attendance_action": None,
            "attendance_status": error.code,
            "confidence": error.confidence,
        }

    async def upload_snapshot(frame, outcome):
        try:
            outcome["result"] = await _upload_face(
                wifi, frame, outcome["event_id"], outcome["correlation_id"], check_reset,
                timeout_ms=FACE_LIVE_REQUEST_MS,
            )
        except Exception as exc:
            outcome["error"] = exc
        finally:
            outcome["done"] = True

    def check_reset():
        if session_state["ui_generation"] != ui_generation:
            raise CameraSessionCancelled("Camera reset during face watch")

    def server_error(message):
        # The server might have committed before its reply was lost.
        _led_call("error")
        _tft_call("show_error", "SERVER TIMEOUT", "CHECK WEB")
        return RecognitionRejected(504, "SERVER_TIMEOUT", message)

    wifi.set_low_latency(True)
    deadline_ms = FACE_AUTO_SCAN_TIMEOUT_SECONDS * 1000
    preview_failures = 0
    try:
        while True:
            check_reset()
            # A request admitted before the deadline can finish afterwards.
            # Consume it before starting another blocking capture/render.
            if upload_state is not None and upload_state["done"]:
                error = upload_state.get("error")
                result = upload_state.get("result")
                upload = None
                upload_state = None
                print("[FACE] reply_ms={} total_ms={} status={}".format(
                    _elapsed_ms(last_attempt_ms), _elapsed_ms(started_ms),
                    "OK" if error is None else getattr(error, "code", "ERROR"),
                ))
                if error is None:
                    if not isinstance(result, dict):
                        raise ValueError("Missing attendance result")
                    _led_call("success")
                    _tft_call("show_attendance_result", result, "FACE")
                    return result
                completed = show_completed_identity(error)
                if completed is not None:
                    return completed
                if isinstance(error, (asyncio.TimeoutError, OSError)):
                    raise server_error(str(error) or "Missing server reply")
                if not isinstance(error, RecognitionRejected):
                    raise error
                if error.code not in ("NO_FACE", "NOT_RECOGNIZED"):
                    _led_call("error")
                    _tft_call("show_error", error.code, error.message)
                    raise error
                _tft_call(
                    "show_face_waiting_overlay",
                    "NO FACE" if error.code == "NO_FACE" else "UNKNOWN FACE",
                )
            if _elapsed_ms(started_ms) >= deadline_ms:
                if upload_state is None:
                    break
                raise server_error("Missing server reply")
            if (upload_state is not None and not upload_state.get("hint")
                    and _elapsed_ms(last_attempt_ms) >= FACE_LIVE_WAIT_HINT_MS):
                upload_state["hint"] = True
                _tft_call("show_face_waiting_overlay", "WAITING SERVER")
            if preview_failures >= FACE_PREVIEW_FAILURE_LIMIT:
                # Stop retrying the display for this scan only. The pending
                # request may already have recorded attendance on the server.
                if upload_state is not None:
                    await _sleep_ms_async(15)
                    continue
                # A TFT decoder fault must not disable attendance.
                await camera.prepare(CAPTURE_MODE_RECOGNITION)
                check_reset()
                return await _recognize_with_resources(camera, wifi, session_state=session_state)

            ready = upload_state is None and (
                last_attempt_ms is None or _elapsed_ms(last_attempt_ms) >= FACE_AUTO_SCAN_RETRY_DELAY_MS
            )
            preview_frame = {} if ready else None
            session_state["tft_preview_active"] = True
            try:
                display_ok = await _show_face_preview(
                    camera, session_state, ui_generation, start_screen=not preview_started,
                    frame_count=1, frame_sink=preview_frame,
                )
            finally:
                session_state["tft_preview_active"] = False
            check_reset()
            preview_started = True
            if not display_ok:
                preview_failures += 1
                # Yield to HTTP and GPIO2 before fetching a fresh camera buffer.
                await _sleep_ms_async(18)
                continue
            preview_failures = 0
            if ready and _elapsed_ms(started_ms) < deadline_ms:
                frame = preview_frame.pop("frame", None)
                if frame is None:
                    raise ValueError("Missing VGA preview frame")
                upload_state = {
                    "done": False, "event_id": new_uuid4(), "correlation_id": new_uuid4(),
                }
                last_attempt_ms = _ticks_ms()
                print("[FACE] upload_ms={} jpeg_bytes={}".format(
                    _elapsed_ms(started_ms), len(frame)
                ))
                upload = asyncio.create_task(upload_snapshot(frame, upload_state))
                frame = None
            # Keep TCP progressing between blocking JPEG/SPI calls. End this
            # window as soon as the reply arrives or GPIO2 cancels the scan.
            if upload_state is not None:
                for _ in range(12 if ready else 5):
                    if upload_state["done"]:
                        break
                    await _sleep_ms_async(9)
                    check_reset()
            else:
                await _sleep_ms_async(18)

        _led_call("error")
        _tft_call("show_error", "SCAN TIMEOUT", "TRY AGAIN")
        raise RecognitionRejected(
            408, "SCAN_TIMEOUT", "No registered face found during the scan"
        )
    finally:
        if upload is not None and upload_state is not None and not upload_state["done"]:
            upload.cancel()
            try:
                await upload
            except asyncio.CancelledError:
                pass
        session_state["tft_preview_active"] = False
        await _cool_down_device(camera, wifi, session_state)


async def _mqtt_command_loop(
    mqtt,
    sensor,
    camera,
    wifi,
    session_state,
):
    """Execute deduplicated Stage 10 commands using the shared hardware."""
    print("[STAGE10] MQTT command loop ready")
    while True:
        command = mqtt.next_command()
        if command is None:
            await _sleep_ms_async(50)
            continue
        action = command.get("action")
        try:
            mqtt.publish_command_response(
                command,
                "ACCEPTED",
                message="Device accepted command",
            )
            if action == "CAPTURE_FACE":
                while not _claim_camera_operation(session_state):
                    await _sleep_ms_async(100)
                try:
                    try:
                        result = await _run_face_recognition_session(
                            camera,
                            wifi,
                            session_state,
                        )
                        command_result = {
                            "recognition_result": "ATTENDANCE_RECORDED",
                            "employee": result.get("employee"),
                            "attendance_action": result.get("attendance_action"),
                            "confidence": result.get("confidence"),
                        }
                    except RecognitionRejected as exc:
                        command_result = {
                            "recognition_result": "REJECTED",
                            "code": exc.code,
                            "message": exc.message,
                        }
                    mqtt.publish_command_response(
                        command,
                        "COMPLETED",
                        result=command_result,
                        message="Face capture command completed",
                    )
                finally:
                    _release_camera_operation(session_state)
                    _schedule_ready_reset(session_state)
                continue

            if action == "ENROLL_FINGERPRINT":
                if sensor is None:
                    raise RuntimeError("Fingerprint sensor is unavailable")
                finger_id = int((command.get("payload") or {}).get("finger_id"))
                while not _try_claim_device_workflow("fingerprint-enroll"):
                    await _sleep_ms_async(100)
                try:
                    _led_call("processing")
                    enrolled_id = await _enroll_fingerprint_async(sensor, finger_id)
                    _led_call("success")
                    _tft_call(
                        "show_message",
                        "FINGERPRINT SAVED",
                        "ID {} - BIND ON SERVER".format(enrolled_id),
                    )
                    mqtt.publish_command_response(
                        command,
                        "COMPLETED",
                        result={"finger_id": enrolled_id},
                        message="Fingerprint enrollment completed",
                    )
                    await _reset_fingerprint_result_ui(sensor)
                finally:
                    _release_device_workflow("fingerprint-enroll")
                continue

            mqtt.publish_command_response(
                command,
                "REJECTED",
                error_code="COMMAND_NOT_SUPPORTED",
                message="Device does not support this command",
            )
        except Exception as exc:
            print("[STAGE10] Command {} failed: {}".format(action, exc))
            cancelled = isinstance(exc, CameraSessionCancelled)
            show_error = not cancelled and _active_device_workflow is None
            if show_error:
                _led_call("error")
                _tft_call("show_error", "COMMAND FAILED", str(exc))
            try:
                mqtt.publish_command_response(
                    command,
                    "FAILED",
                    error_code="CAMERA_RESET" if cancelled else "COMMAND_EXECUTION_FAILED",
                    message=str(exc),
                )
            except Exception as response_error:
                print("[STAGE10] Response publish failed: {}".format(response_error))
            if show_error:
                generation = session_state["ui_generation"]
                await _sleep_ms_async(FINGERPRINT_RESULT_DISPLAY_SECONDS * 1000)
                if generation == session_state["ui_generation"] and _active_device_workflow is None:
                    _led_call("off")
                    _tft_call("show_ready")


async def _face_button_loop(button, camera, wifi, session_state):
    """Debounce each press, run once, then require release before rearming."""
    poll_ms = 20
    print("[BUTTON] Face scan ready on GPIO39")
    while True:
        if not button.consume_press():
            await _sleep_ms_async(poll_ms)
            continue

        await _sleep_ms_async(FACE_BUTTON_DEBOUNCE_MS)

        if _claim_camera_operation(session_state):
            print("[BUTTON] Face scan requested")
            try:
                await _run_face_watch_session(camera, wifi, session_state)
            except CameraSessionCancelled as exc:
                print("[BUTTON] {}".format(exc))
            except RecognitionRejected as exc:
                print("[BUTTON] Recognition rejected {}: {}".format(exc.code, exc.message))
            except Exception as exc:
                _led_call("error")
                _tft_call("show_error", "BUTTON SCAN ERROR", str(exc))
                print("[BUTTON] Face scan failed: {}".format(exc))
            finally:
                _release_camera_operation(session_state)
                _schedule_ready_reset(session_state)
        else:
            print("[BUTTON] Press ignored while camera is busy")

        # Holding the button must never create repeated attendance attempts.
        while button.is_pressed():
            await _sleep_ms_async(poll_ms)
        await _sleep_ms_async(FACE_BUTTON_DEBOUNCE_MS)
        button.clear_press_latch()


async def _camera_reset_button_loop(button, camera, wifi, session_state):
    """Latch GPIO2 during blocking TFT/camera work, then force safe idle."""
    poll_ms = 20
    print("[BUTTON] Camera reset ready on GPIO2")
    while True:
        if not button.consume_press():
            await _sleep_ms_async(poll_ms)
            continue

        await _sleep_ms_async(CAMERA_RESET_BUTTON_DEBOUNCE_MS)
        await _reset_camera_and_ui(camera, wifi, session_state)

        while button.is_pressed():
            await _sleep_ms_async(poll_ms)
        await _sleep_ms_async(CAMERA_RESET_BUTTON_DEBOUNCE_MS)
        button.clear_press_latch()


async def _preview_power_guard(camera, wifi, session_state):
    """Cool down even if a browser closes without sending preview-stop."""
    while True:
        await asyncio.sleep(1)
        if session_state["preview_active"] and _elapsed_ms(
            session_state["last_preview_ms"]
        ) >= PREVIEW_IDLE_TIMEOUT_MS:
            if _claim_camera_operation(session_state):
                try:
                    print("[POWER] Preview idle timeout; cooling down camera")
                    await _cool_down_device(camera, wifi, session_state)
                finally:
                    _release_camera_operation(session_state)


async def _handle_device_request(method, path, writer, camera, wifi, session_state):
    """Serve one snapshot or one recognition request from the operator page."""
    response_started = False
    try:
        if method == "OPTIONS":
            response_started = True
            await _send_device_response(writer, 204, "text/plain", b"")
            return

        if method == "GET" and path in ("/", "/health"):
            response_started = True
            await _send_device_json(
                writer,
                200,
                {
                    "success": True,
                    "data": {
                        "device_id": DEVICE_ID,
                        "camera": "OV5640",
                        "mode": "snapshot",
                        "camera_active": camera.is_active(),
                        "camera_clock_stopped": camera.is_clock_stopped(),
                        "preview_active": session_state["preview_active"],
                        "tft_preview_active": session_state["tft_preview_active"],
                        "tft_ready": _tft_display is not None and not _tft_display_failed,
                        "tft_camera_frame_ready": (
                            TFT_ENABLED
                            and TFT_SHOW_CAMERA_FRAME
                            and not _tft_camera_frame_failed
                        ),
                        "camera_rotation_deg": CAMERA_ROTATION_DEG,
                        "operation_busy": session_state["operation_busy"],
                        "reset_requested": session_state["reset_requested"],
                        "ip": wifi.wlan.ifconfig()[0],
                    },
                    "error": None,
                },
            )
            return

        if method == "POST" and path == "/preview/start":
            if not _claim_camera_operation(session_state):
                response_started = True
                await _send_device_json(
                    writer,
                    409,
                    {
                        "success": False,
                        "data": None,
                        "error": {"code": "CAMERA_BUSY", "message": "Camera is busy"},
                    },
                )
                return
            _tft_call("show_message", "FACE CAMERA", "STARTING PREVIEW")
            wifi.set_low_latency(True)
            try:
                await camera.prepare(CAPTURE_MODE_PREVIEW)
            except Exception:
                await _cool_down_device(camera, wifi, session_state)
                raise
            finally:
                _release_camera_operation(session_state)
            session_state["preview_active"] = True
            session_state["last_preview_ms"] = _ticks_ms()
            response_started = True
            await _send_device_json(
                writer,
                200,
                {
                    "success": True,
                    "data": {"preview_active": True, "frame_size": "VGA"},
                    "error": None,
                },
            )
            return

        if method == "POST" and path == "/preview/stop":
            if not _claim_camera_operation(session_state):
                response_started = True
                await _send_device_json(
                    writer,
                    409,
                    {
                        "success": False,
                        "data": None,
                        "error": {"code": "CAMERA_BUSY", "message": "Camera is busy"},
                    },
                )
                return
            try:
                await _cool_down_device(camera, wifi, session_state)
            finally:
                _release_camera_operation(session_state)
            _tft_call("show_ready")
            response_started = True
            await _send_device_json(
                writer,
                200,
                {
                    "success": True,
                    "data": {"preview_active": False, "camera_active": False},
                    "error": None,
                },
            )
            return

        if method == "GET" and path == "/snapshot":
            if not _claim_camera_operation(session_state):
                response_started = True
                await _send_device_json(
                    writer,
                    409,
                    {
                        "success": False,
                        "data": None,
                        "error": {"code": "CAMERA_BUSY", "message": "Camera is busy"},
                    },
                )
                return
            keep_camera_active = session_state["preview_active"]
            wifi.set_low_latency(True)
            session_state["last_preview_ms"] = _ticks_ms()

            async def send_snapshot(frame, size):
                nonlocal response_started
                _tft_call("show_jpeg", frame)
                response_started = True
                writer.write(build_device_http_head(200, "image/jpeg", size))
                writer.write(frame)
                await _wait_for_ms(writer.drain(), DEVICE_WRITE_TIMEOUT_MS)

            try:
                # A snapshot must also work immediately after boot, before an
                # operator has explicitly started a preview session.
                await camera.prepare(CAPTURE_MODE_PREVIEW)
                await camera.process_frame(
                    send_snapshot,
                    capture_mode=CAPTURE_MODE_PREVIEW,
                )
            finally:
                try:
                    if not keep_camera_active:
                        await _cool_down_device(camera, wifi, session_state)
                finally:
                    _release_camera_operation(session_state)
            return

        if method == "POST" and path == "/recognize":
            if not _claim_camera_operation(session_state):
                response_started = True
                await _send_device_json(
                    writer,
                    409,
                    {
                        "success": False,
                        "data": None,
                        "error": {"code": "CAMERA_BUSY", "message": "Camera is busy"},
                    },
                )
                return
            try:
                result = await _run_face_recognition_session(
                    camera,
                    wifi,
                    session_state,
                )
            finally:
                _release_camera_operation(session_state)
                _schedule_ready_reset(session_state)
            response_started = True
            await _send_device_json(
                writer,
                200,
                {"success": True, "data": result, "error": None},
            )
            return

        response_started = True
        await _send_device_json(
            writer,
            404,
            {
                "success": False,
                "data": None,
                "error": {"code": "NOT_FOUND", "message": "Unknown device route"},
            },
        )
    except CameraSessionCancelled as exc:
        if not response_started:
            await _send_device_json(
                writer,
                409,
                {
                    "success": False,
                    "data": None,
                    "error": {"code": "CAMERA_RESET", "message": str(exc)},
                },
            )
    except RecognitionRejected as exc:
        if not response_started:
            await _send_device_json(
                writer,
                exc.status_code,
                {
                    "success": False,
                    "data": None,
                    "error": {"code": exc.code, "message": exc.message},
                },
            )
    except ValueError as exc:
        if not response_started:
            await _send_device_json(
                writer,
                400,
                {
                    "success": False,
                    "data": None,
                    "error": {"code": "BAD_REQUEST", "message": str(exc)},
                },
            )
    except OSError as exc:
        print("[DEVICE_HTTP] transport error: {}".format(exc))
        if not response_started:
            await _send_device_json(
                writer,
                502,
                {
                    "success": False,
                    "data": None,
                    "error": {"code": "UPSTREAM_ERROR", "message": str(exc)},
                },
            )
    except Exception as exc:
        print("[DEVICE_HTTP] unexpected error: {}".format(exc))
        if not response_started:
            await _send_device_json(
                writer,
                500,
                {
                    "success": False,
                    "data": None,
                    "error": {"code": "DEVICE_ERROR", "message": str(exc)},
                },
            )


async def _handle_device_connection(reader, writer, camera, wifi, session_state):
    """Reuse one TCP connection for bounded independent JPEG requests."""
    try:
        for _request_number in range(64):
            try:
                method, path = await _wait_for_ms(
                    _read_device_request(reader),
                    DEVICE_KEEPALIVE_IDLE_MS,
                )
            except Exception:
                break
            await _handle_device_request(
                method,
                path,
                writer,
                camera,
                wifi,
                session_state,
            )
    finally:
        await _close_device_writer(writer)


async def device_server_async(wifi=None, mqtt=None, fingerprint_sensor=None):
    """Run the local snapshot/control server without storing camera images."""
    if not SERVER_URL:
        raise ValueError("SERVER_URL is missing from secrets.py")
    if not 1 <= DEVICE_HTTP_PORT <= 65535:
        raise ValueError("DEVICE_HTTP_PORT must be between 1 and 65535")
    if not 1000 <= DEVICE_WRITE_TIMEOUT_MS <= 30000:
        raise ValueError("DEVICE_WRITE_TIMEOUT_MS must be between 1000 and 30000")
    if not 10000 <= PREVIEW_IDLE_TIMEOUT_MS <= 120000:
        raise ValueError("PREVIEW_IDLE_TIMEOUT_MS must be between 10000 and 120000")
    if not 1000 <= DEVICE_KEEPALIVE_IDLE_MS <= 30000:
        raise ValueError("DEVICE_KEEPALIVE_IDLE_MS must be between 1000 and 30000")
    if not 20 <= FACE_BUTTON_DEBOUNCE_MS <= 500:
        raise ValueError("FACE_BUTTON_DEBOUNCE_MS must be between 20 and 500")
    if not 1 <= FACE_RESULT_DISPLAY_SECONDS <= 15:
        raise ValueError("FACE_RESULT_DISPLAY_SECONDS must be between 1 and 15")
    if not 1 <= FACE_TFT_PREVIEW_FRAMES <= 20:
        raise ValueError("FACE_TFT_PREVIEW_FRAMES must be between 1 and 20")
    if not 0 <= FACE_TFT_PREVIEW_INTERVAL_MS <= 500:
        raise ValueError("FACE_TFT_PREVIEW_INTERVAL_MS must be between 0 and 500")
    if not 10 <= FACE_AUTO_SCAN_TIMEOUT_SECONDS <= 120:
        raise ValueError("FACE_AUTO_SCAN_TIMEOUT_SECONDS must be between 10 and 120")
    if not 0 <= FACE_AUTO_SCAN_RETRY_DELAY_MS <= 2000:
        raise ValueError("FACE_AUTO_SCAN_RETRY_DELAY_MS must be between 0 and 2000")
    if not 20 <= CAMERA_RESET_BUTTON_DEBOUNCE_MS <= 500:
        raise ValueError(
            "CAMERA_RESET_BUTTON_DEBOUNCE_MS must be between 20 and 500"
        )
    if CAMERA_ROTATION_DEG not in (0, 90, 180, 270):
        raise ValueError("CAMERA_ROTATION_DEG must be 0, 90, 180, or 270")

    initialize_tft()
    wifi = wifi or WiFiManager(
        WIFI_SSID,
        WIFI_PASSWORD,
        timeout_seconds=WIFI_TIMEOUT_SECONDS,
    )
    camera = CameraHandler()
    server = None
    guard_task = None
    button_task = None
    reset_button_task = None
    command_task = None
    session_state = {
        "preview_active": False,
        "tft_preview_active": False,
        "last_preview_ms": _ticks_ms(),
        "operation_busy": False,
        "ui_generation": 0,
        "single_upload": None,
        "ready_task": None,
        "reset_requested": False,
    }
    try:
        ip_address = await _connect_wifi_with_retry(wifi)

        async def client_connected(reader, writer):
            await _handle_device_connection(
                reader,
                writer,
                camera,
                wifi,
                session_state,
            )

        server = await asyncio.start_server(
            client_connected, "0.0.0.0", DEVICE_HTTP_PORT
        )
        print(
            "[DEVICE_HTTP] Ready at http://{}:{} device_id={}".format(
                ip_address, DEVICE_HTTP_PORT, DEVICE_ID
            )
        )
        guard_task = asyncio.create_task(
            _preview_power_guard(camera, wifi, session_state)
        )
        if mqtt is not None:
            command_task = asyncio.create_task(
                _mqtt_command_loop(
                    mqtt,
                    fingerprint_sensor,
                    camera,
                    wifi,
                    session_state,
                )
            )
        if FACE_BUTTON_ENABLED:
            try:
                button = FaceScanButton()
                button_task = asyncio.create_task(
                    _face_button_loop(button, camera, wifi, session_state)
                )
            except Exception as exc:
                print("[BUTTON] Disabled after initialization error: {}".format(exc))
        if CAMERA_RESET_BUTTON_ENABLED:
            try:
                reset_button = CameraResetButton()
                reset_button_task = asyncio.create_task(
                    _camera_reset_button_loop(
                        reset_button,
                        camera,
                        wifi,
                        session_state,
                    )
                )
            except Exception as exc:
                print("[RESET] Disabled after initialization error: {}".format(exc))
        while True:
            await asyncio.sleep(3600)
    finally:
        if guard_task is not None:
            guard_task.cancel()
        if button_task is not None:
            button_task.cancel()
        if reset_button_task is not None:
            reset_button_task.cancel()
        if command_task is not None:
            command_task.cancel()
        ready_task = session_state.get("ready_task")
        if ready_task is not None:
            ready_task.cancel()
        if server is not None:
            server.close()
            wait_closed = getattr(server, "wait_closed", None)
            if wait_closed is not None:
                await wait_closed()
        await camera.shutdown()
        wifi.set_low_latency(False)
        gc.collect()


def run_device_server():
    """Start the local preview server until reset or Ctrl+C."""
    try:
        return asyncio.run(device_server_async())
    except KeyboardInterrupt:
        print("[DEVICE_HTTP] Stopped")
        return None


async def configured_services_async():
    """Run the explicitly enabled face-attendance and fingerprint-access services."""
    initialize_status_leds()
    initialize_tft()
    _tft_call("show_connection_status", "CHECKING CONNECTION")
    shared_wifi = WiFiManager(
        WIFI_SSID,
        WIFI_PASSWORD,
        timeout_seconds=WIFI_TIMEOUT_SECONDS,
    )
    await _connect_wifi_with_retry(shared_wifi)
    shared_mqtt = None
    shared_sensor = None
    if AUTO_START_DEVICE_SERVER or AUTO_START_FINGERPRINT_ACCESS:
        shared_mqtt = _new_fingerprint_mqtt_client()
    if AUTO_START_FINGERPRINT_ACCESS:
        shared_sensor = AS608Sensor()
    tasks = []
    if AUTO_START_DEVICE_SERVER:
        tasks.append(
            device_server_async(
                wifi=shared_wifi,
                mqtt=shared_mqtt,
                fingerprint_sensor=shared_sensor,
            )
        )
    if AUTO_START_FINGERPRINT_ACCESS:
        tasks.append(
            fingerprint_access_loop_async(
                sensor=shared_sensor,
                mqtt=shared_mqtt,
                wifi=shared_wifi,
            )
        )
    elif shared_mqtt is not None:
        tasks.append(shared_mqtt.poll_forever(shared_wifi))
    if not tasks:
        return None
    tasks.append(_connection_status_loop(shared_wifi, shared_mqtt))
    return await asyncio.gather(*tasks)


def run_configured_services():
    try:
        return asyncio.run(configured_services_async())
    except KeyboardInterrupt:
        print("[DEVICE] Configured services stopped")
        return None


def run_once():
    """Synchronous REPL entry point for one real hardware recognition test."""
    try:
        return asyncio.run(recognize_once_async())
    except RecognitionRejected as exc:
        print(
            "[RESULT] STAGE7_HTTP=REJECTED status={} code={} message={}".format(
                exc.status_code, exc.code, exc.message
            )
        )
        return {
            "success": False,
            "status": exc.status_code,
            "code": exc.code,
            "message": exc.message,
        }
    except Exception as exc:
        print("[FAIL] {}: {}".format(type(exc).__name__, exc))
        try:
            sys.print_exception(exc)
        except AttributeError:
            pass
        raise


def main():
    """Boot entry point; device services run only when explicitly enabled."""
    initialize_status_leds()
    initialize_tft()
    # Establish a deterministic closed-door position on every boot. This also
    # prevents a servo from remaining at its last angle after a reset.
    initialize_door_servo()
    if AUTO_RECOGNIZE_ON_BOOT:
        return run_once()
    if AUTO_START_DEVICE_SERVER or AUTO_START_FINGERPRINT_ACCESS:
        return run_configured_services()
    print(
        "[READY] Use run_once(), run_device_server(), run_fingerprint_once(), "
        "run_fingerprint_loop(), or run_tft_smoke_test()"
    )
    return None


if __name__ == "__main__":
    main()
