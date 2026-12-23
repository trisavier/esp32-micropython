"""MQTT ingress for fingerprint access events and device heartbeats.

The network callback only dispatches access work to a bounded worker pool so
Apps Script latency never blocks Paho's MQTT network loop. Heartbeats are
validated and kept in memory for the dashboard/device-health layer.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import logging
from threading import Lock
import time
from typing import Any, Callable
from uuid import UUID, uuid4

from pydantic import ValidationError

from backend.config import Settings, get_settings
from backend.fingerprint_service import (
    FingerprintServiceError,
    process_fingerprint_access,
)
from backend.schemas import FingerprintAccessEvent

try:
    import paho.mqtt.client as mqtt
except ImportError:  # Clear runtime error only when MQTT is enabled.
    mqtt = None


LOGGER = logging.getLogger(__name__)
ACCESS_TOPIC_FILTER = "smart-attendance/+/events/access"
STATUS_TOPIC_FILTER = "smart-attendance/+/status"
RESPONSE_TOPIC_FILTER = "smart-attendance/+/responses"
DEVICE_STALE_SECONDS = 45
COMMAND_ACTIONS = {
    "capture-face": "CAPTURE_FACE",
    "enroll-fingerprint": "ENROLL_FINGERPRINT",
}


class MqttMessageError(ValueError):
    """An MQTT message cannot be safely associated with a device event."""


def _topic_device_id(topic: str) -> str:
    parts = topic.split("/")
    if (
        len(parts) != 4
        or parts[0] != "smart-attendance"
        or parts[2] != "events"
        or parts[3] != "access"
        or not parts[1]
    ):
        raise MqttMessageError("Unexpected MQTT access topic")
    return parts[1]


def _response_topic(device_id: str) -> str:
    return f"smart-attendance/{device_id}/responses"


def handle_status_message(topic: str, raw_payload: bytes) -> dict[str, Any]:
    """Validate one retained/periodic device status message."""
    parts = topic.split("/")
    if len(parts) != 3 or parts[0] != "smart-attendance" or parts[2] != "status":
        raise MqttMessageError("Unexpected MQTT status topic")
    topic_device_id = parts[1]
    try:
        payload = json.loads(raw_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MqttMessageError("MQTT status payload must be UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise MqttMessageError("MQTT status payload must be an object")
    if payload.get("schema_version") != "1.0":
        raise MqttMessageError("MQTT status schema_version is invalid")
    if payload.get("device_id") != topic_device_id:
        raise MqttMessageError("MQTT status topic and payload device_id do not match")
    status = str(payload.get("status", "")).upper()
    if status not in {"ONLINE", "OFFLINE", "UNKNOWN"}:
        raise MqttMessageError("MQTT status must be ONLINE, OFFLINE, or UNKNOWN")
    uptime_ms = payload.get("uptime_ms")
    if not isinstance(uptime_ms, int) or uptime_ms < 0:
        raise MqttMessageError("MQTT status uptime_ms must be a non-negative integer")
    return {
        "device_id": topic_device_id,
        "status": status,
        "firmware_version": str(payload.get("firmware_version") or "").strip() or None,
        "uptime_ms": uptime_ms,
        "timestamp": payload.get("timestamp"),
    }


def handle_command_response(topic: str, raw_payload: bytes) -> dict[str, Any]:
    """Validate one device response to a previously published command."""
    parts = topic.split("/")
    if len(parts) != 3 or parts[0] != "smart-attendance" or parts[2] != "responses":
        raise MqttMessageError("Unexpected MQTT response topic")
    topic_device_id = parts[1]
    try:
        payload = json.loads(raw_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MqttMessageError("MQTT response payload must be UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise MqttMessageError("MQTT response payload must be an object")
    if payload.get("schema_version") != "1.0":
        raise MqttMessageError("MQTT response schema_version is invalid")
    if payload.get("device_id") != topic_device_id:
        raise MqttMessageError("MQTT response topic and payload device_id do not match")
    if payload.get("responder") != "device":
        raise MqttMessageError("MQTT command response responder must be device")
    command_id = str(payload.get("command_id") or "").lower()
    correlation_id = str(payload.get("correlation_id") or "").lower()
    try:
        if UUID(command_id).version != 4 or UUID(correlation_id).version != 4:
            raise ValueError
    except ValueError as exc:
        raise MqttMessageError("MQTT command response identifiers must be UUID v4") from exc
    status = str(payload.get("status") or "").upper()
    if status not in {"ACCEPTED", "COMPLETED", "REJECTED", "FAILED"}:
        raise MqttMessageError("MQTT command response status is invalid")
    return {
        "command_id": command_id,
        "correlation_id": correlation_id,
        "device_id": topic_device_id,
        "status": status,
        "result": payload.get("result"),
        "error_code": payload.get("error_code"),
        "message": str(payload.get("message") or ""),
    }


def _response(
    event: FingerprintAccessEvent,
    *,
    status: str,
    result: dict[str, Any] | None,
    error_code: str | None,
    message: str,
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "command_id": None,
        "event_id": str(event.event_id),
        "correlation_id": str(event.correlation_id),
        "device_id": event.device_id,
        "responder": "backend",
        "status": status,
        "result": result,
        "error_code": error_code,
        "message": message,
    }


def handle_fingerprint_message(
    topic: str,
    raw_payload: bytes,
    *,
    processor: Callable[[FingerprintAccessEvent], dict[str, Any]] = (
        process_fingerprint_access
    ),
) -> tuple[str, dict[str, Any]]:
    """Validate one MQTT event, authorize access, and build its response."""
    topic_device_id = _topic_device_id(topic)
    try:
        decoded = json.loads(raw_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MqttMessageError("MQTT payload must be UTF-8 JSON") from exc
    try:
        event = FingerprintAccessEvent.model_validate(decoded)
    except ValidationError as exc:
        raise MqttMessageError("MQTT fingerprint event schema is invalid") from exc
    if event.device_id != topic_device_id:
        raise MqttMessageError("MQTT topic and payload device_id do not match")

    try:
        access = processor(event)
    except FingerprintServiceError as exc:
        failed = exc.status_code >= 500
        response = _response(
            event,
            status="FAILED" if failed else "REJECTED",
            result=None,
            error_code=exc.code,
            message=str(exc),
        )
        return _response_topic(event.device_id), response
    except Exception:
        LOGGER.exception("Unexpected fingerprint access processing failure")
        return _response_topic(event.device_id), _response(
            event,
            status="FAILED",
            result=None,
            error_code="INTERNAL_ERROR",
            message="Fingerprint access processing failed",
        )

    employee = access.get("employee") or {}
    result = {
        "access_result": access["access_result"],
        "reason": access["reason"],
        "finger_id": access["finger_id"],
        "employee_id": employee.get("id"),
        "employee_code": employee.get("employee_code"),
        "full_name": employee.get("full_name"),
        "event_time": access["event_time"].isoformat(),
        "door_action": access["door_action"],
        "execution_status": access["execution_status"],
    }
    return _response_topic(event.device_id), _response(
        event,
        status="COMPLETED",
        result=result,
        error_code=None,
        message="Fingerprint access decision completed",
    )


class MqttService:
    """Paho lifecycle and background dispatch owned by the FastAPI process."""

    def __init__(self, settings: Settings | None = None, client_factory=None) -> None:
        self.settings = settings or get_settings()
        self._client_factory = client_factory
        self._client = None
        self._executor: ThreadPoolExecutor | None = None
        self._started = False
        self._device_statuses: dict[str, dict[str, Any]] = {}
        self._device_status_lock = Lock()
        self._commands: dict[str, dict[str, Any]] = {}
        self._command_lock = Lock()

    def _create_client(self):
        if self._client_factory is not None:
            return self._client_factory()
        if mqtt is None:
            raise RuntimeError("paho-mqtt is required when MQTT_ENABLED=true")
        return mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id="smart-attendance-backend",
            protocol=mqtt.MQTTv311,
            reconnect_on_failure=True,
        )

    def start(self) -> bool:
        if not self.settings.mqtt_enabled or self._started:
            return False
        client = self._create_client()
        if self.settings.mqtt_username:
            client.username_pw_set(
                self.settings.mqtt_username,
                self.settings.mqtt_password or None,
            )
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._executor = ThreadPoolExecutor(
            max_workers=self.settings.mqtt_worker_count,
            thread_name_prefix="fingerprint-mqtt",
        )
        self._client = client
        client.connect_async(
            self.settings.mqtt_host,
            self.settings.mqtt_port,
            self.settings.mqtt_keepalive_seconds,
        )
        client.loop_start()
        self._started = True
        LOGGER.info(
            "MQTT service connecting to %s:%s",
            self.settings.mqtt_host,
            self.settings.mqtt_port,
        )
        return True

    def stop(self) -> None:
        if not self._started:
            return
        client = self._client
        self._client = None
        self._started = False
        if client is not None:
            try:
                client.disconnect()
            finally:
                client.loop_stop()
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=True)
            self._executor = None

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties):
        if getattr(reason_code, "is_failure", False):
            LOGGER.error("MQTT connection rejected: %s", reason_code)
            return
        client.subscribe(ACCESS_TOPIC_FILTER, qos=1)
        client.subscribe(STATUS_TOPIC_FILTER, qos=1)
        client.subscribe(RESPONSE_TOPIC_FILTER, qos=1)
        LOGGER.info(
            "MQTT subscribed to %s, %s and %s",
            ACCESS_TOPIC_FILTER,
            STATUS_TOPIC_FILTER,
            RESPONSE_TOPIC_FILTER,
        )

    @staticmethod
    def _on_disconnect(_client, _userdata, _flags, reason_code, _properties):
        if getattr(reason_code, "is_failure", False):
            LOGGER.warning("MQTT disconnected unexpectedly: %s", reason_code)

    def _on_message(self, _client, _userdata, message):
        if message.topic.startswith("smart-attendance/") and message.topic.endswith("/status"):
            try:
                status = handle_status_message(message.topic, message.payload)
            except MqttMessageError as exc:
                LOGGER.warning("Rejected MQTT status message on %s: %s", message.topic, exc)
                return
            # A broker replay at subscription time is not proof of liveness.
            if status["status"] == "ONLINE" and getattr(message, "retain", False) is True:
                return
            status["last_seen_at"] = datetime.now().astimezone().isoformat()
            status["_received_monotonic"] = time.monotonic()
            with self._device_status_lock:
                self._device_statuses[status["device_id"]] = status
            LOGGER.info(
                "Device %s status=%s firmware=%s uptime_ms=%s",
                status["device_id"], status["status"], status["firmware_version"], status["uptime_ms"],
            )
            return
        if message.topic.startswith("smart-attendance/") and message.topic.endswith("/responses"):
            try:
                response_preview = json.loads(message.payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                response_preview = None
            if isinstance(response_preview, dict) and response_preview.get("responder") != "device":
                return
            try:
                response = handle_command_response(message.topic, message.payload)
            except MqttMessageError as exc:
                LOGGER.warning("Rejected MQTT command response on %s: %s", message.topic, exc)
                return
            with self._command_lock:
                command = self._commands.get(response["command_id"])
                if command is None or command["device_id"] != response["device_id"]:
                    LOGGER.warning(
                        "Ignored response for unknown command %s",
                        response["command_id"],
                    )
                    return
                command.update(response)
                command["updated_at"] = datetime.now().astimezone().isoformat()
            return
        if self._executor is None:
            return
        self._executor.submit(self._process_and_publish, message.topic, message.payload)

    def device_status(self, device_id: str) -> dict[str, Any] | None:
        """Return the most recent validated heartbeat for one device."""
        with self._device_status_lock:
            stored = self._device_statuses.get(device_id)
            if stored is None:
                return None
            result = dict(stored)
        received_at = result.pop("_received_monotonic")
        age_seconds = max(0.0, time.monotonic() - received_at)
        result["heartbeat_age_seconds"] = round(age_seconds, 3)
        result["stale"] = age_seconds > DEVICE_STALE_SECONDS
        if result["stale"] and result["status"] == "ONLINE":
            result["status"] = "OFFLINE"
        return result

    def publish_command(
        self,
        device_id: str,
        command_name: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Publish one non-retained command and track device acknowledgements."""
        action = COMMAND_ACTIONS.get(command_name)
        if action is None:
            raise ValueError("Unsupported MQTT command")
        client = self._client
        if client is None or not self._started or not client.is_connected():
            raise RuntimeError("MQTT broker is not connected")
        command_id = str(uuid4())
        correlation_id = str(uuid4())
        now = datetime.now().astimezone().isoformat()
        command_payload = {
            "schema_version": "1.0",
            "command_id": command_id,
            "correlation_id": correlation_id,
            "device_id": device_id,
            "timestamp": now,
            "action": action,
            "payload": payload or {},
        }
        record = {
            **command_payload,
            "status": "PUBLISHED",
            "result": None,
            "error_code": None,
            "message": "Command published; waiting for device acknowledgement",
            "updated_at": now,
        }
        with self._command_lock:
            self._commands[command_id] = record
        info = client.publish(
            f"smart-attendance/{device_id}/commands/{command_name}",
            json.dumps(command_payload, ensure_ascii=False, separators=(",", ":")),
            qos=1,
            retain=False,
        )
        if mqtt is not None and info.rc != mqtt.MQTT_ERR_SUCCESS:
            with self._command_lock:
                self._commands.pop(command_id, None)
            raise RuntimeError(f"MQTT command publish failed with rc={info.rc}")
        return dict(record)

    def command_status(self, device_id: str, command_id: str) -> dict[str, Any] | None:
        """Return the latest state received for one command."""
        with self._command_lock:
            command = self._commands.get(command_id)
            if command is None or command["device_id"] != device_id:
                return None
            return dict(command)

    def _process_and_publish(self, topic: str, raw_payload: bytes) -> None:
        try:
            response_topic, response = handle_fingerprint_message(topic, raw_payload)
        except MqttMessageError as exc:
            LOGGER.warning("Rejected MQTT access message on %s: %s", topic, exc)
            return
        except Exception:
            LOGGER.exception("Unexpected fingerprint MQTT processing failure")
            return
        client = self._client
        if client is None:
            return
        info = client.publish(
            response_topic,
            json.dumps(response, ensure_ascii=False, separators=(",", ":")),
            qos=1,
            retain=False,
        )
        if mqtt is not None and info.rc != mqtt.MQTT_ERR_SUCCESS:
            LOGGER.error("MQTT response publish failed with rc=%s", info.rc)


_SERVICE: MqttService | None = None


def get_mqtt_service() -> MqttService:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = MqttService()
    return _SERVICE
