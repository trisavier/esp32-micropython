"""Host-side contract tests for AS608 enrollment and MQTT door access."""

import asyncio
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import struct
import sys
from types import ModuleType
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from backend import fingerprint_service
from backend.main import app
from backend.mqtt_service import (
    MqttService,
    MqttMessageError,
    handle_fingerprint_message,
    handle_status_message,
)
from backend.schemas import FingerprintAccessEvent, FingerprintCredentialBind
from backend.sheets_repository import SheetsRepositoryConnectionError


PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIRMWARE_DIR = PROJECT_ROOT / "firmware"


def load_firmware_module(module_name: str, filename: str):
    sys.path.insert(0, str(FIRMWARE_DIR))
    try:
        spec = importlib.util.spec_from_file_location(module_name, FIRMWARE_DIR / filename)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.pop(0)


fingerprint = load_firmware_module("stage8_fingerprint", "fingerprint.py")
device_mqtt = load_firmware_module("stage8_mqtt", "mqtt_client.py")
with patch.dict(sys.modules, {"secrets": ModuleType("secrets")}):
    device_main = load_firmware_module("stage8_main", "main.py")


def ack_packet(payload: bytes, *, address: int = fingerprint.DEFAULT_ADDRESS) -> bytes:
    length = len(payload) + 2
    header = struct.pack(
        ">HIBH",
        fingerprint.START_CODE,
        address,
        fingerprint.PACKET_ACK,
        length,
    )
    checksum = (
        fingerprint.PACKET_ACK
        + (length >> 8)
        + (length & 0xFF)
        + sum(payload)
    ) & 0xFFFF
    return header + payload + struct.pack(">H", checksum)


