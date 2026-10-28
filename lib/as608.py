"""Driver toi gian cho cam bien van tay AS608 qua UART.

Ho tro: xac thuc mat khau, dem mau, lay tham so he thong, tim kiem va dang ky.
"""

import time


class AS608CommunicationError(Exception):
    pass


class AS608:
    OK = 0x00
    PACKET_ERROR = 0x01
    NO_FINGER = 0x02
    IMAGE_FAIL = 0x03
    IMAGE_MESSY = 0x06
    FEATURE_FAIL = 0x07
    NOT_FOUND = 0x09
    COMBINE_FAIL = 0x0A
    BAD_LOCATION = 0x0B
    DB_RANGE_FAIL = 0x0C
    CLEAR_FAIL = 0x11
    DELETE_FAIL = 0x10
    PASSWORD_FAIL = 0x13
    IMAGE_INVALID = 0x15
    FLASH_ERROR = 0x18

    COMMAND_PACKET = 0x01
    ACK_PACKET = 0x07
    DEFAULT_ADDRESS = 0xFFFFFFFF

    STATUS_TEXT = {
        OK: "OK",
        PACKET_ERROR: "loi nhan goi tin",
        NO_FINGER: "khong co ngon tay",
        IMAGE_FAIL: "khong chup duoc anh",
        IMAGE_MESSY: "anh van tay qua mo",
        FEATURE_FAIL: "khong tao duoc dac trung",
        NOT_FOUND: "khong tim thay van tay",
        COMBINE_FAIL: "hai lan quet khong trung nhau",
        BAD_LOCATION: "vi tri luu khong hop le",
        DB_RANGE_FAIL: "pham vi tim kiem khong hop le",
        CLEAR_FAIL: "khong xoa duoc thu vien van tay",
        DELETE_FAIL: "khong xoa duoc mau van tay",
        PASSWORD_FAIL: "sai mat khau cam bien",
        IMAGE_INVALID: "anh van tay khong hop le",
        FLASH_ERROR: "loi bo nho flash cua cam bien",
    }

    def __init__(self, uart, password=0, address=DEFAULT_ADDRESS,
                 response_timeout_ms=1500, search_capacity=300):
        self.uart = uart
        self.password = password
        self.address = address
        self.response_timeout_ms = response_timeout_ms
        self.capacity = search_capacity

    @staticmethod
    def _u16(value):
        return bytes(((value >> 8) & 0xFF, value & 0xFF))

    @staticmethod
    def _u32(value):
        return bytes((
            (value >> 24) & 0xFF,
            (value >> 16) & 0xFF,
            (value >> 8) & 0xFF,
            value & 0xFF,
        ))

    @classmethod
    def describe_status(cls, status):
        return cls.STATUS_TEXT.get(status, "ma loi 0x%02X" % status)

    def _flush_input(self):
        while self.uart.any():
            self.uart.read()

    def _read_exact(self, count, deadline):
        data = bytearray()
        while len(data) < count:
            if time.ticks_diff(deadline, time.ticks_ms()) <= 0:
                raise AS608CommunicationError("het thoi gian cho AS608")
            chunk = self.uart.read(count - len(data))
            if chunk:
                data.extend(chunk)
            else:
                time.sleep_ms(2)
        return bytes(data)

    def _make_packet(self, packet_id, payload):
        length = len(payload) + 2
        length_bytes = self._u16(length)
        checksum = (packet_id + sum(length_bytes) + sum(payload)) & 0xFFFF

        packet = bytearray(b"\xEF\x01")
        packet.extend(self._u32(self.address))
        packet.append(packet_id)
        packet.extend(length_bytes)
        packet.extend(payload)
        packet.extend(self._u16(checksum))
        return bytes(packet)

    def _read_packet(self):
        deadline = time.ticks_add(time.ticks_ms(), self.response_timeout_ms)

        # Dong bo theo header EF 01, bo qua byte rac neu co.
        previous = None
        while True:
            byte = self._read_exact(1, deadline)[0]
            if previous == 0xEF and byte == 0x01:
                break
            previous = byte

        meta = self._read_exact(7, deadline)  # address(4), pid(1), length(2)
        packet_id = meta[4]
        packet_length = (meta[5] << 8) | meta[6]
        if packet_length < 2 or packet_length > 1024:
            raise AS608CommunicationError("do dai goi tin AS608 khong hop le")

        packet_body = self._read_exact(packet_length, deadline)
        content = packet_body[:-2]
        received_checksum = (packet_body[-2] << 8) | packet_body[-1]
        expected_checksum = (
            packet_id + meta[5] + meta[6] + sum(content)
        ) & 0xFFFF
        if received_checksum != expected_checksum:
            raise AS608CommunicationError("sai checksum goi tin AS608")
        return packet_id, content

    def _command(self, command, parameters=b""):
        self._flush_input()
        payload = bytes((command,)) + parameters
        self.uart.write(self._make_packet(self.COMMAND_PACKET, payload))
        packet_id, content = self._read_packet()
        if packet_id != self.ACK_PACKET or not content:
            raise AS608CommunicationError("AS608 khong tra ve goi ACK hop le")
        return content

    def verify_password(self):
        return self._command(0x13, self._u32(self.password))[0]

    def get_image(self):
        return self._command(0x01)[0]

    def image_to_template(self, buffer_id=1):
        return self._command(0x02, bytes((buffer_id,)))[0]

    def search(self, buffer_id=1, start_page=0, page_count=None):
        if page_count is None:
            page_count = self.capacity
        params = (
            bytes((buffer_id,)) + self._u16(start_page) + self._u16(page_count)
        )
        response = self._command(0x04, params)
        status = response[0]
        if status != self.OK:
            return status, None, None
        if len(response) < 5:
            raise AS608CommunicationError("goi ket qua tim kiem qua ngan")
        finger_id = (response[1] << 8) | response[2]
        score = (response[3] << 8) | response[4]
        return status, finger_id, score

    def capture_and_search(self):
        status = self.get_image()
        if status != self.OK:
            return status, None, None
        status = self.image_to_template(1)
        if status != self.OK:
            return status, None, None
        return self.search(1)

    def create_model(self):
        return self._command(0x05)[0]

    def store_model(self, location, buffer_id=1):
        params = bytes((buffer_id,)) + self._u16(location)
        return self._command(0x06, params)[0]

    def delete_model(self, location, count=1):
        """Xoa mot hoac nhieu mau bat dau tu vi tri location."""
        params = self._u16(location) + self._u16(count)
        return self._command(0x0C, params)[0]

    def empty_database(self):
        """Xoa vinh vien tat ca mau van tay trong bo nho AS608."""
        return self._command(0x0D)[0]

    def template_count(self):
        response = self._command(0x1D)
        if response[0] != self.OK:
            return response[0], None
        if len(response) < 3:
            raise AS608CommunicationError("goi dem mau qua ngan")
        return response[0], (response[1] << 8) | response[2]

    def read_system_parameters(self):
        response = self._command(0x0F)
        if response[0] != self.OK:
            return response[0], None
        if len(response) < 17:
            raise AS608CommunicationError("goi tham so he thong qua ngan")

        parameters = {
            "status_register": (response[1] << 8) | response[2],
            "system_id": (response[3] << 8) | response[4],
            "capacity": (response[5] << 8) | response[6],
            "security_level": (response[7] << 8) | response[8],
            "device_address": (
                (response[9] << 24) | (response[10] << 16) |
                (response[11] << 8) | response[12]
            ),
            "packet_length_code": (response[13] << 8) | response[14],
            "baud_code": (response[15] << 8) | response[16],
        }
        self.capacity = parameters["capacity"]
        return response[0], parameters
