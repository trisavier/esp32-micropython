"""MQTT 3.1.1 client nhe cho MicroPython, ho tro pub/sub QoS 0."""

try:
    import usocket as socket
except ImportError:
    import socket

try:
    import uselect as select
except ImportError:
    import select


class MQTTError(Exception):
    pass


def _as_bytes(value):
    if isinstance(value, bytes):
        return value
    return str(value).encode()


def _mqtt_string(value):
    value = _as_bytes(value)
    if len(value) > 65535:
        raise MQTTError("chuoi MQTT qua dai")
    return bytes((len(value) >> 8, len(value) & 0xFF)) + value


def _remaining_length(length):
    encoded = bytearray()
    while True:
        digit = length % 128
        length //= 128
        if length:
            digit |= 0x80
        encoded.append(digit)
        if not length:
            return bytes(encoded)


class MQTTClient:
    def __init__(self, client_id, server, port=1883, user=None,
                 password=None, keepalive=60):
        self.client_id = _as_bytes(client_id)
        self.server = server
        self.port = port
        self.user = user
        self.password = password
        self.keepalive = keepalive
        self.sock = None
        self._will = None
        self._callback = None
        self._packet_id = 0

    def set_last_will(self, topic, message, retain=False):
        self._will = (_as_bytes(topic), _as_bytes(message), retain)

    def set_callback(self, callback):
        self._callback = callback

    def _send(self, data):
        offset = 0
        while offset < len(data):
            sent = self.sock.send(data[offset:])
            if not sent:
                raise MQTTError("mat ket noi MQTT khi gui")
            offset += sent

    def _recv_exact(self, count):
        data = bytearray()
        while len(data) < count:
            chunk = self.sock.recv(count - len(data))
            if not chunk:
                raise MQTTError("mat ket noi MQTT khi nhan")
            data.extend(chunk)
        return bytes(data)

    def _next_packet_id(self):
        self._packet_id = (self._packet_id % 65535) + 1
        return self._packet_id

    def _recv_remaining_length(self):
        multiplier = 1
        value = 0
        for _ in range(4):
            digit = self._recv_exact(1)[0]
            value += (digit & 0x7F) * multiplier
            if not digit & 0x80:
                return value
            multiplier *= 128
        raise MQTTError("remaining length MQTT khong hop le")

    def _read_packet(self):
        first = self._recv_exact(1)[0]
        length = self._recv_remaining_length()
        return first, self._recv_exact(length) if length else b""

    def _dispatch_packet(self, first, body):
        packet_type = first & 0xF0
        if packet_type == 0x30:  # PUBLISH
            if len(body) < 2:
                raise MQTTError("goi PUBLISH qua ngan")
            topic_length = (body[0] << 8) | body[1]
            offset = 2 + topic_length
            if offset > len(body):
                raise MQTTError("topic PUBLISH khong hop le")
            topic = body[2:offset]
            qos = (first >> 1) & 0x03
            if qos:
                offset += 2
            if offset > len(body):
                raise MQTTError("payload PUBLISH khong hop le")
            if self._callback:
                self._callback(topic, body[offset:])
        elif packet_type == 0xE0:
            raise MQTTError("broker da ngat ket noi")
        return packet_type

    def connect(self):
        address = socket.getaddrinfo(self.server, self.port)[0][-1]
        self.sock = socket.socket()
        self.sock.settimeout(10)
        self.sock.connect(address)

        flags = 0x02  # clean session
        payload = bytearray(_mqtt_string(self.client_id))
        if self._will:
            flags |= 0x04
            if self._will[2]:
                flags |= 0x20
            payload.extend(_mqtt_string(self._will[0]))
            payload.extend(_mqtt_string(self._will[1]))
        if self.user is not None:
            flags |= 0x80
            payload.extend(_mqtt_string(self.user))
        if self.password is not None:
            if self.user is None:
                raise MQTTError("MQTT_PASSWORD can MQTT_USER")
            flags |= 0x40
            payload.extend(_mqtt_string(self.password))

        variable_header = bytearray(b"\x00\x04MQTT\x04")
        variable_header.append(flags)
        variable_header.extend(bytes((self.keepalive >> 8, self.keepalive & 0xFF)))
        body = bytes(variable_header) + bytes(payload)
        self._send(b"\x10" + _remaining_length(len(body)) + body)

        response = self._recv_exact(4)
        if response[0] != 0x20 or response[1] != 0x02 or response[2] != 0:
            raise MQTTError("CONNACK MQTT khong hop le")
        if response[3] != 0:
            raise MQTTError("broker tu choi ket noi, ma %d" % response[3])
        self.sock.settimeout(None)

    def publish(self, topic, message, retain=False):
        topic = _as_bytes(topic)
        message = _as_bytes(message)
        body = _mqtt_string(topic) + message
        header = bytes((0x31 if retain else 0x30,))
        self._send(header + _remaining_length(len(body)) + body)

    def subscribe(self, topic):
        packet_id = self._next_packet_id()
        body = bytes((packet_id >> 8, packet_id & 0xFF))
        body += _mqtt_string(topic) + b"\x00"  # QoS 0
        self._send(b"\x82" + _remaining_length(len(body)) + body)
        while True:
            first, response = self._read_packet()
            packet_type = first & 0xF0
            if packet_type == 0x90:  # SUBACK
                if len(response) < 3:
                    raise MQTTError("SUBACK qua ngan")
                received_id = (response[0] << 8) | response[1]
                if received_id != packet_id or response[2] == 0x80:
                    raise MQTTError("broker tu choi SUBSCRIBE")
                return
            self._dispatch_packet(first, response)

    def check_msg(self):
        """Xu ly toi da mot goi dang cho; khong chan neu chua co du lieu."""
        poller = select.poll()
        poller.register(self.sock, select.POLLIN)
        if not poller.poll(0):
            return False
        first, body = self._read_packet()
        self._dispatch_packet(first, body)
        return True

    def ping(self):
        self.sock.settimeout(3)
        try:
            self._send(b"\xC0\x00")
            while True:
                first, body = self._read_packet()
                if (first & 0xF0) == 0xD0:
                    return
                self._dispatch_packet(first, body)
        finally:
            self.sock.settimeout(None)

    def disconnect(self):
        if self.sock is None:
            return
        try:
            self._send(b"\xE0\x00")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass
        self.sock = None

