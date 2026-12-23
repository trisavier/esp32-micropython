"""Local administration of attendance and employee records in SQLite."""
from __future__ import annotations

from collections import deque
from datetime import date, datetime
import hashlib
import hmac
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
from time import monotonic
from typing import Literal

from fastapi import Depends, Path as ApiPath, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr

from backend.face_service import clear_face_event_cache, clear_face_profile_cache, discard_face_events
from backend.sqlite_repository import LOCAL_TZ, SQLiteRepository
from backend.sqlite_reset import ResetError, delete_employee, reset_today
from backend.storage import get_repository


_AUTH_LOCK = Lock()
_FAILURES: deque[float] = deque()
_ADMIN_FILE = ".attendance-admin-v1"


class AdminPassword(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: SecretStr = Field(max_length=128)


class ResetTodayRequest(AdminPassword):
    employee_id: int = Field(gt=0, strict=True)
    attendance_date: date
    scope: Literal["CHECK_OUT", "ALL"]
    event_ids: list[str] = Field(min_length=1, max_length=2)


class DeleteEmployeeRequest(AdminPassword):
    employee_code: str = Field(min_length=1, max_length=32)
    updated_at: AwareDatetime


def local_repository(request: Request, response: Response) -> SQLiteRepository:
    """The embedded report runs on the API origin. Never accept LAN or proxy requests."""
    host = request.headers.get("host", "").lower()
    origin = request.headers.get("origin")
    if (
        not request.client or request.client.host not in {"127.0.0.1", "::1"}
        or not re.fullmatch(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?", host)
        or any(key in request.headers for key in ("forwarded", "x-forwarded-for", "x-forwarded-host"))
        or (origin is not None and origin != f"{request.url.scheme}://{host}")
        or request.headers.get("x-attendance-admin") != "1"
    ):
        raise ResetError("LOCAL_ONLY", "Hãy mở trang quản trị trên máy chủ qua 127.0.0.1 hoặc localhost.", 403)
    response.headers["Cache-Control"] = "no-store"
    repo = get_repository()
    if not isinstance(repo, SQLiteRepository):
        raise ResetError("SQLITE_REQUIRED", "Thao tác quản trị này chỉ áp dụng cho SQLite.", 409)
    return repo


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 600_000, dklen=32)


def _read_verifier(path: Path) -> bytes | None:
    try:
        value = path.read_bytes()
        if len(value) != 48:
            raise ValueError("Invalid verifier")
        return value
    except FileNotFoundError:
        return None
    except (ValueError, OSError) as exc:
        raise ResetError("ADMIN_STORAGE", "Không đọc được cấu hình quản trị trên máy chủ.", 503) from exc


def _set_password(path: Path, password: str) -> None:
    if not 10 <= len(password) <= 128 or not password.strip():
        raise ResetError("INVALID_PASSWORD", "Đặt mật khẩu từ 10 đến 128 ký tự.", 422)
    with _AUTH_LOCK:
        if path.exists():
            raise ResetError("ADMIN_CONFIGURED", "Máy này đã có mật khẩu quản trị.", 409)
        salt = os.urandom(16)
        verifier = salt + _derive(password, salt)
        temporary = None
        try:
            # Publish only complete files and never replace an existing password.
            with NamedTemporaryFile(dir=path.parent, delete=False) as staged:
                temporary = Path(staged.name)
                staged.write(verifier)
                staged.flush()
                os.fsync(staged.fileno())
            os.link(temporary, path)
        except FileExistsError as exc:
            raise ResetError("ADMIN_CONFIGURED", "Máy này đã có mật khẩu quản trị.", 409) from exc
        except OSError as exc:
            raise ResetError("ADMIN_STORAGE", "Không lưu được mật khẩu quản trị.", 503) from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        _FAILURES.clear()


def _authenticate(path: Path, password: str) -> None:
    with _AUTH_LOCK:
        saved = _read_verifier(path)
        if saved is None:
            raise ResetError("ADMIN_NOT_CONFIGURED", "Cần đặt mật khẩu quản trị trước khi xóa.", 409)
        now = monotonic()
        while _FAILURES and now - _FAILURES[0] >= 60:
            _FAILURES.popleft()
        if len(_FAILURES) >= 5:
            raise ResetError("TOO_MANY_ATTEMPTS", "Nhập sai nhiều lần. Hãy thử lại sau 60 giây.", 429)
        if not hmac.compare_digest(_derive(password, saved[:16]), saved[16:]):
            _FAILURES.append(now)
            raise ResetError("INVALID_ADMIN_PASSWORD", "Mật khẩu quản trị chưa đúng.", 401)
        _FAILURES.clear()


def admin_status(repo: SQLiteRepository = Depends(local_repository)):
    return {"success": True, "error": None, "data": {
        "configured": _read_verifier(repo.path.parent / _ADMIN_FILE) is not None,
        "today": datetime.now(LOCAL_TZ).date().isoformat(),
    }}


def admin_setup(body: AdminPassword, repo: SQLiteRepository = Depends(local_repository)):
    _set_password(repo.path.parent / _ADMIN_FILE, body.password.get_secret_value())
    return {"success": True, "error": None, "data": {"configured": True}}


def remove_employee(
    body: DeleteEmployeeRequest,
    employee_id: int = ApiPath(gt=0, le=2**63 - 1),
    repo: SQLiteRepository = Depends(local_repository),
):
    """Remove the confirmed employee from active enrollment and access."""
    _authenticate(repo.path.parent / _ADMIN_FILE, body.password.get_secret_value())
    result = delete_employee(
        repo, employee_id=employee_id, employee_code=body.employee_code, updated_at=body.updated_at,
    )
    clear_face_profile_cache()
    clear_face_event_cache()
    return {"success": True, "error": None, "data": result}


def reset_employee_today(body: ResetTodayRequest, repo: SQLiteRepository = Depends(local_repository)):
    _authenticate(repo.path.parent / _ADMIN_FILE, body.password.get_secret_value())
    result = reset_today(
        repo, employee_id=body.employee_id, attendance_date=body.attendance_date,
        scope=body.scope, event_ids=body.event_ids,
    )
    discard_face_events(result["deleted_ids"])
    return {"success": True, "error": None, "data": {
        "deleted_count": result["deleted_count"], "backup_file": result["backup_file"],
    }}
