# Data Model — MySQL Design Contract

## 1. Nguyên tắc

Đây là contract dữ liệu được hiện thực trong `database/schema.sql` từ Giai đoạn
4. MySQL là nguồn dữ liệu chính; FastAPI tạo thời gian nghiệp vụ, mở transaction
và áp dụng rule. Tất cả thời gian lưu dạng `DATETIME(6)` theo quy ước ứng dụng
`Asia/Ho_Chi_Minh`.

- Primary key nội bộ: `BIGINT UNSIGNED AUTO_INCREMENT`.
- Public idempotency key: UUID v4 lưu `CHAR(36)`.
- Không xóa vật lý employee/device trong MVP; dùng cờ `active`.
- RFID access không bao giờ insert `attendance_events`.
- Google Sheets chỉ dùng `sync_queue` khi được bật.

## 2. Sơ đồ quan hệ

```mermaid
erDiagram
    EMPLOYEES ||--o{ FACE_PROFILES : has
    EMPLOYEES ||--o{ FINGERPRINT_CREDENTIALS : has
    EMPLOYEES ||--o{ RFID_CARDS : has
    EMPLOYEES ||--o{ ATTENDANCE_EVENTS : creates
    EMPLOYEES o|--o{ ACCESS_EVENTS : may_match
    DEVICES ||--o{ FINGERPRINT_CREDENTIALS : stores
    DEVICES ||--o{ ATTENDANCE_EVENTS : receives
    DEVICES ||--o{ ACCESS_EVENTS : receives
```

## 3. `employees`

**Mục đích:** hồ sơ nhân viên dùng chung cho face, fingerprint và RFID.

| Cột | Kiểu dự kiến | Null | Ràng buộc/Ghi chú |
| --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | Không | PK, auto increment. |
| `employee_code` | `VARCHAR(32)` | Không | Unique, code hiển thị ổn định. |
| `full_name` | `VARCHAR(150)` | Không | Tên đã trim. |
| `active` | `BOOLEAN` | Không | Default `TRUE`. |
| `created_at` | `DATETIME(6)` | Không | Thời gian server. |
| `updated_at` | `DATETIME(6)` | Không | Thời gian server khi cập nhật. |

- Unique: `uq_employees_employee_code(employee_code)`.
- Index: `idx_employees_active(active)`, tìm kiếm tên/code có thể bổ sung khi có
  dữ liệu thật.
- Quan hệ: một employee có nhiều credential/profile/event.

## 4. `devices`

**Mục đích:** registry và trạng thái gần nhất của ESP32.

| Cột | Kiểu dự kiến | Null | Ràng buộc/Ghi chú |
| --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | Không | PK, auto increment. |
| `device_id` | `VARCHAR(64)` | Không | Unique, khớp MQTT topic. |
| `name` | `VARCHAR(100)` | Không | Tên hiển thị. |
| `active` | `BOOLEAN` | Không | Default `TRUE`. |
| `last_seen_at` | `DATETIME(6)` | Có | Backend cập nhật từ heartbeat. |
| `firmware_version` | `VARCHAR(64)` | Có | Phiên bản device báo cáo. |
| `status` | `VARCHAR(16)` | Không | `ONLINE`, `OFFLINE`, `UNKNOWN`. |

- Unique: `uq_devices_device_id(device_id)`.
- Index: `idx_devices_status_active(status, active)`,
  `idx_devices_last_seen(last_seen_at)`.
- `device_id` là referenced key cho credential/event để contract giữ nguyên ID
  ngoài hệ thống.

## 5. `face_profiles`

**Mục đích:** embedding khuôn mặt được tạo từ ảnh enrollment; không lưu ảnh thô
trong bảng MVP.

| Cột | Kiểu dự kiến | Null | Ràng buộc/Ghi chú |
| --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | Không | PK, auto increment. |
| `employee_id` | `BIGINT UNSIGNED` | Không | FK tới `employees.id`. |
| `embedding` | `LONGBLOB` | Không | Vector đã serialize theo model. |
| `model_name` | `VARCHAR(100)` | Không | Tên/version model tạo embedding. |
| `active` | `BOOLEAN` | Không | Default `TRUE`. |
| `created_at` | `DATETIME(6)` | Không | Thời gian server. |

- FK: `employee_id → employees.id`, `ON DELETE RESTRICT`.
- Index: `idx_face_profiles_employee_active(employee_id, active)`,
  `idx_face_profiles_model_active(model_name, active)`.
