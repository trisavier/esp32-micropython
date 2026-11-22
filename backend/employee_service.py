"""Employee service backed by the Apps Script persistence gateway."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, TypeVar

from backend.schemas import EmployeeCreate, EmployeeUpdate
from backend.sheets_repository import (
    SheetsRepository,
    SheetsRepositoryConnectionError,
    SheetsRepositoryProtocolError,
    SheetsRepositoryResponseError,
)


ResultT = TypeVar("ResultT")


class EmployeeServiceError(RuntimeError):
    """Base error translated to the versioned API envelope by ``main.py``."""

    code = "INTERNAL_ERROR"
    status_code = 500


class EmployeeNotFoundError(EmployeeServiceError):
    code = "EMPLOYEE_NOT_FOUND"
    status_code = 404


class EmployeeCodeExistsError(EmployeeServiceError):
    code = "EMPLOYEE_CODE_EXISTS"
    status_code = 409


class EmployeeStorageUnavailableError(EmployeeServiceError):
    code = "STORAGE_UNAVAILABLE"
    status_code = 503


def _repository() -> SheetsRepository:
    """Return a fresh stateless client; kept as a seam for unit tests."""
    return SheetsRepository()


def _call_repository(callback: Callable[[SheetsRepository], ResultT]) -> ResultT:
    try:
        return callback(_repository())
    except SheetsRepositoryResponseError as exc:
        if exc.code == "EMPLOYEE_NOT_FOUND":
            raise EmployeeNotFoundError(exc.message) from exc
        if exc.code == "EMPLOYEE_CODE_EXISTS":
            raise EmployeeCodeExistsError(exc.message) from exc
        raise EmployeeServiceError(exc.message) from exc
    except (SheetsRepositoryConnectionError, SheetsRepositoryProtocolError, ValueError) as exc:
        raise EmployeeStorageUnavailableError(
            "Google Sheets persistence is currently unavailable"
        ) from exc


def _parse_timestamp(value: Any, field_name: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise EmployeeServiceError(
                f"Apps Script returned an invalid {field_name} timestamp"
            ) from exc
    else:
        raise EmployeeServiceError(
            f"Apps Script returned an invalid {field_name} timestamp"
        )
    if parsed.tzinfo is None:
        raise EmployeeServiceError(
            f"Apps Script returned a timezone-naive {field_name} timestamp"
        )
    return parsed


def _normalize_employee(record: dict[str, Any]) -> dict[str, Any]:
    try:
        return {
            "id": int(record["id"]),
            "employee_code": str(record["employee_code"]),
            "full_name": str(record["full_name"]),
            "active": bool(record["active"]),
            "created_at": _parse_timestamp(record["created_at"], "created_at"),
            "updated_at": _parse_timestamp(record["updated_at"], "updated_at"),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise EmployeeServiceError(
            "Apps Script returned an invalid employee record"
        ) from exc


def list_employees(
    *,
    page: int,
    page_size: int,
    active: bool | None,
    search: str | None,
) -> dict[str, Any]:
    """Return a filtered, paginated employee list from Google Sheets."""
    result = _call_repository(
        lambda repository: repository.list_employees(
            page=page,
            page_size=page_size,
            active=active,
            search=search,
        )
    )
    try:
        return {
            "items": [_normalize_employee(item) for item in result["items"]],
            "page": int(result["page"]),
            "page_size": int(result["page_size"]),
            "total": int(result["total"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise EmployeeServiceError(
            "Apps Script returned an invalid employee list"
        ) from exc


def create_employee(payload: EmployeeCreate) -> dict[str, Any]:
    """Create one employee through the idempotent Apps Script action."""
    record = _call_repository(
        lambda repository: repository.create_employee(
            employee_code=payload.employee_code,
            full_name=payload.full_name,
            active=payload.active,
        )
    )
    return _normalize_employee(record)


def get_employee(employee_id: int) -> dict[str, Any]:
    """Load one employee by its stable numeric ID."""
    record = _call_repository(
        lambda repository: repository.get_employee(employee_id)
    )
    return _normalize_employee(record)


def update_employee(employee_id: int, payload: EmployeeUpdate) -> dict[str, Any]:
    """Update the mutable employee fields through Apps Script."""
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    record = _call_repository(
        lambda repository: repository.update_employee(employee_id, changes)
    )
    return _normalize_employee(record)
