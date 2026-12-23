"""AS608 UART packet driver used by fingerprint door access.

Only template IDs and match confidence leave the sensor.  Raw fingerprint
images/templates are never copied to the ESP32 filesystem or backend.
"""

import struct
import time

from hardware_config import (
    AS608_BAUDRATE,
    AS608_ESP_RX_PIN,
    AS608_ESP_TX_PIN,
    AS608_UART_ID,
)


START_CODE = 0xEF01
DEFAULT_ADDRESS = 0xFFFFFFFF
PACKET_COMMAND = 0x01
PACKET_ACK = 0x07

COMMAND_GET_IMAGE = 0x01
COMMAND_IMAGE_TO_TEMPLATE = 0x02
COMMAND_CREATE_MODEL = 0x05
COMMAND_STORE_MODEL = 0x06
COMMAND_SEARCH = 0x04
COMMAND_DELETE_MODEL = 0x0C
COMMAND_SET_SYSTEM_PARAMETERS = 0x0E
COMMAND_READ_SYSTEM_PARAMETERS = 0x0F
COMMAND_VERIFY_PASSWORD = 0x13
COMMAND_HIGH_SPEED_SEARCH = 0x1B
COMMAND_TEMPLATE_COUNT = 0x1D
COMMAND_READ_TEMPLATE_INDEX = 0x1F

STATUS_OK = 0x00
STATUS_PACKET_ERROR = 0x01
STATUS_NO_FINGER = 0x02
STATUS_IMAGE_FAIL = 0x03
STATUS_IMAGE_MESSY = 0x06
STATUS_FEATURE_FAIL = 0x07
STATUS_NOT_MATCHED = 0x08
STATUS_NOT_FOUND = 0x09
STATUS_ENROLL_MISMATCH = 0x0A
STATUS_BAD_LOCATION = 0x0B
STATUS_DB_RANGE_FAIL = 0x0C
STATUS_FLASH_ERROR = 0x18
STATUS_INVALID_IMAGE = 0x15
STATUS_PASSWORD_FAILED = 0x13

STATUS_MESSAGES = {
    STATUS_PACKET_ERROR: "sensor packet receive error",
    STATUS_NO_FINGER: "no finger detected",
    STATUS_IMAGE_FAIL: "fingerprint image capture failed",
    STATUS_IMAGE_MESSY: "fingerprint image is too messy",
    STATUS_FEATURE_FAIL: "fingerprint features could not be extracted",
    STATUS_NOT_MATCHED: "fingerprint samples did not match",
    STATUS_NOT_FOUND: "fingerprint template was not found",
    STATUS_ENROLL_MISMATCH: "the two enrollment scans did not match",
    STATUS_BAD_LOCATION: "fingerprint template location is invalid",
    STATUS_DB_RANGE_FAIL: "fingerprint template range is invalid",
    STATUS_PASSWORD_FAILED: "AS608 password verification failed",
    STATUS_INVALID_IMAGE: "fingerprint image is invalid",
    STATUS_FLASH_ERROR: "AS608 flash write failed",
}


def _ticks_ms():
    ticks_ms = getattr(time, "ticks_ms", None)
    if ticks_ms is not None:
        return ticks_ms()
    return int(time.monotonic() * 1000)


def _ticks_diff(now, before):
    ticks_diff = getattr(time, "ticks_diff", None)
    if ticks_diff is not None:
        return ticks_diff(now, before)
    return now - before


def _sleep_ms(milliseconds):
    sleep_ms = getattr(time, "sleep_ms", None)
    if sleep_ms is not None:
        sleep_ms(milliseconds)
    else:
        time.sleep(milliseconds / 1000)


def _u16(high, low):
    return (int(high) << 8) | int(low)


def build_command_packet(payload, address=DEFAULT_ADDRESS):
    """Build one AS608 command packet including its 16-bit checksum."""
    data = bytes(payload)
    if not data:
        raise ValueError("AS608 command payload must not be empty")
    if not 0 <= int(address) <= 0xFFFFFFFF:
        raise ValueError("AS608 address must fit in 32 bits")
    length = len(data) + 2
    header = struct.pack(">HIBH", START_CODE, int(address), PACKET_COMMAND, length)
    checksum = PACKET_COMMAND + (length >> 8) + (length & 0xFF) + sum(data)
    return header + data + struct.pack(">H", checksum & 0xFFFF)


class AS608Error(RuntimeError):
    """Base AS608 error."""


class AS608ProtocolError(AS608Error):
    """UART data did not form a valid AS608 acknowledgement packet."""