- Có thể có nhiều profile/embedding cho một employee từ 3–5 ảnh enrollment.

## 6. `fingerprint_credentials`

**Mục đích:** ánh xạ template ID cục bộ của AS608 trên một device tới employee.

| Cột | Kiểu dự kiến | Null | Ràng buộc/Ghi chú |
| --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | Không | PK, auto increment. |
| `employee_id` | `BIGINT UNSIGNED` | Không | FK tới `employees.id`. |
| `device_id` | `VARCHAR(64)` | Không | FK tới `devices.device_id`. |
| `finger_id` | `SMALLINT UNSIGNED` | Không | ID template do AS608 trả về. |
| `active` | `BOOLEAN` | Không | Default `TRUE`. |

- FK: `employee_id → employees.id`, `device_id → devices.device_id`, đều
  `ON DELETE RESTRICT`.
- Unique bắt buộc: `uq_fingerprint_device_finger(device_id, finger_id)`.
- Index: `idx_fingerprint_employee_active(employee_id, active)`.

## 7. `rfid_cards`

**Mục đích:** thẻ được phép yêu cầu access; không dùng cho attendance.

| Cột | Kiểu dự kiến | Null | Ràng buộc/Ghi chú |
| --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | Không | PK, auto increment. |
| `employee_id` | `BIGINT UNSIGNED` | Không | FK tới `employees.id`. |
| `uid_normalized` | `VARCHAR(32)` | Không | Hex uppercase, không dấu cách/dấu phân cách. |
| `active` | `BOOLEAN` | Không | Default `TRUE`. |
| `created_at` | `DATETIME(6)` | Không | Thời gian server. |

- FK: `employee_id → employees.id`, `ON DELETE RESTRICT`.
- Unique bắt buộc: `uq_rfid_uid(uid_normalized)`.
- Index: `idx_rfid_employee_active(employee_id, active)`.

## 8. `attendance_events`

**Mục đích:** bản ghi CHECK_IN/CHECK_OUT được tạo bởi face hoặc fingerprint.

| Cột | Kiểu dự kiến | Null | Ràng buộc/Ghi chú |
| --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | Không | PK, auto increment. |
| `event_id` | `CHAR(36)` | Không | UUID unique, idempotency key. |
| `employee_id` | `BIGINT UNSIGNED` | Không | FK tới `employees.id`. |
| `device_id` | `VARCHAR(64)` | Không | FK tới `devices.device_id`. |
| `source` | `VARCHAR(16)` | Không | Chỉ `face` hoặc `fingerprint`. |
| `attendance_action` | `VARCHAR(16)` | Không | `CHECK_IN` hoặc `CHECK_OUT`. |
| `confidence` | `DECIMAL(6,5)` | Có | Face confidence; fingerprint để null. |
| `event_time` | `DATETIME(6)` | Không | Thời gian server quyết định. |
| `attendance_date` | `DATE` | Không | Ngày local do server suy ra từ `event_time`. |
| `late_minutes` | `SMALLINT UNSIGNED` | Không | Default 0. |
| `early_leave_minutes` | `SMALLINT UNSIGNED` | Không | Default 0. |
| `working_minutes` | `SMALLINT UNSIGNED` | Có | Chỉ có ở CHECK_OUT. |

- FK: `employee_id → employees.id`, `device_id → devices.device_id`,
  `ON DELETE RESTRICT`.
- Unique: `uq_attendance_event_id(event_id)`.
- Unique bảo vệ tối đa một action/ngày:
  `uq_attendance_daily_action(employee_id, attendance_date, attendance_action)`.
- Index: `idx_attendance_employee_time(employee_id, event_time)`,
  `idx_attendance_date_time(attendance_date, event_time)`,
  `idx_attendance_device_time(device_id, event_time)`.
- `attendance_date` là cột phục vụ constraint; service phải tạo nó cùng
  transaction từ timezone `Asia/Ho_Chi_Minh`.

### Transaction attendance

1. Kiểm tra `event_id`; nếu đã có, trả kết quả cũ.
2. Resolve employee/credential và kiểm tra employee active.
3. Khóa các row attendance của employee trong ngày bằng transaction.
4. Lấy event gần nhất của employee, không phân biệt source. Nếu khoảng cách dưới
   30 giây, trả `DUPLICATE_ATTENDANCE`.
