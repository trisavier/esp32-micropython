"""Fingerprint access history delegated to the Apps Script persistence gateway."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, TypeVar

from backend.schemas import AccessHistoryFilters
from backend.sheets_repository import (
    SheetsRepository,
    SheetsRepositoryConnectionError,
    SheetsRepositoryProtocolError,
    SheetsRepositoryResponseError,
)


VIETNAM_TIMEZONE = timezone(timedelta(hours=7), name="Asia/Ho_Chi_Minh")
ResultT = TypeVar("ResultT")


class AccessServiceError(RuntimeError):
    code = "INTERNAL_ERROR"
    status_code = 500


class AccessValidationError(AccessServiceError):
    code = "VALIDATION_ERROR"
    status_code = 422


class AccessStorageUnavailableError(AccessServiceError):
    code = "STORAGE_UNAVAILABLE"
    status_code = 503


ERROR_TYPES: dict[str, type[AccessServiceError]] = {
    "VALIDATION_ERROR": AccessValidationError,
    "EMPLOYEE_NOT_FOUND": AccessValidationError,
    # An older Apps Script deployment may not have the Stage 11 action yet.
    "ACTION_NOT_FOUND": AccessStorageUnavailableError,
}


def _repository() -> SheetsRepository:
    return SheetsRepository()


def _call_repository(callback: Callable[[SheetsRepository], ResultT]) -> ResultT:
    try:
        return callback(_repository())
    except SheetsRepositoryResponseError as exc:
        error_type = ERROR_TYPES.get(exc.code, AccessServiceError)
        raise error_type(exc.message) from exc
    except (SheetsRepositoryConnectionError, SheetsRepositoryProtocolError, ValueError) as exc:
        raise AccessStorageUnavailableError(
            "Google Sheets persistence is currently unavailable"
        ) from exc


def _parse_timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise AccessServiceError(
                "Apps Script returned an invalid access event timestamp"
            ) from exc
    else:
        raise AccessServiceError("Apps Script returned an invalid access event timestamp")
    if parsed.tzinfo is None:
        raise AccessServiceError(
            "Apps Script returned a timezone-naive access event timestamp"
        )
    return parsed.astimezone(VIETNAM_TIMEZONE)


def _normalize_employee(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("employee must be an object or null")
    return {
        "id": int(value["id"]),
        "employee_code": str(value["employee_code"]),
        "full_name": str(value["full_name"]),
    }


def _normalize_item(record: dict[str, Any]) -> dict[str, Any]:
    try:
        employee = _normalize_employee(record.get("employee"))
        employee_id = record.get("employee_id")
        return {
            "event_id": str(record["event_id"]),
            "employee_id": None if employee_id in (None, "") else int(employee_id),
            "employee": employee,
            "device_id": str(record["device_id"]),
            "finger_id": int(record["finger_id"]),
            "access_result": str(record["access_result"]),
            "reason": str(record["reason"]),
            "event_time": _parse_timestamp(record["event_time"]),
            "door_action": str(record["door_action"]),
            "execution_status": str(record.get("execution_status", "NOT_EXECUTED")),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise AccessServiceError(
            "Apps Script returned an invalid access history item"
        ) from exc


def list_access_events(filters: AccessHistoryFilters) -> dict[str, Any]:
    """Return fingerprint access decisions with optional date/device filters."""
    result = _call_repository(
        lambda repository: repository.list_access_events(
            page=filters.page,
            page_size=filters.page_size,
            date_from=filters.date_from.isoformat() if filters.date_from else None,
            date_to=filters.date_to.isoformat() if filters.date_to else None,
            employee_id=filters.employee_id,
            device_id=filters.device_id,
            access_result=filters.access_result,
        )
    )
    try:
        return {
            "items": [_normalize_item(item) for item in result["items"]],
            "page": int(result["page"]),
            "page_size": int(result["page_size"]),
            "total": int(result["total"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise AccessServiceError(
            "Apps Script returned an invalid access event list"
        ) from exc