class FakeAS608Uart:
    def __init__(
        self,
        *,
        bad_checksum: bool = False,
        image_statuses=None,
        template_slots=None,
    ):
        self.buffer = bytearray()
        self.writes = []
        self.bad_checksum = bad_checksum
        self.image_statuses = list(image_statuses or [])
        self.template_slots = {1, 2} if template_slots is None else set(template_slots)

    def any(self):
        return len(self.buffer)

    def read(self, count):
        if not self.buffer:
            return None
        size = min(count, 3, len(self.buffer))
        result = bytes(self.buffer[:size])
        del self.buffer[:size]
        return result

    def write(self, packet):
        packet = bytes(packet)
        self.writes.append(packet)
        command = packet[9]
        if command == fingerprint.COMMAND_VERIFY_PASSWORD:
            reply = bytes((fingerprint.STATUS_OK,))
        elif command == fingerprint.COMMAND_READ_SYSTEM_PARAMETERS:
            reply = bytes((fingerprint.STATUS_OK,)) + struct.pack(
                ">HHHHIHH",
                0,
                9,
                1000,
                3,
                fingerprint.DEFAULT_ADDRESS,
                2,
                6,
            )
        elif command == fingerprint.COMMAND_TEMPLATE_COUNT:
            reply = struct.pack(">BH", fingerprint.STATUS_OK, len(self.template_slots))
        elif command == fingerprint.COMMAND_GET_IMAGE:
            status = (
                self.image_statuses.pop(0)
                if self.image_statuses
                else fingerprint.STATUS_OK
            )
            reply = bytes((status,))
        elif command == fingerprint.COMMAND_STORE_MODEL:
            self.template_slots.add(int.from_bytes(packet[11:13], "big"))
            reply = bytes((fingerprint.STATUS_OK,))
        elif command in (
            fingerprint.COMMAND_IMAGE_TO_TEMPLATE,
            fingerprint.COMMAND_CREATE_MODEL,
            fingerprint.COMMAND_SET_SYSTEM_PARAMETERS,
        ):
            reply = bytes((fingerprint.STATUS_OK,))
        elif command == fingerprint.COMMAND_SEARCH:
            reply = bytes((fingerprint.STATUS_OK, 0, 7, 0, 123))
        elif command == fingerprint.COMMAND_READ_TEMPLATE_INDEX:
            page = packet[10]
            bitmap = bytearray(32)
            for location in self.template_slots:
                if location // 256 == page:
                    page_location = location % 256
                    bitmap[page_location // 8] |= 1 << (page_location % 8)
            reply = bytes((fingerprint.STATUS_OK,)) + bytes(bitmap)
        else:
            raise AssertionError(f"Unexpected AS608 command 0x{command:02x}")
        response = bytearray(ack_packet(reply))
        if self.bad_checksum:
            response[-1] ^= 0x01
        self.buffer.extend(response)
        return len(packet)


class FakeUmqttClient:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.callback = None
        self.published = []
        self.subscribed = []
        self.last_will = None

    def set_callback(self, callback):
        self.callback = callback

    def set_last_will(self, topic, payload, retain, qos):
        self.last_will = (topic, payload, retain, qos)

    def connect(self, clean_session=True):
        self.clean_session = clean_session

    def subscribe(self, topic, qos=0):
        self.subscribed.append((topic, qos))

    def publish(self, topic, payload, retain=False, qos=0):
        self.published.append((topic, payload, retain, qos))

    def check_msg(self):
        return None

    def disconnect(self):
        pass


def mqtt_event() -> tuple[dict, str, str]:
    event_id = str(uuid4())
    correlation_id = str(uuid4())
    return (
        {
            "schema_version": "1.0",
            "event_id": event_id,
            "correlation_id": correlation_id,
            "device_id": "esp32-s3-cam-01",
            "source": "fingerprint",
            "uptime_ms": 1234,
            "timestamp": None,
            "action": "ACCESS_REQUEST",
            "payload": {"finger_id": 7},
        },
        event_id,
        correlation_id,
    )


def access_result(event_id: str, decision: str = "GRANTED") -> dict:
    granted = decision == "GRANTED"
    return {
        "event_id": event_id,
        "employee": {
            "id": 12,
            "employee_code": "NV012",
            "full_name": "Stage 8 User",
        },
        "device_id": "esp32-s3-cam-01",
        "finger_id": 7,
        "access_result": decision,
        "reason": "AUTHORIZED_FINGERPRINT" if granted else "FINGERPRINT_INACTIVE",
        "event_time": datetime(
            2026, 11, 15, 8, 5, tzinfo=timezone(timedelta(hours=7))
        ),
        "door_action": "UNLOCK" if granted else "KEEP_LOCKED",
        "execution_status": (
            "AUTHORIZED_PENDING_ACTUATOR" if granted else "NOT_EXECUTED"
        ),
    }


class Stage8AS608Tests(unittest.TestCase):
    def test_command_packet_uses_documented_header_length_and_checksum(self) -> None:
        packet = fingerprint.build_command_packet(
            bytes((fingerprint.COMMAND_GET_IMAGE,))
        )
        self.assertEqual(b"\xef\x01\xff\xff\xff\xff\x01\x00\x03", packet[:9])
        expected_checksum = sum(packet[6:-2]) & 0xFFFF
        self.assertEqual(expected_checksum, struct.unpack(">H", packet[-2:])[0])

    def test_sensor_initializes_and_reads_16_bit_finger_id_and_confidence(self) -> None:
        uart = FakeAS608Uart()
        sensor = fingerprint.AS608Sensor(uart=uart)
        parameters = sensor.initialize(boot_delay_ms=0)
        match = sensor.scan_once()

        self.assertEqual(1000, parameters["capacity"])
        self.assertEqual(2, sensor.template_count)
        self.assertEqual(
            {"finger_id": 7, "confidence": 123, "matched": True},
            match,
        )
        search_packet = uart.writes[-1]
        self.assertEqual(
            bytes((fingerprint.COMMAND_SEARCH, 1, 0, 0, 3, 232)),
            search_packet[9:-2],
        )

    def test_sensor_rejects_invalid_ack_checksum(self) -> None:
        sensor = fingerprint.AS608Sensor(uart=FakeAS608Uart(bad_checksum=True))
        with self.assertRaisesRegex(fingerprint.AS608ProtocolError, "checksum"):
            sensor.initialize(boot_delay_ms=0)

    def test_uart_read_error_is_recoverable_on_the_next_scan(self) -> None:
        uart = FakeAS608Uart()
        sensor = fingerprint.AS608Sensor(uart=uart)
        with patch.object(uart, "read", side_effect=OSError(259)):
            with self.assertRaisesRegex(fingerprint.AS608Error, "259"):
                sensor.scan_once()
        self.assertEqual(7, sensor.scan_once()["finger_id"])

    def test_held_finger_never_generates_a_second_match_until_observed_release(self):
        uart = FakeAS608Uart(image_statuses=[fingerprint.STATUS_OK] * 30 + [
            fingerprint.STATUS_NO_FINGER, fingerprint.STATUS_OK
        ])
        sensor = fingerprint.AS608Sensor(uart=uart)
        self.assertTrue(sensor.scan_once()["matched"])
        for _ in range(29):
            self.assertIsNone(sensor.scan_once())
        self.assertEqual(1, sum(p[9] == fingerprint.COMMAND_SEARCH for p in uart.writes))
        self.assertIsNone(sensor.scan_once())
        self.assertTrue(sensor.scan_once()["matched"])

    def test_enrollment_finger_does_not_trigger_door_access(self):
        uart = FakeAS608Uart(image_statuses=[
            fingerprint.STATUS_OK, fingerprint.STATUS_NO_FINGER, fingerprint.STATUS_OK
        ])
        sensor = fingerprint.AS608Sensor(uart=uart)
        sensor.store_model(55)
        self.assertIsNone(sensor.scan_once())
        self.assertIsNone(sensor.scan_once())
        self.assertTrue(sensor.scan_once()["matched"])

    def test_noisy_uart_cannot_keep_the_scan_loop_in_input_flush(self) -> None:
        uart = FakeAS608Uart()
        uart.buffer.extend(b"x" * 120)
        sensor = fingerprint.AS608Sensor(uart=uart, timeout_ms=100)
        with patch.object(fingerprint, "_ticks_ms", side_effect=[0, 40, 80, 120]):
            with self.assertRaises(fingerprint.AS608TimeoutError):
                sensor.get_image()
        self.assertFalse(uart.writes)

    def test_slow_fragmented_ack_shares_one_command_deadline(self) -> None:
        sensor = fingerprint.AS608Sensor(uart=FakeAS608Uart(), timeout_ms=100)
        # Header, status and checksum arrive individually within 100 ms,
        # but the complete response is late.
        with patch.object(fingerprint, "_ticks_ms", side_effect=[0, 20, 40, 60, 80, 110]):
            with self.assertRaises(fingerprint.AS608TimeoutError):
                sensor.scan_once()

    def test_enrollment_captures_two_samples_then_stores_requested_slot(self) -> None:
        uart = FakeAS608Uart(
            image_statuses=[
                fingerprint.STATUS_OK,
                fingerprint.STATUS_NO_FINGER,
                fingerprint.STATUS_OK,
            ]
        )
        sensor = fingerprint.AS608Sensor(uart=uart)
        sensor.initialize(boot_delay_ms=0)
        self.assertEqual(7, sensor.enroll(7, timeout_ms=100))

        commands = [packet[9] for packet in uart.writes]
        self.assertIn(fingerprint.COMMAND_CREATE_MODEL, commands)
        store_packet = next(
            packet
            for packet in uart.writes
            if packet[9] == fingerprint.COMMAND_STORE_MODEL
        )
        self.assertEqual(
            bytes((fingerprint.COMMAND_STORE_MODEL, 1, 0, 7)),
            store_packet[9:-2],
        )
        self.assertEqual({1, 2, 7}, uart.template_slots)
        self.assertEqual(3, sensor.template_count)

    def test_mqtt_enrollment_rejects_occupied_slots_before_capturing(self):
        for slot in (0, 7, 8, 255, 256, 999):
            with self.subTest(slot=slot):
                uart = FakeAS608Uart(template_slots={slot})
                sensor = fingerprint.AS608Sensor(uart=uart)
                with self.assertRaisesRegex(fingerprint.AS608Error, "already used"):
                    asyncio.run(device_main._enroll_fingerprint_async(sensor, slot))
                commands = [packet[9] for packet in uart.writes]
                self.assertNotIn(fingerprint.COMMAND_GET_IMAGE, commands)
                self.assertNotIn(fingerprint.COMMAND_STORE_MODEL, commands)

    def test_slot_is_rechecked_immediately_before_store(self):
        uart = FakeAS608Uart(template_slots={256})
        sensor = fingerprint.AS608Sensor(uart=uart)
        self.assertEqual(257, sensor.require_free_slot(257))
        uart.template_slots.add(257)
        with self.assertRaisesRegex(fingerprint.AS608Error, "already used"):
            sensor.store_model(257)
        self.assertNotIn(fingerprint.COMMAND_STORE_MODEL, [p[9] for p in uart.writes])

    def test_mqtt_enrollment_preserves_requested_high_slot(self):
        uart = FakeAS608Uart(
            image_statuses=[fingerprint.STATUS_OK, fingerprint.STATUS_NO_FINGER, fingerprint.STATUS_OK],
            template_slots={0, 1, 255, 257},
        )
        sensor = fingerprint.AS608Sensor(uart=uart)
        with patch.object(device_main, "_tft_call"):
            self.assertEqual(256, asyncio.run(device_main._enroll_fingerprint_async(sensor, 256)))
        self.assertEqual({0, 1, 255, 256, 257}, uart.template_slots)
        self.assertEqual([0, 1, 255, 256, 257], sensor.read_templates())

    def test_invalid_page_or_count_prevents_store(self):
        # The intended slot is in page zero. Even a damaged last page must
        # invalidate the index and stop the write.
        for invalid in ("short", "extra", "count", "unsupported"):
            with self.subTest(invalid=invalid):
                uart = FakeAS608Uart()
                sensor = fingerprint.AS608Sensor(uart=uart)
                command = sensor._command

                def damaged_reply(payload):
                    if payload == bytes((fingerprint.COMMAND_READ_TEMPLATE_INDEX, 3)):
                        if invalid == "unsupported":
                            return bytes((fingerprint.STATUS_PACKET_ERROR,))
                        if invalid in ("short", "extra"):
                            return bytes(32 if invalid == "short" else 34)
                    if invalid == "count" and payload[0] == fingerprint.COMMAND_TEMPLATE_COUNT:
                        return bytes((fingerprint.STATUS_OK, 0, 3))
                    return command(payload)

                with patch.object(sensor, "_command", side_effect=damaged_reply):
                    with self.assertRaises(fingerprint.AS608Error):
                        sensor.store_model(5)
                self.assertNotIn(fingerprint.COMMAND_STORE_MODEL, [p[9] for p in uart.writes])

    def test_template_bitmap_finds_a_free_slot_without_reading_biometrics(self) -> None:
        uart = FakeAS608Uart(template_slots={1, 2, 7, 256, 299})
        sensor = fingerprint.AS608Sensor(uart=uart)
        sensor.initialize(boot_delay_ms=0)

        self.assertEqual([1, 2, 7, 256, 299], sensor.read_templates())
        self.assertEqual(3, sensor.find_free_slot())

    def test_security_level_is_validated_and_confirmed(self) -> None:
        sensor = fingerprint.AS608Sensor(uart=FakeAS608Uart())
        sensor.initialize(boot_delay_ms=0)
        self.assertEqual(3, sensor.set_security_level(3))
        with self.assertRaises(ValueError):
            sensor.set_security_level(0)

    def test_hardware_gpio_remains_centralized(self) -> None:
        source = (FIRMWARE_DIR / "fingerprint.py").read_text(encoding="utf-8")
        self.assertIn("AS608_ESP_RX_PIN", source)
        self.assertIn("AS608_ESP_TX_PIN", source)
        self.assertNotIn("rx=14", source)
        self.assertNotIn("tx=38", source)


class Stage8DeviceMqttTests(unittest.TestCase):
    def test_device_publishes_contract_event_and_correlates_response(self) -> None:
        fake = FakeUmqttClient()
        client = device_mqtt.DeviceMqttClient(
            device_id="esp32-s3-cam-01",
            host="192.168.1.20",
            client_factory=lambda **_kwargs: fake,
        )
        client.connect()
        event_id = str(uuid4())
        correlation_id = str(uuid4())
        asyncio.run(
            client.publish_fingerprint_access_event(
                7, event_id, correlation_id, 1234
            )
        )

        topic, raw_payload, retain, qos = next(
            published for published in fake.published if published[0] == client.access_topic
        )
        payload = json.loads(raw_payload)
        self.assertEqual(client.access_topic, topic)
        self.assertEqual("ACCESS_REQUEST", payload["action"])
        self.assertEqual(7, payload["payload"]["finger_id"])
        self.assertEqual(event_id, payload["event_id"])
        self.assertFalse(retain)
        self.assertEqual(1, qos)
        self.assertIn((client.response_topic, 1), fake.subscribed)
        for command_topic in client.command_topics:
            self.assertIn((command_topic, 1), fake.subscribed)

        status_topic, raw_status, status_retain, status_qos = fake.published[0]
        status_payload = json.loads(raw_status)
        self.assertEqual(client.status_topic, status_topic)
        self.assertEqual("ONLINE", status_payload["status"])
        self.assertEqual(
            "stage10-mqtt-command-v1", status_payload["firmware_version"]
        )
        self.assertTrue(status_retain)
        self.assertEqual(1, status_qos)

        response = {
            "event_id": event_id,
            "device_id": "esp32-s3-cam-01",
            "responder": "backend",
            "status": "COMPLETED",
        }
        fake.callback(client.response_topic, json.dumps(response).encode())
        self.assertEqual(
            "COMPLETED",
            asyncio.run(client.wait_for_response(event_id, timeout_seconds=0.1))[
                "status"
            ],
        )

    def test_async_connect_uses_fake_transport_without_network_probe(self) -> None:
        fake = FakeUmqttClient()
        client = device_mqtt.DeviceMqttClient(
            device_id="esp32-s3-cam-01",
            host="unreachable.invalid",
            client_factory=lambda **_kwargs: fake,
        )
        asyncio.run(client.connect_async(timeout_ms=1))
        self.assertTrue(client._connected)

    def test_concurrent_reconnect_and_access_share_one_mqtt_session(self) -> None:
        client = device_mqtt.DeviceMqttClient(
            device_id="esp32-s3-cam-01", host="unreachable.invalid"
        )
        transport = FakeUmqttClient()

        async def probe(_timeout):
            await asyncio.sleep(0)

        async def reconnect_and_scan():
            await asyncio.gather(
                client.connect_async(),
                client.publish_fingerprint_access_event(7, str(uuid4()), str(uuid4()), 12),
            )

        with (
            patch.object(client, "_probe_broker", side_effect=probe) as broker,
            patch.object(client, "_new_client", return_value=transport) as factory,
        ):
            asyncio.run(reconnect_and_scan())
        broker.assert_awaited_once()
        factory.assert_called_once()
        self.assertEqual(
            [client.status_topic, client.access_topic],
            [message[0] for message in transport.published],
        )

    def test_failed_heartbeat_releases_connection_before_retry(self) -> None:
        failed = Mock()
        failed.publish.side_effect = OSError("lost broker")
        failed.disconnect.side_effect = OSError("socket write failed")
        client = device_mqtt.DeviceMqttClient(
            device_id="esp32-s3-cam-01", host="unreachable.invalid",
            client_factory=Mock(side_effect=[failed, FakeUmqttClient()]),
        )

        async def retry():
            with self.assertRaisesRegex(OSError, "lost broker"):
                await client.connect_async()
            self.assertFalse(client.is_connected())
            failed.sock.close.assert_called_once()
            await client.connect_async()
            self.assertTrue(client.is_connected())

        asyncio.run(retry())

    def test_backend_validates_device_heartbeat(self) -> None:
        payload = {
            "schema_version": "1.0",
            "device_id": "esp32-s3-cam-01",
            "status": "ONLINE",
            "firmware_version": "stage10-mqtt-command-v1",
            "uptime_ms": 15000,
            "timestamp": None,
        }
        result = handle_status_message(
            "smart-attendance/esp32-s3-cam-01/status",
            json.dumps(payload).encode(),
        )
        self.assertEqual("ONLINE", result["status"])
        self.assertEqual(15000, result["uptime_ms"])

        payload["device_id"] = "another-device"
        with self.assertRaises(MqttMessageError):
            handle_status_message(
                "smart-attendance/esp32-s3-cam-01/status",
                json.dumps(payload).encode(),
            )

    def test_backend_marks_silent_online_device_offline(self) -> None:
        service = MqttService()
        message = Mock(
            topic="smart-attendance/esp32-s3-cam-01/status",
            payload=json.dumps(
                {
                    "schema_version": "1.0",
                    "device_id": "esp32-s3-cam-01",
                    "status": "ONLINE",
                    "firmware_version": "stage10-mqtt-command-v1",
                    "uptime_ms": 15000,
                    "timestamp": None,
                }
            ).encode(),
        )
        with patch("backend.mqtt_service.time.monotonic", return_value=100.0):
            service._on_message(None, None, message)
        with patch("backend.mqtt_service.time.monotonic", return_value=146.0):
            result = service.device_status("esp32-s3-cam-01")
        self.assertIsNotNone(result)
        self.assertEqual("OFFLINE", result["status"])
        self.assertTrue(result["stale"])

    def test_device_queues_command_once_and_publishes_completion(self) -> None:
        fake = FakeUmqttClient()
        client = device_mqtt.DeviceMqttClient(
            device_id="esp32-s3-cam-01",
            host="192.168.1.20",
            client_factory=lambda **_kwargs: fake,
        )
        client.connect()
        command = {
            "schema_version": "1.0",
            "command_id": str(uuid4()),
            "correlation_id": str(uuid4()),
            "device_id": "esp32-s3-cam-01",
            "timestamp": None,
            "action": "CAPTURE_FACE",
            "payload": {},
        }
        topic = next(
            topic
            for topic, action in client.command_topics.items()
            if action == "CAPTURE_FACE"
        )
        encoded = json.dumps(command).encode()
        fake.callback(topic, encoded)
        queued = client.next_command()
        self.assertEqual(command["command_id"], queued["command_id"])
        client.publish_command_response(
            queued,
            "COMPLETED",
            result={"attendance_action": "CHECK_IN"},
            message="Face command completed",
        )

        fake.callback(topic, encoded)
        self.assertIsNone(client.next_command())
        client.poll_once()
        response_payloads = [
            json.loads(raw)
            for published_topic, raw, _retain, _qos in fake.published
            if published_topic == client.response_topic
        ]
        self.assertEqual("COMPLETED", response_payloads[-1]["status"])
        self.assertEqual(command["command_id"], response_payloads[-1]["command_id"])


class Stage8BackendTests(unittest.TestCase):
    def test_finger_id_is_authorized_and_persisted_as_access_event(self) -> None:
        repository = Mock()
        payload, event_id, _correlation_id = mqtt_event()
        repository.process_fingerprint_access.return_value = {
            "event_id": event_id,
            "device_id": "esp32-s3-cam-01",
            "finger_id": 7,
            "employee": {
                "id": 12,
                "employee_code": "NV012",
                "full_name": "Stage 8 User",
            },
            "access_result": "GRANTED",
            "reason": "AUTHORIZED_FINGERPRINT",
            "event_time": "2026-11-15T08:05:00+07:00",
            "door_action": "UNLOCK",
            "execution_status": "AUTHORIZED_PENDING_ACTUATOR",
        }
        event = FingerprintAccessEvent.model_validate(payload)
        expected = access_result(event_id)

        with patch(
            "backend.fingerprint_service._repository", return_value=repository
        ):
            result = fingerprint_service.process_fingerprint_access(event)

        self.assertEqual(expected, result)
        repository.process_fingerprint_access.assert_called_once_with(
            event_id=event_id,
            device_id="esp32-s3-cam-01",
            finger_id=7,
        )

    def test_access_retries_transient_storage_failure_with_same_event_id(self) -> None:
        payload, event_id, _correlation_id = mqtt_event()
        repository = Mock()
        repository.process_fingerprint_access.side_effect = [
            SheetsRepositoryConnectionError("Apps Script returned HTTP 503"),
            access_result(event_id),
        ]
        with (
            patch("backend.fingerprint_service._repository", return_value=repository),
            patch("backend.fingerprint_service.time.sleep") as sleep,
        ):
            result = fingerprint_service.process_fingerprint_access(
                FingerprintAccessEvent.model_validate(payload)
            )
        self.assertEqual("GRANTED", result["access_result"])
        self.assertEqual(2, repository.process_fingerprint_access.call_count)
        self.assertEqual(
            repository.process_fingerprint_access.call_args_list[0],
            repository.process_fingerprint_access.call_args_list[1],
        )
        sleep.assert_called_once_with(0.5)

    def test_access_stays_unavailable_after_bounded_retry(self) -> None:
        payload, _event_id, _correlation_id = mqtt_event()
        repository = Mock()
        repository.process_fingerprint_access.side_effect = (
            SheetsRepositoryConnectionError("Apps Script timed out")
        )
        with (
            patch("backend.fingerprint_service._repository", return_value=repository),
            patch("backend.fingerprint_service.time.sleep"),
        ):
            with self.assertRaises(fingerprint_service.FingerprintStorageUnavailableError):
                fingerprint_service.process_fingerprint_access(
                    FingerprintAccessEvent.model_validate(payload)
                )
        self.assertEqual(2, repository.process_fingerprint_access.call_count)

    def test_binding_delegates_to_apps_script_repository(self) -> None:
        credential_id = str(uuid4())
        repository = Mock()
        repository.bind_fingerprint_credential.return_value = {
            "credential_id": credential_id,
            "employee_id": 12,
            "device_id": "esp32-s3-cam-01",
            "finger_id": 7,
            "active": True,
            "created_at": "2026-11-15T08:00:00+07:00",
        }
        with patch("backend.fingerprint_service._repository", return_value=repository):
            result = fingerprint_service.bind_fingerprint_credential(
                FingerprintCredentialBind(
                    employee_id=12,
                    device_id="esp32-s3-cam-01",
                    finger_id=7,
                )
            )
        self.assertEqual(credential_id, result["credential_id"])
        repository.bind_fingerprint_credential.assert_called_once_with(
            employee_id=12,
            device_id="esp32-s3-cam-01",
            finger_id=7,
        )

    def test_mqtt_success_response_uses_backend_envelope(self) -> None:
        payload, event_id, _correlation_id = mqtt_event()
        topic, response = handle_fingerprint_message(
            "smart-attendance/esp32-s3-cam-01/events/access",
            json.dumps(payload).encode(),
            processor=lambda _event: access_result(event_id),
        )
        self.assertEqual("smart-attendance/esp32-s3-cam-01/responses", topic)
        self.assertEqual("COMPLETED", response["status"])
        self.assertEqual(12, response["result"]["employee_id"])
        self.assertEqual("GRANTED", response["result"]["access_result"])
        self.assertEqual("UNLOCK", response["result"]["door_action"])
        self.assertIsNone(response["command_id"])

    def test_mqtt_denied_access_is_a_completed_business_decision(self) -> None:
        payload, event_id, _correlation_id = mqtt_event()
        _topic, response = handle_fingerprint_message(
            "smart-attendance/esp32-s3-cam-01/events/access",
            json.dumps(payload).encode(),
            processor=lambda _event: access_result(event_id, "DENIED"),
        )
        self.assertEqual("COMPLETED", response["status"])
        self.assertEqual("DENIED", response["result"]["access_result"])
        self.assertEqual("KEEP_LOCKED", response["result"]["door_action"])

    def test_mqtt_topic_payload_device_mismatch_is_rejected(self) -> None:
        payload, _event_id, _correlation_id = mqtt_event()
        with self.assertRaisesRegex(MqttMessageError, "do not match"):
            handle_fingerprint_message(
                "smart-attendance/another-device/events/access",
                json.dumps(payload).encode(),
            )

    def test_fingerprint_credential_route_is_registered(self) -> None:
        routes = {
            (method, route.path)
            for route in app.routes
            for method in getattr(route, "methods", set())
        }
        self.assertIn(("POST", "/api/v1/fingerprints/credentials"), routes)


if __name__ == "__main__":
    unittest.main()
