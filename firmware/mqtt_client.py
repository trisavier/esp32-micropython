"""MQTT transport for fingerprint door-access requests."""

import time

try:
    import uasyncio as asyncio
except ImportError:  # Host-side tests.
    import asyncio

try:
    import ujson as json
except ImportError:
    import json


SCHEMA_VERSION = "1.0"
MAX_CACHED_RESPONSES = 16
MAX_CACHED_COMMANDS = 16
MAX_QUEUED_COMMANDS = 4
HEARTBEAT_INTERVAL_SECONDS = 15


def _sleep_seconds(seconds):
    return asyncio.sleep(seconds)


async def _sleep_ms(milliseconds):
    sleep_ms = getattr(asyncio, "sleep_ms", None)
    if sleep_ms is not None:
        await sleep_ms(milliseconds)
    else:
        await asyncio.sleep(milliseconds / 1000)


async def _wait_for_ms(awaitable, timeout_ms):
    wait_for_ms = getattr(asyncio, "wait_for_ms", None)
    if wait_for_ms is not None:
        return await wait_for_ms(awaitable, timeout_ms)
    return await asyncio.wait_for(awaitable, timeout=timeout_ms / 1000)


def _json_bytes(payload):
    try:
        serialized = json.dumps(payload, separators=(",", ":"))
    except TypeError:  # MicroPython ujson has no ``separators`` argument.
        serialized = json.dumps(payload)
    return serialized.encode("utf-8")


def _is_uuid4(value):
    value = str(value or "").lower()
    return (
        len(value) == 36
        and value[8] == "-"
        and value[13] == "-"
        and value[18] == "-"
        and value[23] == "-"
        and value[14] == "4"
        and value[19] in "89ab"
        and all(character in "0123456789abcdef-" for character in value)
    )


