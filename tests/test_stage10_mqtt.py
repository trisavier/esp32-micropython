"""Stage 10 heartbeat and command contract tests."""

import json
import unittest
from unittest.mock import Mock, patch

from backend.fingerprint_service import (
    FingerprintInactiveError,
    FingerprintNotRegisteredError,
    FingerprintSlotConflictError,
    FingerprintStorageUnavailableError,
)
from backend.main import command_enroll_fingerprint
from backend.schemas import FingerprintEnrollCommandInput

from backend.mqtt_service import MqttService, handle_command_response


class FakePublishInfo:
    rc = 0


class FakeBackendMqttClient:
    def __init__(self):
        self.published = []

    def is_connected(self):
        return True

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload, qos, retain))
        return FakePublishInfo()


class Stage10MqttCommandTests(unittest.TestCase):
    def test_enrollment_publishes_only_for_explicitly_unbound_slot(self):
        device = "esp32-s3-cam-01"
        data = FingerprintEnrollCommandInput(finger_id=0)
        with (
            patch("backend.main.get_mqtt_service") as get_service,
            patch("backend.fingerprint_service.resolve_fingerprint_credential") as resolve,
        ):
            mqtt = get_service.return_value
            mqtt.device_status.return_value = {"status": "OFFLINE"}
            self.assertEqual(409, command_enroll_fingerprint(data, device).status_code)
            resolve.assert_not_called()
            mqtt.device_status.return_value = {"status": "ONLINE"}
            resolve.return_value = {"employee_id": 41}
            with self.assertRaises(FingerprintSlotConflictError):
                command_enroll_fingerprint(data, device)
            resolve.assert_called_once_with(device, 0)
            for error in (FingerprintInactiveError, FingerprintStorageUnavailableError):
                resolve.side_effect = error("slot state uncertain")
                with self.assertRaises(error):
                    command_enroll_fingerprint(data, device)
            mqtt.publish_command.assert_not_called()
            resolve.side_effect = FingerprintNotRegisteredError("unused slot")
            mqtt.publish_command.return_value = {"status": "PUBLISHED"}
            command_enroll_fingerprint(data, device)
            mqtt.publish_command.assert_called_once_with(device, "enroll-fingerprint", {"finger_id": 0})

    def test_replayed_online_cannot_revive_offline_device(self):
        service = MqttService()
        device = "esp32-s3-cam-01"

        def heartbeat(status, retained):
            service._on_message(None, None, Mock(
                topic=f"smart-attendance/{device}/status", retain=retained,
                payload=json.dumps({"schema_version": "1.0", "device_id": device,
                                    "status": status, "uptime_ms": 200}).encode(),
            ))

        heartbeat("OFFLINE", True)
        heartbeat("ONLINE", True)
        self.assertEqual("OFFLINE", service.device_status(device)["status"])
        heartbeat("ONLINE", False)
        self.assertEqual("ONLINE", service.device_status(device)["status"])

    def test_backend_publishes_command_and_tracks_device_completion(self):
        client = FakeBackendMqttClient()
        service = MqttService()
        service._client = client
        service._started = True

        command = service.publish_command(
            "esp32-s3-cam-01",
            "enroll-fingerprint",
            {"finger_id": 2},
        )
        topic, raw_payload, qos, retain = client.published[0]
        payload = json.loads(raw_payload)
        self.assertEqual(
            "smart-attendance/esp32-s3-cam-01/commands/enroll-fingerprint",
            topic,
        )
        self.assertEqual("ENROLL_FINGERPRINT", payload["action"])
        self.assertEqual(2, payload["payload"]["finger_id"])
        self.assertEqual(1, qos)
        self.assertFalse(retain)
        self.assertEqual("PUBLISHED", command["status"])

        response = {
            "schema_version": "1.0",
            "command_id": command["command_id"],
            "event_id": None,
            "correlation_id": command["correlation_id"],
            "device_id": "esp32-s3-cam-01",
            "responder": "device",
            "status": "COMPLETED",
            "result": {"finger_id": 2},
            "error_code": None,
            "message": "Enrollment completed",
        }
        service._on_message(
            None,
            None,
            Mock(
                topic="smart-attendance/esp32-s3-cam-01/responses",
                payload=json.dumps(response).encode(),
            ),
        )
        tracked = service.command_status(
            "esp32-s3-cam-01", command["command_id"]
        )
        self.assertEqual("COMPLETED", tracked["status"])
        self.assertEqual(2, tracked["result"]["finger_id"])

    def test_command_response_rejects_topic_device_mismatch(self):
        payload = {
            "schema_version": "1.0",
            "command_id": "2ef5460a-6c67-48ac-a857-d68bd51ec78c",
            "event_id": None,
            "correlation_id": "1d45857e-931f-4a7b-bec7-82b390287c80",
            "device_id": "different-device",
            "responder": "device",
            "status": "ACCEPTED",
            "result": None,
            "error_code": None,
            "message": "Accepted",
        }
        with self.assertRaises(ValueError):
            handle_command_response(
                "smart-attendance/esp32-s3-cam-01/responses",
                json.dumps(payload).encode(),
            )


if __name__ == "__main__":
    unittest.main()
