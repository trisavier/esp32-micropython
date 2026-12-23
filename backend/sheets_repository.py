"""Synchronous JSON client for the Google Apps Script persistence gateway.

Employee, device, face-attendance, fingerprint-access, and credential transport.
"""

from __future__ import annotations

import json
import socket
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from backend.config import Settings, get_settings


MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class SheetsRepositoryError(RuntimeError):
    """Base error for Apps Script transport and response failures."""


class SheetsRepositoryConnectionError(SheetsRepositoryError):
    """The Apps Script deployment could not be reached in time."""


class SheetsRepositoryProtocolError(SheetsRepositoryError):
    """The remote response did not follow the documented JSON contract."""


class SheetsRepositoryResponseError(SheetsRepositoryError):
    """Apps Script returned a valid error envelope."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class _AppsScriptTransport:
    """Call one validated Apps Script Web App without exposing its token."""

    __slots__ = ("_api_token", "endpoint", "store_face_images", "timeout_seconds")

    def __init__(self, settings: Settings | None = None) -> None:
        selected = settings or get_settings()
        selected.validate_apps_script_credentials()
        self.endpoint = selected.apps_script_url
        self.timeout_seconds = selected.apps_script_timeout_seconds
        self.store_face_images = selected.store_face_images
        self._api_token = selected.apps_script_token

    def __repr__(self) -> str:
        return (
            "SheetsRepository("
            f"endpoint={self.endpoint!r}, "
            f"timeout_seconds={self.timeout_seconds!r}, "
            f"store_face_images={self.store_face_images!r})"
        )

    def request(
        self,
        action: str,
        payload: dict[str, Any] | None = None,
        *,
        request_id: str | None = None,
    ) -> Any:
        """Send one action and return the successful envelope's data value."""
        normalized_action = action.strip()
        if not normalized_action:
            raise ValueError("action must not be empty")
        normalized_request_id = _normalize_request_id(request_id)
        body = json.dumps(
            {
                "action": normalized_action,
                "api_token": self._api_token,
                "request_id": normalized_request_id,
                "payload": payload or {},
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        http_request = Request(
            self.endpoint,
            data=body,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json; charset=utf-8",
            },
            method="POST",
        )

        try:
            with urlopen(http_request, timeout=self.timeout_seconds) as response:
                raw_response = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            raise SheetsRepositoryConnectionError(
                f"Apps Script returned HTTP {exc.code}"
            ) from exc
        except (URLError, TimeoutError, socket.timeout) as exc:
            raise SheetsRepositoryConnectionError(
                "Apps Script is unreachable or timed out"
            ) from exc

        if len(raw_response) > MAX_RESPONSE_BYTES:
            raise SheetsRepositoryProtocolError("Apps Script response is too large")
        try:
            envelope = json.loads(raw_response.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SheetsRepositoryProtocolError(
                "Apps Script response is not valid UTF-8 JSON"
            ) from exc
        if not isinstance(envelope, dict) or not isinstance(
            envelope.get("success"), bool
        ):
            raise SheetsRepositoryProtocolError(
                "Apps Script response does not contain a boolean success field"
            )
        if envelope["success"]:
            if envelope.get("error") is not None:
                raise SheetsRepositoryProtocolError(
                    "Successful Apps Script response must have error=null"
                )
            return envelope.get("data")

        error = envelope.get("error")
        if not isinstance(error, dict):
            raise SheetsRepositoryProtocolError(
                "Failed Apps Script response does not contain an error object"
            )
        code = error.get("code")
        message = error.get("message")
        if not isinstance(code, str) or not code or not isinstance(message, str):
            raise SheetsRepositoryProtocolError(
                "Apps Script error must contain string code and message fields"
            )
        raise SheetsRepositoryResponseError(code, message)


class RepositoryActions:
    """Storage operations shared by local SQLite and the Apps Script transport."""

    def request(self, action: str, payload: dict[str, Any] | None = None,
                *, request_id: str | None = None) -> Any:
        raise NotImplementedError

    def health(self) -> dict[str, Any]:
        return _require_dict(self.request("health"), "health")

    def verify_setup(self) -> dict[str, Any]:
        return _require_dict(self.request("setup.verify"), "setup.verify")

    def list_employees(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        active: bool | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"page": page, "page_size": page_size}
        if active is not None:
            payload["active"] = active
        if search and search.strip():
            payload["search"] = search.strip()
        return _require_dict(self.request("employees.list", payload), "employees.list")

    def get_employee(self, employee_id: int) -> dict[str, Any]:
        return _require_dict(
            self.request("employees.get", {"employee_id": employee_id}),
            "employees.get",
        )

    def create_employee(
        self,
        *,
        employee_code: str,
        full_name: str,
        active: bool = True,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        return _require_dict(
            self.request(
                "employees.create",
                {
                    "employee_code": employee_code,
                    "full_name": full_name,
                    "active": active,
                },
                request_id=request_id,
            ),
            "employees.create",
        )

    def update_employee(
        self,
        employee_id: int,
        changes: dict[str, Any],
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        payload = {"employee_id": employee_id, **changes}
        return _require_dict(
            self.request("employees.update", payload, request_id=request_id),
            "employees.update",
        )

    def list_devices(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        active: bool | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"page": page, "page_size": page_size}
        if active is not None:
            payload["active"] = active
        if status and status.strip():
            payload["status"] = status.strip()
        return _require_dict(self.request("devices.list", payload), "devices.list")

    def get_device(self, device_id: str) -> dict[str, Any]:
        return _require_dict(
            self.request("devices.get", {"device_id": device_id}),
            "devices.get",
        )

    def bind_fingerprint_credential(
        self,
        *,
        employee_id: int,
        device_id: str,
        finger_id: int,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        return _require_dict(
            self.request(
                "fingerprints.bind",
                {
                    "employee_id": employee_id,
                    "device_id": device_id,
                    "finger_id": finger_id,
                },
                request_id=request_id,
            ),
            "fingerprints.bind",
        )

    def resolve_fingerprint_credential(
        self,
        *,
        device_id: str,
        finger_id: int,
    ) -> dict[str, Any]:
        return _require_dict(
            self.request(
                "fingerprints.resolve",
                {"device_id": device_id, "finger_id": finger_id},
            ),
            "fingerprints.resolve",
        )

    def process_fingerprint_access(
        self,
        *,
        event_id: str,
        device_id: str,
        finger_id: int,
    ) -> dict[str, Any]:
        """Atomically authorize one fingerprint and append an AccessEvents row."""
        return _require_dict(
            self.request(
                "access.process_fingerprint",
                {
                    "event_id": event_id,
                    "device_id": device_id,
                    "finger_id": finger_id,
                },
                request_id=event_id,
            ),
            "access.process_fingerprint",
        )

    def find_attendance_by_event_id(
        self,
        event_id: str,
    ) -> dict[str, Any] | None:
        value = self.request(
            "attendance.find_by_event_id",
            {"event_id": event_id},
        )
        if value is None:
            return None
        return _require_dict(value, "attendance.find_by_event_id")

    def process_attendance(
        self,
        *,
        event_id: str,
        employee_id: int,
        device_id: str,
        source: str,
        confidence: float | None,
    ) -> dict[str, Any]:
        return _require_dict(
            self.request(
                "attendance.process",
                {
                    "event_id": event_id,
                    "employee_id": employee_id,
                    "device_id": device_id,
                    "source": source,
                    "confidence": confidence,
                },
                request_id=event_id,
            ),
            "attendance.process",
        )

    def list_attendance(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        date_from: str | None = None,
        date_to: str | None = None,
        employee_id: int | None = None,
        device_id: str | None = None,
        source: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"page": page, "page_size": page_size}
        for key, value in (
            ("date_from", date_from),
            ("date_to", date_to),
            ("employee_id", employee_id),
            ("device_id", device_id),
            ("source", source),
        ):
            if value is not None and value != "":
                payload[key] = value
        return _require_dict(
            self.request("attendance.list", payload),
            "attendance.list",
        )

    def list_access_events(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        date_from: str | None = None,
        date_to: str | None = None,
        employee_id: int | None = None,
        device_id: str | None = None,
        access_result: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"page": page, "page_size": page_size}
        for key, value in (
            ("date_from", date_from),
            ("date_to", date_to),
            ("employee_id", employee_id),
            ("device_id", device_id),
            ("access_result", access_result),
        ):
            if value is not None and value != "":
                payload[key] = value
        return _require_dict(
            self.request("access.list", payload),
            "access.list",
        )

    def replace_face_profiles(
        self,
        *,
        employee_id: int,
        enrollment_id: str,
        model_name: str,
        profiles: list[dict[str, Any]],
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Append one enrollment batch and switch the employee's active pointer."""
        return _require_dict(
            self.request(
                "faces.replace",
                {
                    "employee_id": employee_id,
                    "enrollment_id": enrollment_id,
                    "model_name": model_name,
                    "profiles": profiles,
                },
                request_id=request_id,
            ),
            "faces.replace",
        )

    def list_active_face_profiles(self, *, model_name: str) -> dict[str, Any]:
        """Load only profiles selected by active employee enrollment pointers."""
        return _require_dict(
            self.request("faces.list_active", {"model_name": model_name}),
            "faces.list_active",
        )

    def delete_face_profiles(
        self,
        employee_id: int,
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Clear the active face pointer while retaining profile audit rows."""
        return _require_dict(
            self.request(
                "faces.delete",
                {"employee_id": employee_id},
                request_id=request_id,
            ),
            "faces.delete",
        )


class SheetsRepository(_AppsScriptTransport, RepositoryActions):
    """Google Sheets adapter retained for explicit rollback and comparison."""


def _normalize_request_id(request_id: str | None) -> str:
    if request_id is None:
        return str(uuid4())
    try:
        parsed = UUID(request_id)
    except (ValueError, AttributeError) as exc:
        raise ValueError("request_id must be a UUID v4") from exc
    if parsed.version != 4:
        raise ValueError("request_id must be a UUID v4")
    return str(parsed)


def _require_dict(value: Any, action: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SheetsRepositoryProtocolError(
            f"Apps Script action {action} did not return an object"
        )
    return value