class DeviceMqttClient:
    """Thin reconnecting wrapper around MicroPython's ``umqtt.simple``."""

    def __init__(
        self,
        *,
        device_id,
        host,
        port=1883,
        username="",
        password="",
        keepalive=30,
        client_factory=None,
    ):
        if not device_id or "/" in device_id:
            raise ValueError("device_id is invalid for MQTT topics")
        if not host:
            raise ValueError("MQTT host is required")
        self.device_id = device_id
        self.host = host
        self.port = int(port)
        self.username = username
        self.password = password
        self.keepalive = int(keepalive)
        self._client_factory = client_factory
        self._client = None
        self._connected = False
        self._connect_lock = asyncio.Lock()
        self._responses = {}
        self._response_order = []
        self._commands = []
        self._seen_commands = []
        self._command_responses = {}
        self._pending_command_responses = []
        prefix = "smart-attendance/{}/".format(device_id)
        self.access_topic = (prefix + "events/access").encode()
        self.response_topic = (prefix + "responses").encode()
        self.status_topic = (prefix + "status").encode()
        self.command_topics = {
            (prefix + "commands/capture-face").encode(): "CAPTURE_FACE",
            (prefix + "commands/enroll-fingerprint").encode(): (
                "ENROLL_FINGERPRINT"
            ),
        }
        self._last_heartbeat_ms = 0

    def is_connected(self):
        """Expose the broker link state for the TFT connection indicator."""
        return self._connected

    def _new_client(self):
        factory = self._client_factory
        if factory is None:
            try:
                from umqtt.simple import MQTTClient
            except ImportError as exc:
                raise RuntimeError(
                    "umqtt.simple is missing; install it on the ESP32 with mip"
                ) from exc
            factory = MQTTClient
        username = self.username.encode() if self.username else None
        password = self.password.encode() if self.password else None
        return factory(
            client_id="{}-stage10".format(self.device_id),
            server=self.host,
            port=self.port,
            user=username,
            password=password,
            keepalive=self.keepalive,
        )

    def _offline_payload(self):
        return _json_bytes(
            {
                "schema_version": SCHEMA_VERSION,
                "device_id": self.device_id,
                "status": "OFFLINE",
                "firmware_version": "stage10-mqtt-command-v1",
                "uptime_ms": 0,
                "timestamp": None,
            }
        )

    def connect(self):
        if self._connected:
            return
        client = self._new_client()
        client.set_callback(self._on_message)
        client.set_last_will(
            self.status_topic,
            self._offline_payload(),
            retain=True,
            qos=1,
        )
        self._client = client
        try:
            client.connect(clean_session=True)
            client.subscribe(self.response_topic, qos=1)
            for command_topic in self.command_topics:
                client.subscribe(command_topic, qos=1)
            self._connected = True
            self.publish_status("ONLINE")
        except Exception:
            self.disconnect()
            raise
        print("[MQTT] Connected {}:{}".format(self.host, self.port))

    @staticmethod
    def _uptime_ms():
        if hasattr(time, "ticks_ms"):
            return int(time.ticks_ms())
        return int(time.monotonic() * 1000)

    def status_payload(self, status="ONLINE"):
        return {
            "schema_version": SCHEMA_VERSION,
            "device_id": self.device_id,
            "status": str(status).upper(),
            "firmware_version": "stage10-mqtt-command-v1",
            "uptime_ms": self._uptime_ms(),
            "timestamp": None,
        }

    def publish_status(self, status="ONLINE"):
        if not self._connected or self._client is None:
            return False
        self._client.publish(
            self.status_topic,
            _json_bytes(self.status_payload(status)),
            retain=True,
            qos=1,
        )
        self._last_heartbeat_ms = self._uptime_ms()
        return True

    async def connect_async(self, timeout_ms=3000):
        # The polling loop and a finger scan may reconnect at the same time.
        # A second session with the same client ID would evict the first.
        await self._connect_lock.acquire()
        try:
            if not self._connected:
                if self._client_factory is None:
                    await self._probe_broker(timeout_ms)
                self.connect()
        finally:
            self._connect_lock.release()

    async def _probe_broker(self, timeout_ms):
        """Bound broker reachability before entering umqtt's blocking connect."""
        writer = None
        try:
            _reader, writer = await _wait_for_ms(
                asyncio.open_connection(self.host, self.port),
                timeout_ms,
            )
        finally:
            if writer is not None:
                writer.close()
                wait_closed = getattr(writer, "wait_closed", None)
                if wait_closed is not None:
                    await wait_closed()

    def disconnect(self):
        client = self._client
        self._client = None
        self._connected = False
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                # A failed DISCONNECT write can leave the socket open.
                sock = getattr(client, "sock", None)
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass

    def _remember_response(self, event_id, payload):
        if event_id not in self._responses:
            self._response_order.append(event_id)
        self._responses[event_id] = payload
        while len(self._response_order) > MAX_CACHED_RESPONSES:
            oldest = self._response_order.pop(0)
            self._responses.pop(oldest, None)

    def _on_message(self, topic, raw_payload):
        if topic in self.command_topics:
            self._on_command(topic, raw_payload)
            return
        if topic != self.response_topic:
            return
        try:
            payload = json.loads(raw_payload.decode("utf-8"))
            if payload.get("device_id") != self.device_id:
                return
            event_id = payload.get("event_id")
            if not event_id or payload.get("responder") != "backend":
                return
            self._remember_response(event_id, payload)
        except Exception as exc:
            print("[MQTT] Ignored invalid response: {}".format(exc))

    def _on_command(self, topic, raw_payload):
        try:
            payload = json.loads(raw_payload.decode("utf-8"))
            expected_action = self.command_topics[topic]
            command_id = str(payload.get("command_id") or "").lower()
            correlation_id = str(payload.get("correlation_id") or "").lower()
            if payload.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("schema_version")
            if payload.get("device_id") != self.device_id:
                raise ValueError("device_id")
            if payload.get("action") != expected_action:
                raise ValueError("action")
            if not _is_uuid4(command_id) or not _is_uuid4(correlation_id):
                raise ValueError("command identifiers")
            if not isinstance(payload.get("payload"), dict):
                raise ValueError("payload")
            payload["command_id"] = command_id
            payload["correlation_id"] = correlation_id
            cached = self._command_responses.get(command_id)
            if cached is not None:
                self._pending_command_responses.append(cached)
                return
            if command_id in self._seen_commands:
                return
            self._seen_commands.append(command_id)
            while len(self._seen_commands) > MAX_CACHED_COMMANDS:
                oldest = self._seen_commands.pop(0)
                self._command_responses.pop(oldest, None)
            if len(self._commands) >= MAX_QUEUED_COMMANDS:
                self.publish_command_response(
                    payload,
                    "REJECTED",
                    error_code="COMMAND_QUEUE_FULL",
                    message="Device command queue is full",
                    defer=True,
                )
                return
            self._commands.append(payload)
            print("[MQTT] Command queued {}".format(expected_action))
        except Exception as exc:
            print("[MQTT] Ignored invalid command: {}".format(exc))

    def next_command(self):
        if not self._commands:
            return None
        return self._commands.pop(0)

    def publish_command_response(
        self,
        command,
        status,
        result=None,
        error_code=None,
        message="",
        defer=False,
    ):
        response = {
            "schema_version": SCHEMA_VERSION,
            "command_id": command["command_id"],
            "event_id": None,
            "correlation_id": command["correlation_id"],
            "device_id": self.device_id,
            "responder": "device",
            "status": str(status).upper(),
            "result": result,
            "error_code": error_code,
            "message": str(message),
        }
        self._command_responses[command["command_id"]] = response
        if defer:
            self._pending_command_responses.append(response)
            return response
        if not self._connected or self._client is None:
            raise OSError("MQTT is disconnected")
        self._client.publish(
            self.response_topic,
            _json_bytes(response),
            retain=False,
            qos=1,
        )
        return response

    @staticmethod
    def fingerprint_access_event(
        device_id, finger_id, event_id, correlation_id, uptime_ms
    ):
        return {
            "schema_version": SCHEMA_VERSION,
            "event_id": event_id,
            "correlation_id": correlation_id,
            "device_id": device_id,
            "source": "fingerprint",
            "uptime_ms": int(uptime_ms),
            "timestamp": None,
            "action": "ACCESS_REQUEST",
            "payload": {"finger_id": int(finger_id)},
        }

    async def publish_fingerprint_access_event(
        self, finger_id, event_id, correlation_id, uptime_ms
    ):
        payload = self.fingerprint_access_event(
            self.device_id,
            finger_id,
            event_id,
            correlation_id,
            uptime_ms,
        )
        encoded = _json_bytes(payload)
        last_error = None
        for delay in (0, 1, 2, 4):
            if delay:
                await _sleep_seconds(delay)
            try:
                if not self._connected:
                    await self.connect_async()
                self._client.publish(
                    self.access_topic,
                    encoded,
                    retain=False,
                    qos=1,
                )
                return payload
            except OSError as exc:
                last_error = exc
                self.disconnect()
        raise last_error or OSError("MQTT publish failed")

    def poll_once(self):
        if self._connected and self._client is not None:
            self._client.check_msg()
            if self._pending_command_responses:
                response = self._pending_command_responses[0]
                self._client.publish(
                    self.response_topic,
                    _json_bytes(response),
                    retain=False,
                    qos=1,
                )
                self._pending_command_responses.pop(0)

    async def poll_forever(self, wifi=None):
        reconnect_delay = 1
        while True:
            try:
                if wifi is not None and not wifi.is_connected():
                    self.disconnect()
                    await wifi.ensure_connected()
                if not self._connected:
                    if wifi is not None:
                        await wifi.ensure_connected()
                    await self.connect_async()
                    reconnect_delay = 1
                self.poll_once()
                now_ms = self._uptime_ms()
                elapsed_ms = (
                    time.ticks_diff(now_ms, self._last_heartbeat_ms)
                    if hasattr(time, "ticks_diff")
                    else now_ms - self._last_heartbeat_ms
                )
                if elapsed_ms >= HEARTBEAT_INTERVAL_SECONDS * 1000:
                    self.publish_status("ONLINE")
                await _sleep_ms(50)
            except Exception as exc:
                print("[MQTT] Connection lost: {}".format(exc))
                self.disconnect()
                await _sleep_seconds(reconnect_delay)
                reconnect_delay = min(reconnect_delay * 2, 30)

    async def wait_for_response(self, event_id, timeout_seconds=30):
        started = time.ticks_ms() if hasattr(time, "ticks_ms") else int(
            time.monotonic() * 1000
        )
        while True:
            response = self._responses.pop(event_id, None)
            if response is not None:
                try:
                    self._response_order.remove(event_id)
                except ValueError:
                    pass
                return response
            now = time.ticks_ms() if hasattr(time, "ticks_ms") else int(
                time.monotonic() * 1000
            )
            elapsed = (
                time.ticks_diff(now, started)
                if hasattr(time, "ticks_diff")
                else now - started
            )
            if elapsed >= int(timeout_seconds * 1000):
                raise OSError("Timed out waiting for MQTT event response")
            await _sleep_ms(50)
