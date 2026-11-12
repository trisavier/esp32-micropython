"""Employee persistence service used by REST routes in Stage 4."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from mysql.connector import IntegrityError

from backend.database import database_cursor
from backend.schemas import EmployeeCreate, EmployeeUpdate


VIETNAM_TIMEZONE = timezone(timedelta(hours=7))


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


def _with_timezone(row: dict[str, Any]) -> dict[str, Any]:
    """Attach the contract timezone to MySQL ``DATETIME`` values."""
    normalized = dict(row)
    for field_name in ("created_at", "updated_at"):
        value = normalized.get(field_name)
        if isinstance(value, datetime) and value.tzinfo is None:
            normalized[field_name] = value.replace(tzinfo=VIETNAM_TIMEZONE)
    return normalized


def _select_employee(cursor: Any, employee_id: int) -> dict[str, Any]:
    cursor.execute(
        """
        SELECT id, employee_code, full_name, active, created_at, updated_at
        FROM employees
        WHERE id = %s
        """,
        (employee_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise EmployeeNotFoundError(f"Employee {employee_id} does not exist")
    return _with_timezone(row)


def list_employees(
    *,
    page: int,
    page_size: int,
    active: bool | None,
    search: str | None,
) -> dict[str, Any]:
    """Return a filtered, paginated employee list."""
    where_clauses: list[str] = []
    parameters: list[Any] = []

    if active is not None:
        where_clauses.append("active = %s")
        parameters.append(active)
    if search and search.strip():
        where_clauses.append("(employee_code LIKE %s OR full_name LIKE %s)")
        search_term = f"%{search.strip()}%"
        parameters.extend((search_term, search_term))

    where_sql = " WHERE " + " AND ".join(where_clauses) if where_clauses else ""
    offset = (page - 1) * page_size

    with database_cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) AS total FROM employees{where_sql}", parameters)
        total = int(cursor.fetchone()["total"])
        cursor.execute(
            """
            SELECT id, employee_code, full_name, active, created_at, updated_at
            FROM employees
            """
            + where_sql
            + " ORDER BY employee_code ASC LIMIT %s OFFSET %s",
            [*parameters, page_size, offset],
        )
        items = [_with_timezone(row) for row in cursor.fetchall()]

    return {"items": items, "page": page, "page_size": page_size, "total": total}


def create_employee(payload: EmployeeCreate) -> dict[str, Any]:
    """Insert one employee and return the committed representation."""
    try:
        with database_cursor(commit=True) as cursor:
            cursor.execute(
                """
                INSERT INTO employees (employee_code, full_name, active)
                VALUES (%s, %s, %s)
                """,
                (payload.employee_code, payload.full_name, payload.active),
            )
            employee_id = int(cursor.lastrowid)
            return _select_employee(cursor, employee_id)
    except IntegrityError as exc:
        if exc.errno == 1062:
            raise EmployeeCodeExistsError(
                f"Employee code {payload.employee_code!r} already exists"
            ) from exc
        raise


def get_employee(employee_id: int) -> dict[str, Any]:
    """Load one employee by internal ID."""
    with database_cursor() as cursor:
        return _select_employee(cursor, employee_id)


def update_employee(employee_id: int, payload: EmployeeUpdate) -> dict[str, Any]:
    """Update only the mutable MVP employee fields in one transaction."""
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    assignments: list[str] = []
    parameters: list[Any] = []

    if "full_name" in changes:
        assignments.append("full_name = %s")
        parameters.append(changes["full_name"])
    if "active" in changes:
        assignments.append("active = %s")
        parameters.append(changes["active"])

    with database_cursor(commit=True) as cursor:
        cursor.execute(
            f"UPDATE employees SET {', '.join(assignments)} WHERE id = %s",
            [*parameters, employee_id],
        )
        return _select_employee(cursor, employee_id)
