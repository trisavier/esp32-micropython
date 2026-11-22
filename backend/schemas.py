"""Pydantic request and response schemas through Stage 8."""

from __future__ import annotations

from datetime import date, datetime
from typing import Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


DataT = TypeVar("DataT")


class ApiError(BaseModel):
    """Stable error body defined by the REST contract."""

    code: str
    message: str


class ApiResponse(BaseModel, Generic[DataT]):
    """Common success/error envelope for versioned endpoints."""

    success: bool
    data: DataT | None
    error: ApiError | None


class HealthData(BaseModel):
    status: str
    service: str


class EmployeeBase(BaseModel):
    """Shared employee fields and normalization rules."""

    employee_code: str = Field(min_length=1, max_length=32)
    full_name: str = Field(min_length=1, max_length=150)
    active: bool = True

    @field_validator("employee_code", "full_name", mode="before")
    @classmethod
    def strip_required_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class EmployeeCreate(EmployeeBase):
    """Payload accepted by ``POST /api/v1/employees``."""


class EmployeeUpdate(BaseModel):
    """Fields that may be changed in the MVP."""

    full_name: str | None = Field(default=None, min_length=1, max_length=150)
    active: bool | None = None

    @field_validator("full_name", mode="before")
    @classmethod
    def strip_optional_name(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @model_validator(mode="after")
    def require_at_least_one_value(self) -> "EmployeeUpdate":
        if self.full_name is None and self.active is None:
            raise ValueError("at least one of full_name or active is required")
        return self


class Employee(EmployeeBase):
    """Employee representation returned by the REST contract."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    updated_at: datetime


class EmployeeList(BaseModel):
    items: list[Employee]
    page: int
    page_size: int
    total: int


AttendanceSource = Literal["face", "fingerprint"]
AttendanceAction = Literal["CHECK_IN", "CHECK_OUT"]


class AttendanceEventInput(BaseModel):
    """Validated input shared by future face and fingerprint integrations."""

    event_id: UUID
    employee_id: int = Field(gt=0)
    device_id: str = Field(min_length=1, max_length=64)
    source: AttendanceSource
    confidence: float | None = Field(default=None, ge=0, le=1)

    @field_validator("event_id")
    @classmethod
    def require_uuid_v4(cls, value: UUID) -> UUID:
        if value.version != 4:
            raise ValueError("event_id must be a UUID v4")
        return value

    @field_validator("device_id", mode="before")
    @classmethod
    def strip_device_id(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @model_validator(mode="after")
    def validate_source_confidence(self) -> "AttendanceEventInput":
        if self.source == "face" and self.confidence is None:
            raise ValueError("confidence is required for face attendance")
        if self.source == "fingerprint" and self.confidence is not None:
            raise ValueError("confidence must be null for fingerprint attendance")
        return self


class AttendanceEmployee(BaseModel):
    id: int
    employee_code: str
    full_name: str


class AttendanceResult(BaseModel):
    """Result returned to face/fingerprint adapters after persistence."""

    event_id: str
    employee: AttendanceEmployee
    device_id: str
    source: AttendanceSource
    attendance_action: AttendanceAction
    confidence: float | None
    event_time: datetime
    late_minutes: int
    early_leave_minutes: int
    working_minutes: int | None


class AttendanceRecord(BaseModel):
    """One history item returned by ``GET /api/v1/attendance``."""

    event_id: str
    employee_id: int
    device_id: str
    source: AttendanceSource
    attendance_action: AttendanceAction
    confidence: float | None
    event_time: datetime
    late_minutes: int
    early_leave_minutes: int
    working_minutes: int | None


class AttendanceList(BaseModel):
    items: list[AttendanceRecord]
    page: int
    page_size: int
    total: int


AccessResult = Literal["GRANTED", "DENIED"]


class AccessEmployee(BaseModel):
    id: int
    employee_code: str
    full_name: str


class AccessRecord(BaseModel):
    """One fingerprint access decision returned by ``GET /api/v1/access-events``."""

    event_id: str
    employee_id: int | None
    employee: AccessEmployee | None
    device_id: str
    finger_id: int
    access_result: AccessResult
    reason: str
    event_time: datetime
    door_action: Literal["UNLOCK", "KEEP_LOCKED"]
    execution_status: str


class AccessList(BaseModel):
    items: list[AccessRecord]
    page: int
    page_size: int
    total: int


class FingerprintCredentialBind(BaseModel):
    """Bind an already-enrolled AS608 template slot to an employee."""

    employee_id: int = Field(gt=0)
    device_id: str = Field(min_length=3, max_length=64)
    finger_id: int = Field(ge=0, le=999)

    @field_validator("device_id", mode="before")
    @classmethod
    def strip_fingerprint_device_id(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class FingerprintCredential(BaseModel):
    credential_id: UUID
    employee_id: int
    device_id: str
    finger_id: int
    active: bool
    created_at: datetime


class FingerprintScanPayload(BaseModel):
    finger_id: int = Field(ge=0, le=999)


class FingerprintEnrollCommandInput(BaseModel):
    """Payload for remote enrollment into one explicit AS608 template slot."""

    finger_id: int = Field(ge=0, le=999)


class FingerprintAccessEvent(BaseModel):
    """MQTT fingerprint access request validated before authorization."""

    schema_version: Literal["1.0"]
    event_id: UUID
    correlation_id: UUID
    device_id: str = Field(min_length=3, max_length=64)
    source: Literal["fingerprint"]
    uptime_ms: int = Field(ge=0)
    timestamp: datetime | None = None
    action: Literal["ACCESS_REQUEST"]
    payload: FingerprintScanPayload

    @field_validator("event_id", "correlation_id")
    @classmethod
    def require_fingerprint_uuid_v4(cls, value: UUID) -> UUID:
        if value.version != 4:
            raise ValueError("event_id and correlation_id must be UUID v4")
        return value

    @field_validator("device_id", mode="before")
    @classmethod
    def normalize_fingerprint_device_id(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class AttendanceHistoryFilters(BaseModel):
    """Normalized filters passed from the route to the service."""

    date_from: date | None = None
    date_to: date | None = None
    employee_id: int | None = Field(default=None, gt=0)
    device_id: str | None = Field(default=None, max_length=64)
    source: AttendanceSource | None = None
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)

    @field_validator("device_id", mode="before")
    @classmethod
    def strip_optional_device_id(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @model_validator(mode="after")
    def validate_date_range(self) -> "AttendanceHistoryFilters":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must be on or before date_to")
        return self


class AccessHistoryFilters(BaseModel):
    """Normalized filters passed to the fingerprint access history service."""

    date_from: date | None = None
    date_to: date | None = None
    employee_id: int | None = Field(default=None, gt=0)
    device_id: str | None = Field(default=None, max_length=64)
    access_result: AccessResult | None = None
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)

    @field_validator("device_id", mode="before")
    @classmethod
    def strip_access_device_id(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @model_validator(mode="after")
    def validate_access_date_range(self) -> "AccessHistoryFilters":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must be on or before date_to")
        return self


class FaceRecognitionMetadata(BaseModel):
    """Multipart metadata accepted by the face recognition endpoint."""

    device_id: str = Field(min_length=1, max_length=64)
    event_id: UUID
    correlation_id: UUID

    @field_validator("device_id", mode="before")
    @classmethod
    def strip_face_device_id(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("event_id", "correlation_id")
    @classmethod
    def require_face_uuid_v4(cls, value: UUID) -> UUID:
        if value.version != 4:
            raise ValueError("event_id and correlation_id must be UUID v4")
        return value


class FaceEnrollmentResult(BaseModel):
    employee_id: int
    model_name: str
    accepted_images: int
    profile_active: bool


class FaceDeleteResult(BaseModel):
    employee_id: int
    deleted_profiles: int
