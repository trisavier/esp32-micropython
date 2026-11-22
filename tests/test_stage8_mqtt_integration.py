"""Opt-in transport test against a real local Mosquitto broker."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from threading import Event
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import paho.mqtt.client as mqtt

from backend.config import get_settings
from backend.mqtt_service import MqttService, handle_fingerprint_message


@unittest.skipUnless(
    os.getenv("RUN_STAGE8_MQTT_INTEGRATION_TESTS") == "1",
    "Stage 8 Mosquitto integration test is opt-in",
)
class Stage8MqttIntegrationTests(unittest.TestCase):
    def test_real_broker_delivers_event_and_backend_response(self) -> None:
        settings = replace(
            get_settings(),
            mqtt_enabled=True,
            mqtt_host="127.0.0.1",
            mqtt_port=1883,
            mqtt_username="",
            mqtt_password="",
        )
        service = MqttService(settings)
        device_id = "esp32-s3-cam-01"
        event_id = str(uuid4())
        correlation_id = str(uuid4())
        event_payload = {
            "schema_version": "1.0",
            "event_id": event_id,
            "correlation_id": correlation_id,
            "device_id": device_id,
            "source": "fingerprint",
            "uptime_ms": 4567,
            "timestamp": None,
            "action": "ACCESS_REQUEST",
            "payload": {"finger_id": 7},
        }
        response_received = Event()
        responses = []
        probe = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"stage8-integration-{uuid4().hex[:8]}",
            protocol=mqtt.MQTTv311,
        )

        def probe_message(_client, _userdata, message):
            response = json.loads(message.payload.decode("utf-8"))
            if response.get("event_id") == event_id:
                responses.append(response)
                response_received.set()

        def processor(_event):
            return {
                "event_id": event_id,
                "device_id": device_id,
                "finger_id": 7,
                "employee": {
                    "id": 12,
                    "employee_code": "NV012",
                    "full_name": "Stage 8 User",
                },
                "access_result": "GRANTED",
                "reason": "AUTHORIZED_FINGERPRINT",
                "event_time": datetime(
                    2026,
                    11,
                    15,
                    8,
                    5,
                    tzinfo=timezone(timedelta(hours=7)),
                ),
                "door_action": "UNLOCK",
                "execution_status": "AUTHORIZED_PENDING_ACTUATOR",
            }

        def fake_handler(topic, payload):
            return handle_fingerprint_message(topic, payload, processor=processor)

        probe.on_message = probe_message
        try:
            with patch(
                "backend.mqtt_service.handle_fingerprint_message",
                side_effect=fake_handler,
            ):
                self.assertTrue(service.start())
                deadline = time.monotonic() + 5
                while not service._client.is_connected() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(service._client.is_connected())

                probe.connect("127.0.0.1", 1883, 30)
                probe.loop_start()
                probe.subscribe(f"smart-attendance/{device_id}/responses", qos=1)
                time.sleep(0.2)
                info = probe.publish(
                    f"smart-attendance/{device_id}/events/access",
                    json.dumps(event_payload),
                    qos=1,
                    retain=False,
                )
                info.wait_for_publish(timeout=5)
                self.assertTrue(response_received.wait(5), "No MQTT response received")
        finally:
            service.stop()
            try:
                probe.disconnect()
            finally:
                probe.loop_stop()

        self.assertEqual("COMPLETED", responses[0]["status"])
        self.assertEqual(12, responses[0]["result"]["employee_id"])
        self.assertEqual("GRANTED", responses[0]["result"]["access_result"])


if __name__ == "__main__":
    unittest.main()
