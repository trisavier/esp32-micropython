-- V1 uses the same column names as the source workbook. All business dates
-- use Vietnam local time. Audit rows and prior enrollments are retained.
CREATE TABLE employees (
    employee_id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_code TEXT NOT NULL COLLATE NOCASE UNIQUE,
    full_name TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0,1)),
    active_face_enrollment_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE devices (
    device_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0,1)),
    last_seen_at TEXT,
    firmware_version TEXT,
    status TEXT NOT NULL
);

CREATE TABLE face_profiles (
    profile_id TEXT PRIMARY KEY NOT NULL,
    enrollment_id TEXT NOT NULL,
    employee_id INTEGER NOT NULL REFERENCES employees(employee_id),
    profile_index INTEGER NOT NULL,
    embedding_base64 TEXT NOT NULL,
    model_name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    drive_file_id TEXT,
    UNIQUE(enrollment_id, profile_index)
);
CREATE INDEX face_employee ON face_profiles(employee_id, enrollment_id, model_name);

CREATE TABLE fingerprint_credentials (
    credential_id TEXT PRIMARY KEY NOT NULL,
    employee_id INTEGER NOT NULL REFERENCES employees(employee_id),
    device_id TEXT NOT NULL REFERENCES devices(device_id),
    finger_id INTEGER NOT NULL CHECK (finger_id BETWEEN 0 AND 999),
    active INTEGER NOT NULL CHECK (active IN (0,1)),
    created_at TEXT NOT NULL,
    UNIQUE(device_id, finger_id)
);

CREATE TABLE attendance_events (
    event_id TEXT PRIMARY KEY NOT NULL,
    employee_id INTEGER NOT NULL REFERENCES employees(employee_id),
    device_id TEXT NOT NULL REFERENCES devices(device_id),
    source TEXT NOT NULL,
    attendance_action TEXT NOT NULL CHECK (attendance_action IN ('CHECK_IN','CHECK_OUT')),
    confidence REAL,
    event_time TEXT NOT NULL,
    attendance_date TEXT NOT NULL,
    late_minutes INTEGER NOT NULL,
    early_leave_minutes INTEGER NOT NULL,
    working_minutes INTEGER,
    UNIQUE(employee_id, attendance_date, attendance_action)
);
CREATE INDEX attendance_employee_time ON attendance_events(employee_id, event_time DESC);
CREATE INDEX attendance_time ON attendance_events(event_time DESC);
CREATE INDEX attendance_by_day ON attendance_events(attendance_date, event_time DESC);

-- A rejected attempt can originate from an unregistered device or finger.
CREATE TABLE access_events (
    event_id TEXT PRIMARY KEY NOT NULL,
    employee_id INTEGER REFERENCES employees(employee_id),
    device_id TEXT NOT NULL,
    uid_normalized TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ('GRANTED','DENIED')),
    reason TEXT NOT NULL,
    event_time TEXT NOT NULL,
    command_id TEXT,
    execution_status TEXT NOT NULL
);
CREATE INDEX access_time ON access_events(event_time DESC);
CREATE INDEX access_employee_time ON access_events(employee_id, event_time DESC);

CREATE TABLE request_log (
    request_id TEXT PRIMARY KEY NOT NULL,
    action TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
PRAGMA user_version = 1;
