"""AS608 credential mapping and fingerprint access authorization."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, TypeVar

from backend.schemas import (
    FingerprintAccessEvent,
    FingerprintCredentialBind,
)
from backend.sheets_repository import (
    SheetsRepository,
    SheetsRepositoryConnectionError,
    SheetsRepositoryProtocolError,
    SheetsRepositoryResponseError,
)


ResultT = TypeVar("ResultT")


class FingerprintServiceError(RuntimeError):
    code = "INTERNAL_ERROR"
    status_code = 500


class FingerprintValidationError(FingerprintServiceError):
    code = "VALIDATION_ERROR"
    status_code = 422


class FingerprintNotRegisteredError(FingerprintServiceError):
    code = "FINGERPRINT_NOT_REGISTERED"
    status_code = 404


class FingerprintInactiveError(FingerprintServiceError):
    code = "FINGERPRINT_INACTIVE"
    status_code = 409


class FingerprintSlotConflictError(FingerprintServiceError):
    code = "FINGERPRINT_SLOT_CONFLICT"
    status_code = 409


class FingerprintEmployeeNotFoundError(FingerprintServiceError):
    code = "EMPLOYEE_NOT_FOUND"
    status_code = 404


class FingerprintEmployeeInactiveError(FingerprintServiceError):
    code = "EMPLOYEE_INACTIVE"
    status_code = 409


class FingerprintDeviceNotFoundError(FingerprintServiceError):
    code = "DEVICE_NOT_FOUND"
    status_code = 404


class FingerprintDeviceInactiveError(FingerprintServiceError):
    code = "DEVICE_INACTIVE"
    status_code = 409


class FingerprintStorageUnavailableError(FingerprintServiceError):
    code = "STORAGE_UNAVAILABLE"
    status_code = 503


ERROR_TYPES: dict[str, type[FingerprintServiceError]] = {
    "VALIDATION_ERROR": FingerprintValidationError,
    "FINGERPRINT_NOT_REGISTERED": FingerprintNotRegisteredError,
    "FINGERPRINT_INACTIVE": FingerprintInactiveError,
    "FINGERPRINT_SLOT_CONFLICT": FingerprintSlotConflictError,
    "EMPLOYEE_NOT_FOUND": FingerprintEmployeeNotFoundError,
    "EMPLOYEE_INACTIVE": FingerprintEmployeeInactiveError,
    "DEVICE_NOT_FOUND": FingerprintDeviceNotFoundError,
    "DEVICE_INACTIVE": FingerprintDeviceInactiveError,
}


def _repository() -> SheetsRepository:
    return SheetsRepository()


def _call_repository(callback: Callable[[SheetsRepository], ResultT]) -> ResultT:
    try:
        return callback(_repository())
    except SheetsRepositoryResponseError as exc:
        error_type = ERROR_TYPES.get(exc.code, FingerprintServiceError)
        error = error_type(exc.message)
        if error_type is FingerprintServiceError:
            error.code = exc.code
        raise error from exc
    except (
        SheetsRepositoryConnectionError,
        SheetsRepositoryProtocolError,
        ValueError,
    ) as exc:
        raise FingerprintStorageUnavailableError(
            "Fingerprint credential storage is currently unavailable"
        ) from exc


def _parse_timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise FingerprintServiceError(
                "Apps Script returned an invalid fingerprint timestamp"
            ) from exc
    raise FingerprintServiceError(
        "Apps Script returned an invalid fingerprint timestamp"
    )


def _normalize_credential(record: dict[str, Any]) -> dict[str, Any]:
    try:
        return {
            "credential_id": str(record["credential_id"]),
            "employee_id": int(record["employee_id"]),
            "device_id": str(record["device_id"]),
            "finger_id": int(record["finger_id"]),
            "active": bool(record["active"]),
            "created_at": _parse_timestamp(record["created_at"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise FingerprintServiceError(
            "Apps Script returned an invalid fingerprint credential"
        ) from exc


def bind_fingerprint_credential(payload: FingerprintCredentialBind) -> dict[str, Any]:
    """Persist one device-local AS608 slot mapping under Apps Script locking."""
    record = _call_repository(
        lambda repository: repository.bind_fingerprint_credential(
            employee_id=payload.employee_id,
            device_id=payload.device_id,
            finger_id=payload.finger_id,
        )
    )
    return _normalize_credential(record)


def resolve_fingerprint_credential(device_id: str, finger_id: int) -> dict[str, Any]:
    """Resolve a device-local finger ID without trusting it as an employee ID."""
    record = _call_repository(
        lambda repository: repository.resolve_fingerprint_credential(
            device_id=device_id,
            finger_id=finger_id,
        )
    )
    credential = _normalize_credential(record)
    if (
        credential["device_id"] != device_id
        or credential["finger_id"] != finger_id
        or not credential["active"]
    ):
        raise FingerprintServiceError(
            "Apps Script returned an inconsistent fingerprint credential"
        )
    employee = record.get("employee")
    try:
        employee_id = int(employee["id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise FingerprintServiceError(
            "Apps Script returned an invalid fingerprint employee mapping"
        ) from exc
    if employee_id != credential["employee_id"]:
        raise FingerprintServiceError(
            "Apps Script returned an inconsistent fingerprint employee mapping"
        )
    return credential


def process_fingerprint_access(event: FingerprintAccessEvent) -> dict[str, Any]:
    """Authorize and persist one idempotent fingerprint access request."""
    record = _call_repository(
        lambda repository: repository.process_fingerprint_access(
            event_id=str(event.event_id),
            device_id=event.device_id,
            finger_id=event.payload.finger_id,
        )
    )
    try:
        access_result = str(record["access_result"]).upper()
        if access_result not in ("GRANTED", "DENIED"):
            raise ValueError("invalid access result")
        employee = record.get("employee")
        normalized_employee = None
        if employee is not None:
            normalized_employee = {
                "id": int(employee["id"]),
                "employee_code": str(employee["employee_code"]),
                "full_name": str(employee["full_name"]),
            }
        return {
            "event_id": str(record["event_id"]),
            "device_id": str(record["device_id"]),
            "finger_id": int(record["finger_id"]),
            "employee": normalized_employee,
            "access_result": access_result,
            "reason": str(record["reason"]),
            "event_time": _parse_timestamp(record["event_time"]),
            "door_action": str(record.get("door_action") or "KEEP_LOCKED"),
            "execution_status": str(
                record.get("execution_status") or "NOT_EXECUTED"
            ),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise FingerprintServiceError(
            "Apps Script returned an invalid fingerprint access result"
        ) from exc