5. Không có row → `CHECK_IN`; có một CHECK_IN → `CHECK_OUT`; đã đủ hai action →
   `ATTENDANCE_ALREADY_COMPLETED`.
6. Tính late/early/working bằng thời gian server và insert.
7. Unique constraint xử lý race condition còn lại; không tạo row trùng.

Duplicate 30 giây không thể biểu diễn an toàn chỉ bằng unique constraint nên là
nghiệp vụ transaction của FastAPI.

## 9. `access_events`

**Mục đích:** audit mọi lần quét RFID, bao gồm thẻ không tồn tại hoặc inactive.

| Cột | Kiểu dự kiến | Null | Ràng buộc/Ghi chú |
| --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | Không | PK, auto increment. |
| `event_id` | `CHAR(36)` | Không | UUID unique, idempotency key. |
| `employee_id` | `BIGINT UNSIGNED` | Có | Null khi UID không ánh xạ được. |
| `device_id` | `VARCHAR(64)` | Không | FK tới `devices.device_id`. |
| `uid_normalized` | `VARCHAR(32)` | Không | UID được normalize kể cả khi invalid. |
| `result` | `VARCHAR(16)` | Không | `GRANTED` hoặc `DENIED`. |
| `reason` | `VARCHAR(64)` | Không | Ví dụ `RFID_NOT_FOUND`, `RFID_INACTIVE`. |
| `event_time` | `DATETIME(6)` | Không | Thời gian server. |
| `command_id` | `CHAR(36)` | Có | Door command nếu access được cấp. |
| `execution_status` | `VARCHAR(16)` | Có | `PUBLISHED`, `ACCEPTED`, `COMPLETED`, `REJECTED`, `FAILED`. |

- FK: `employee_id → employees.id` với `ON DELETE RESTRICT` khi có giá trị;
  `device_id → devices.device_id` với `ON DELETE RESTRICT`.
- Unique: `uq_access_event_id(event_id)`, `uq_access_command_id(command_id)`
  (MySQL cho phép nhiều `NULL`).
- Index: `idx_access_device_time(device_id, event_time)`,
  `idx_access_employee_time(employee_id, event_time)`,
  `idx_access_result_time(result, event_time)`,
  `idx_access_uid_time(uid_normalized, event_time)`.
- Thẻ không tồn tại vẫn insert `DENIED`, `employee_id = NULL`, không tạo door
  command và không ghi attendance.

## 10. `sync_queue` (tùy chọn)

**Mục đích:** outbox cho Google Sheets một chiều; chỉ tạo khi
`ENABLE_GOOGLE_SHEETS=true`.

| Cột | Kiểu dự kiến | Null | Ràng buộc/Ghi chú |
| --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | Không | PK, auto increment. |
| `event_type` | `VARCHAR(32)` | Không | `ATTENDANCE` hoặc `ACCESS`. |
| `event_id` | `CHAR(36)` | Không | Unique; tham chiếu logic tới event nguồn. |
| `payload_json` | `JSON` | Không | Snapshot cần ghi ra Sheets. |
| `status` | `VARCHAR(16)` | Không | `PENDING`, `PROCESSING`, `DONE`, `FAILED`. |
| `attempts` | `SMALLINT UNSIGNED` | Không | Default 0. |
| `next_retry_at` | `DATETIME(6)` | Có | Thời điểm retry. |
| `last_error` | `VARCHAR(500)` | Có | Thông báo rút gọn, không chứa credential. |

- Unique: `uq_sync_queue_event_id(event_id)`.
- Index: `idx_sync_queue_ready(status, next_retry_at)`.
- Row queue được tạo trong cùng transaction với event nguồn. Lỗi worker Sheets
  không rollback hoặc sửa dữ liệu nghiệp vụ đã commit.

## 11. Ràng buộc xuyên bảng

- `employee_code`, `event_id`, `(device_id, finger_id)` và `uid_normalized` phải
  unique như mô tả trên.
- Tối đa một CHECK_IN và một CHECK_OUT mỗi employee/ngày được bảo vệ bởi service
  transaction và unique daily-action.
- Duplicate 30 giây áp dụng cùng employee xuyên `face` và `fingerprint`.
- Server quyết định `event_time`; timestamp device chỉ dùng chẩn đoán.
- RFID chỉ ghi `access_events`; kể cả access hợp lệ cũng không ghi attendance.
- Invalid RFID phải được audit với `employee_id` nullable và kết quả `DENIED`.
