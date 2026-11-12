-- Smart Attendance MVP schema for MySQL 8.0+.
-- Safe to run repeatedly: it never drops tables or deletes existing rows.

CREATE DATABASE IF NOT EXISTS smart_attendance
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_0900_ai_ci;

USE smart_attendance;

CREATE TABLE IF NOT EXISTS employees (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    employee_code VARCHAR(32) NOT NULL,
    full_name VARCHAR(150) NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        ON UPDATE CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    CONSTRAINT uq_employees_employee_code UNIQUE (employee_code),
    INDEX idx_employees_active (active),
    CONSTRAINT chk_employees_code_not_blank CHECK (CHAR_LENGTH(TRIM(employee_code)) > 0),
    CONSTRAINT chk_employees_name_not_blank CHECK (CHAR_LENGTH(TRIM(full_name)) > 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS devices (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    device_id VARCHAR(64) NOT NULL,
    name VARCHAR(100) NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    last_seen_at DATETIME(6) NULL,
    firmware_version VARCHAR(64) NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN',
    PRIMARY KEY (id),
    CONSTRAINT uq_devices_device_id UNIQUE (device_id),
    INDEX idx_devices_status_active (status, active),
    INDEX idx_devices_last_seen (last_seen_at),
    CONSTRAINT chk_devices_status CHECK (status IN ('ONLINE', 'OFFLINE', 'UNKNOWN')),
    CONSTRAINT chk_devices_id_not_blank CHECK (CHAR_LENGTH(TRIM(device_id)) > 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS face_profiles (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    employee_id BIGINT UNSIGNED NOT NULL,
    embedding LONGBLOB NOT NULL,
    model_name VARCHAR(100) NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    INDEX idx_face_profiles_employee_active (employee_id, active),
    INDEX idx_face_profiles_model_active (model_name, active),
    CONSTRAINT fk_face_profiles_employee
        FOREIGN KEY (employee_id) REFERENCES employees (id)
        ON UPDATE CASCADE ON DELETE RESTRICT
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS fingerprint_credentials (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    employee_id BIGINT UNSIGNED NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    finger_id SMALLINT UNSIGNED NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY (id),
    CONSTRAINT uq_fingerprint_device_finger UNIQUE (device_id, finger_id),
    INDEX idx_fingerprint_employee_active (employee_id, active),
    CONSTRAINT fk_fingerprint_employee
        FOREIGN KEY (employee_id) REFERENCES employees (id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fk_fingerprint_device
        FOREIGN KEY (device_id) REFERENCES devices (device_id)
        ON UPDATE CASCADE ON DELETE RESTRICT
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS rfid_cards (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    employee_id BIGINT UNSIGNED NOT NULL,
    uid_normalized VARCHAR(32) NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    CONSTRAINT uq_rfid_uid UNIQUE (uid_normalized),
    INDEX idx_rfid_employee_active (employee_id, active),
    CONSTRAINT chk_rfid_uid_format CHECK (
        BINARY uid_normalized = BINARY UPPER(uid_normalized)
        AND uid_normalized REGEXP '^[0-9A-F]+$'
    ),
    CONSTRAINT fk_rfid_employee
        FOREIGN KEY (employee_id) REFERENCES employees (id)
        ON UPDATE CASCADE ON DELETE RESTRICT
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS attendance_events (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    event_id CHAR(36) NOT NULL,
    employee_id BIGINT UNSIGNED NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    source VARCHAR(16) NOT NULL,
    attendance_action VARCHAR(16) NOT NULL,
    confidence DECIMAL(6,5) NULL,
    event_time DATETIME(6) NOT NULL,
    attendance_date DATE NOT NULL,
    late_minutes SMALLINT UNSIGNED NOT NULL DEFAULT 0,
    early_leave_minutes SMALLINT UNSIGNED NOT NULL DEFAULT 0,
    working_minutes SMALLINT UNSIGNED NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_attendance_event_id UNIQUE (event_id),
    CONSTRAINT uq_attendance_daily_action
        UNIQUE (employee_id, attendance_date, attendance_action),
    INDEX idx_attendance_employee_time (employee_id, event_time),
    INDEX idx_attendance_date_time (attendance_date, event_time),
    INDEX idx_attendance_device_time (device_id, event_time),
    CONSTRAINT chk_attendance_source CHECK (source IN ('face', 'fingerprint')),
    CONSTRAINT chk_attendance_action CHECK (
        attendance_action IN ('CHECK_IN', 'CHECK_OUT')
    ),
    CONSTRAINT chk_attendance_confidence CHECK (
        confidence IS NULL OR (confidence >= 0 AND confidence <= 1)
    ),
    CONSTRAINT chk_attendance_working_minutes CHECK (
        (attendance_action = 'CHECK_IN' AND working_minutes IS NULL)
        OR attendance_action = 'CHECK_OUT'
    ),
    CONSTRAINT fk_attendance_employee
        FOREIGN KEY (employee_id) REFERENCES employees (id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fk_attendance_device
        FOREIGN KEY (device_id) REFERENCES devices (device_id)
        ON UPDATE CASCADE ON DELETE RESTRICT
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS access_events (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    event_id CHAR(36) NOT NULL,
    employee_id BIGINT UNSIGNED NULL,
    device_id VARCHAR(64) NOT NULL,
    uid_normalized VARCHAR(32) NOT NULL,
    result VARCHAR(16) NOT NULL,
    reason VARCHAR(64) NOT NULL,
    event_time DATETIME(6) NOT NULL,
    command_id CHAR(36) NULL,
    execution_status VARCHAR(16) NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_access_event_id UNIQUE (event_id),
    CONSTRAINT uq_access_command_id UNIQUE (command_id),
    INDEX idx_access_device_time (device_id, event_time),
    INDEX idx_access_employee_time (employee_id, event_time),
    INDEX idx_access_result_time (result, event_time),
    INDEX idx_access_uid_time (uid_normalized, event_time),
    CONSTRAINT chk_access_result CHECK (result IN ('GRANTED', 'DENIED')),
    CONSTRAINT chk_access_execution_status CHECK (
        execution_status IS NULL
        OR execution_status IN ('PUBLISHED', 'ACCEPTED', 'COMPLETED', 'REJECTED', 'FAILED')
    ),
    CONSTRAINT chk_access_uid_format CHECK (
        BINARY uid_normalized = BINARY UPPER(uid_normalized)
        AND uid_normalized REGEXP '^[0-9A-F]+$'
    ),
    CONSTRAINT fk_access_employee
        FOREIGN KEY (employee_id) REFERENCES employees (id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fk_access_device
        FOREIGN KEY (device_id) REFERENCES devices (device_id)
        ON UPDATE CASCADE ON DELETE RESTRICT
) ENGINE=InnoDB;

-- Optional outbox used only if one-way Google Sheets synchronization is enabled.
CREATE TABLE IF NOT EXISTS sync_queue (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    event_type VARCHAR(32) NOT NULL,
    event_id CHAR(36) NOT NULL,
    payload_json JSON NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'PENDING',
    attempts SMALLINT UNSIGNED NOT NULL DEFAULT 0,
    next_retry_at DATETIME(6) NULL,
    last_error VARCHAR(500) NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_sync_queue_event_id UNIQUE (event_id),
    INDEX idx_sync_queue_ready (status, next_retry_at),
    CONSTRAINT chk_sync_queue_event_type CHECK (
        event_type IN ('ATTENDANCE', 'ACCESS')
    ),
    CONSTRAINT chk_sync_queue_status CHECK (
        status IN ('PENDING', 'PROCESSING', 'DONE', 'FAILED')
    )
) ENGINE=InnoDB;

-- Minimal deterministic demo seed. Face embeddings and event history are not faked.
INSERT IGNORE INTO employees (employee_code, full_name, active) VALUES
    ('NV001', 'Nguyen Van An', TRUE),
    ('NV002', 'Tran Thi Binh', TRUE),
    ('NV003', 'Le Minh Chau', TRUE);

INSERT IGNORE INTO devices (
    device_id,
    name,
    active,
    firmware_version,
    status
) VALUES (
    'esp32-s3-cam-01',
    'Main Door Device',
    TRUE,
    'micropython-camera-api-v0.5.0',
    'UNKNOWN'
);

INSERT IGNORE INTO fingerprint_credentials (
    employee_id,
    device_id,
    finger_id,
    active
)
SELECT id, 'esp32-s3-cam-01', 1, TRUE
FROM employees WHERE employee_code = 'NV001';

INSERT IGNORE INTO fingerprint_credentials (
    employee_id,
    device_id,
    finger_id,
    active
)
SELECT id, 'esp32-s3-cam-01', 2, TRUE
FROM employees WHERE employee_code = 'NV002';

INSERT IGNORE INTO fingerprint_credentials (
    employee_id,
    device_id,
    finger_id,
    active
)
SELECT id, 'esp32-s3-cam-01', 3, TRUE
FROM employees WHERE employee_code = 'NV003';

INSERT IGNORE INTO rfid_cards (employee_id, uid_normalized, active)
SELECT id, '04A1B2C3', TRUE
FROM employees WHERE employee_code = 'NV001';

INSERT IGNORE INTO rfid_cards (employee_id, uid_normalized, active)
SELECT id, '04D4E5F6', TRUE
FROM employees WHERE employee_code = 'NV002';

INSERT IGNORE INTO rfid_cards (employee_id, uid_normalized, active)
SELECT id, '04778899', TRUE
FROM employees WHERE employee_code = 'NV003';