class AS608TimeoutError(AS608ProtocolError):
    """The sensor did not return a complete packet before the deadline."""


class AS608CommandError(AS608Error):
    """The AS608 returned a non-success confirmation code."""

    def __init__(self, status, operation):
        self.status = int(status)
        self.operation = operation
        message = STATUS_MESSAGES.get(self.status, "AS608 command failed")
        super().__init__("{}: {} (0x{:02X})".format(operation, message, self.status))


class AS608Sensor:
    """Small, allocation-conscious AS608 driver for MicroPython ``machine.UART``."""

    def __init__(
        self,
        uart=None,
        *,
        address=DEFAULT_ADDRESS,
        password=0,
        timeout_ms=1500,
        capacity=1000,
    ):
        if not 100 <= int(timeout_ms) <= 10000:
            raise ValueError("AS608 timeout_ms must be between 100 and 10000")
        if not 1 <= int(capacity) <= 1000:
            raise ValueError("AS608 capacity must be between 1 and 1000")
        if not 0 <= int(password) <= 0xFFFFFFFF:
            raise ValueError("AS608 password must fit in 32 bits")
        self.address = int(address)
        self.password = int(password)
        self.timeout_ms = int(timeout_ms)
        self.capacity = int(capacity)
        self.template_count = None
        self.templates = []
        self._awaiting_removal = False
        self.security_level = None
        self.packet_length_code = None
        self.uart = uart if uart is not None else self._create_uart()

    @staticmethod
    def _create_uart():
        try:
            from machine import Pin, UART
        except ImportError as exc:
            raise AS608Error("machine.UART is only available on the ESP32") from exc
        return UART(
            AS608_UART_ID,
            baudrate=AS608_BAUDRATE,
            bits=8,
            parity=None,
            stop=1,
            rx=Pin(AS608_ESP_RX_PIN),
            tx=Pin(AS608_ESP_TX_PIN),
            timeout=100,
            timeout_char=20,
        )

    def _flush_input(self, started):
        any_method = getattr(self.uart, "any", None)
        if any_method is None:
            return
        # Continuous noise or a stuck UART must not hang the shared event loop.
        while True:
            waiting = int(any_method() or 0)
            if not waiting:
                return
            if _ticks_diff(_ticks_ms(), started) >= self.timeout_ms:
                raise AS608TimeoutError("AS608 UART input did not become idle")
            if not self.uart.read(min(waiting, 64)):
                raise AS608ProtocolError("AS608 UART input could not be drained")

    def _read_exact(self, length, started):
        result = bytearray()
        while len(result) < length:
            chunk = self.uart.read(length - len(result))
            if _ticks_diff(_ticks_ms(), started) >= self.timeout_ms:
                raise AS608TimeoutError(
                    "AS608 response timed out after {} of {} bytes".format(
                        len(result), length
                    )
                )
            if chunk:
                result.extend(chunk)
            else:
                _sleep_ms(5)
        return bytes(result)

    def _read_ack(self, started):
        header = self._read_exact(9, started)
        start_code, address, packet_type, length = struct.unpack(">HIBH", header)
        if start_code != START_CODE:
            raise AS608ProtocolError("AS608 response has an invalid start code")
        if address != self.address:
            raise AS608ProtocolError("AS608 response address does not match")
        if packet_type != PACKET_ACK:
            raise AS608ProtocolError("AS608 response is not an ACK packet")
        if length < 3 or length > 1024:
            raise AS608ProtocolError("AS608 response length is invalid")
        payload = self._read_exact(length - 2, started)
        received_checksum = struct.unpack(">H", self._read_exact(2, started))[0]
        calculated_checksum = (
            packet_type
            + (length >> 8)
            + (length & 0xFF)
            + sum(payload)
        ) & 0xFFFF
        if received_checksum != calculated_checksum:
            raise AS608ProtocolError("AS608 response checksum is invalid")
        if not payload:
            raise AS608ProtocolError("AS608 response payload is empty")
        return payload

    def _command(self, payload):
        packet = build_command_packet(payload, self.address)
        started = _ticks_ms()
        try:
            self._flush_input(started)
            written = self.uart.write(packet)
            if written is not None and written != len(packet):
                raise AS608ProtocolError("AS608 command packet was only partially written")
            return self._read_ack(started)
        except OSError as exc:
            # Let the access loop recover without restarting camera and MQTT.
            raise AS608ProtocolError("AS608 UART I/O failed: {}".format(exc))

    @staticmethod
    def _require_ok(reply, operation, allowed=()):
        status = reply[0]
        if status == STATUS_OK or status in allowed:
            return status
        raise AS608CommandError(status, operation)

    def initialize(self, boot_delay_ms=300):
        """Verify UART/password and read the sensor capacity/count."""
        if boot_delay_ms:
            _sleep_ms(int(boot_delay_ms))
        password_bytes = struct.pack(">I", self.password)
        reply = self._command(bytes((COMMAND_VERIFY_PASSWORD,)) + password_bytes)
        self._require_ok(reply, "verify password")
        parameters = self.read_system_parameters()
        self.count_templates()
        print(
            "[AS608] Ready capacity={} templates={} security={}".format(
                self.capacity,
                self.template_count,
                self.security_level,
            )
        )
        return parameters

    def read_system_parameters(self):
        reply = self._command(bytes((COMMAND_READ_SYSTEM_PARAMETERS,)))
        self._require_ok(reply, "read system parameters")
        if len(reply) < 17:
            raise AS608ProtocolError("AS608 system parameter response is incomplete")
        self.capacity = _u16(reply[5], reply[6])
        self.security_level = _u16(reply[7], reply[8])
        self.packet_length_code = _u16(reply[13], reply[14])
        return {
            "status_register": _u16(reply[1], reply[2]),
            "system_id": _u16(reply[3], reply[4]),
            "capacity": self.capacity,
            "security_level": self.security_level,
            "device_address": bytes(reply[9:13]),
            "packet_length_code": self.packet_length_code,
            "baud_rate_multiplier": _u16(reply[15], reply[16]),
        }

    def set_security_level(self, level):
        """Persist AS608 matching strictness from 1 (loose) to 5 (strict)."""
        level = int(level)
        if not 1 <= level <= 5:
            raise ValueError("AS608 security level must be between 1 and 5")
        reply = self._command(
            bytes((COMMAND_SET_SYSTEM_PARAMETERS, 0x05, level))
        )
        self._require_ok(reply, "set security level")
        parameters = self.read_system_parameters()
        if parameters["security_level"] != level:
            raise AS608ProtocolError("AS608 did not persist the security level")
        return level

    def count_templates(self):
        reply = self._command(bytes((COMMAND_TEMPLATE_COUNT,)))
        self._require_ok(reply, "count templates")
        if len(reply) != 3:
            raise AS608ProtocolError("AS608 template count has invalid length")
        self.template_count = _u16(reply[1], reply[2])
        return self.template_count

    def read_templates(self):
        """Return occupied template locations without reading biometric data."""
        if not 1 <= self.capacity <= 1000:
            raise AS608ProtocolError("AS608 template capacity is invalid")
        occupied = []
        page_count = (self.capacity + 255) // 256
        for page in range(page_count):
            reply = self._command(bytes((COMMAND_READ_TEMPLATE_INDEX, page)))
            self._require_ok(reply, "read template index")
            if len(reply) != 33:
                raise AS608ProtocolError("AS608 template index page has invalid length")
            for byte_index, bitmap in enumerate(reply[1:33]):
                for bit_index in range(8):
                    location = page * 256 + byte_index * 8 + bit_index
                    if location >= self.capacity:
                        break
                    if bitmap & (1 << bit_index):
                        occupied.append(location)
        # Missing pages and apparently empty bitmaps must never authorize
        # overwriting a template if the module reports a different count.
        if len(occupied) != self.count_templates():
            raise AS608ProtocolError("AS608 template index and count disagree")
        self.templates = occupied
        return list(occupied)

    def require_free_slot(self, finger_id):
        """Check the actual zero-based slot; never silently remap an employee."""
        finger_id = int(finger_id)
        if not 0 <= finger_id < self.capacity:
            raise ValueError(
                "finger_id must be between 0 and {}".format(self.capacity - 1)
            )
        if finger_id in self.read_templates():
            raise AS608Error("AS608 slot {} already used; select a free slot".format(finger_id))
        return finger_id

    def find_free_slot(self, start=1):
        """Return the first free slot at or above ``start`` without modifying flash."""
        start = int(start)
        if not 0 <= start < self.capacity:
            raise ValueError(
                "start must be between 0 and {}".format(self.capacity - 1)
            )
        occupied = set(self.read_templates())
        for location in range(start, self.capacity):
            if location not in occupied:
                return location
        raise AS608Error("AS608 template library is full")

    def get_image(self):
        reply = self._command(bytes((COMMAND_GET_IMAGE,)))
        status = self._require_ok(reply, "capture fingerprint", (STATUS_NO_FINGER,))
        if status == STATUS_NO_FINGER:
            self._awaiting_removal = False
        return status

    def image_to_template(self, slot=1):
        if slot not in (1, 2):
            raise ValueError("AS608 template buffer must be 1 or 2")
        reply = self._command(bytes((COMMAND_IMAGE_TO_TEMPLATE, slot)))
        self._require_ok(reply, "extract fingerprint features")

    def search(self):
        capacity = self.capacity
        payload = bytes(
            (
                # Some AS608-compatible optical modules advertise command
                # 0x1B but reject it with status 0x17. The documented
                # standard search command works on both those modules and
                # genuine AS608 firmware.
                COMMAND_SEARCH,
                0x01,
                0x00,
                0x00,
                (capacity >> 8) & 0xFF,
                capacity & 0xFF,
            )
        )
        reply = self._command(payload)
        status = self._require_ok(reply, "search fingerprint", (STATUS_NOT_FOUND,))
        if status == STATUS_NOT_FOUND:
            return None
        if len(reply) < 5:
            raise AS608ProtocolError("AS608 search response is incomplete")
        return {
            "finger_id": _u16(reply[1], reply[2]),
            "confidence": _u16(reply[3], reply[4]),
        }

    def scan_once(self):
        """Emit a single result per touch, even if a finger stays down for minutes."""
        if self.get_image() == STATUS_NO_FINGER or self._awaiting_removal:
            return None
        self.image_to_template(1)
        match = self.search()
        self._awaiting_removal = True
        if match is None:
            return {"matched": False, "finger_id": None, "confidence": None}
        match["matched"] = True
        return match

    def wait_for_finger_release(self, timeout_ms=10000):
        started = _ticks_ms()
        while _ticks_diff(_ticks_ms(), started) < timeout_ms:
            if self.get_image() == STATUS_NO_FINGER:
                return True
            _sleep_ms(100)
        return False

    def _capture_enrollment_sample(self, slot, timeout_ms):
        started = _ticks_ms()
        while _ticks_diff(_ticks_ms(), started) < timeout_ms:
            status = self.get_image()
            if status == STATUS_NO_FINGER:
                _sleep_ms(100)
                continue
            self.image_to_template(slot)
            return
        raise AS608TimeoutError("Timed out waiting for enrollment scan")

    def create_model(self):
        """Combine template buffers 1 and 2 after two enrollment scans."""
        self._require_ok(
            self._command(bytes((COMMAND_CREATE_MODEL,))),
            "combine enrollment samples",
        )

    def store_model(self, finger_id):
        """Recheck the slot after both samples and before writing to flash."""
        # The enrollment touch must not double as an access attempt.
        self._awaiting_removal = True
        finger_id = self.require_free_slot(finger_id)
        self._require_ok(
            self._command(
                bytes(
                    (
                        COMMAND_STORE_MODEL,
                        0x01,
                        (finger_id >> 8) & 0xFF,
                        finger_id & 0xFF,
                    )
                )
            ),
            "store fingerprint template",
        )
        # STORE has already succeeded. A follow-up UART failure must not turn
        # a committed enrollment into a failed command on the dashboard.
        self.templates.append(finger_id)
        self.templates.sort()
        self.template_count = len(self.templates)
        return finger_id

    def enroll(self, finger_id, timeout_ms=30000):
        """Enroll two matching samples into one AS608 template location."""
        finger_id = self.require_free_slot(finger_id)
        print("[AS608] Place finger for enrollment sample 1")
        self._capture_enrollment_sample(1, timeout_ms)
        print("[AS608] Remove finger")
        if not self.wait_for_finger_release(timeout_ms):
            raise AS608TimeoutError("Timed out waiting for finger removal")
        print("[AS608] Place the same finger for enrollment sample 2")
        self._capture_enrollment_sample(2, timeout_ms)
        self.create_model()
        self.store_model(finger_id)
        print("[AS608] Enrolled finger_id={}".format(finger_id))
        return finger_id

    def delete(self, finger_id):
        finger_id = int(finger_id)
        if not 0 <= finger_id < self.capacity:
            raise ValueError(
                "finger_id must be between 0 and {}".format(self.capacity - 1)
            )
        reply = self._command(
            bytes(
                (
                    COMMAND_DELETE_MODEL,
                    (finger_id >> 8) & 0xFF,
                    finger_id & 0xFF,
                    0x00,
                    0x01,
                )
            )
        )
        self._require_ok(reply, "delete fingerprint template")
        self.template_count = self.count_templates()
        return finger_id
