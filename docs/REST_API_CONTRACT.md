# REST API Contract — v1

> Trạng thái hiện tại: face dùng cho attendance, fingerprint dùng cho access qua
> MQTT, còn RC522 được tạm hoãn. REST chỉ có route bind fingerprint credential;
> quyết định mở cửa không được expose thành REST command từ xa.

## Giao diện web và quản trị tại máy chủ

Chạy `.\run-smart-attendance.cmd`. FastAPI phục vụ HTML và API tại
`http://127.0.0.1:8000`. Các trang HTML nằm ngoài tiền tố `/api/v1`.

| Đường dẫn | Chức năng |
| --- | --- |
| `GET /attendance-report` | Báo cáo chấm công và lịch sử ra vào. |
| `GET /face-enrollment` | Đăng ký nhân viên, khuôn mặt và vân tay. |
| `GET /camera-preview` | Căn chỉnh camera. |
| `GET /face-test` | Kiểm tra nhận diện. |

Trên SQLite, bảng tổng hợp `/attendance-report?view=summary` gọi các API bên
dưới từ máy chủ cục bộ với header `X-Attendance-Admin: 1`.

| Đường dẫn | Chức năng |
| --- | --- |
| `GET /api/v1/attendance/admin-status` | Trả về `configured` và `today` theo UTC+7. |
| `POST /api/v1/attendance/admin-setup` | Nhận `password` dài 10–128 ký tự để tạo mật khẩu lần đầu. |
| `POST /api/v1/attendance/reset-today` | Nhận `password`, `employee_id`, `attendance_date`, `scope` và `event_ids`. Trả về `deleted_count` và `backup_file`. |

`scope` là `CHECK_OUT` hoặc `ALL`. Gửi đủ mã sự kiện của nhân viên trong ngày
cho cả hai lựa chọn. Nếu dữ liệu đã thay đổi, API từ chối với HTTP 409.
Xem [sao lưu và khôi phục](SQLITE.md).

## 1. Quy ước chung

- Base path: `/api/v1`.
- JSON dùng UTF-8 và `Content-Type: application/json`, trừ endpoint upload ảnh
  dùng `multipart/form-data`.
- ID nội bộ nhân viên là số nguyên dương; `device_id` là chuỗi ổn định theo quy
  tắc trong `MQTT_CONTRACT.md`.
- Timestamp là ISO 8601 có timezone, ví dụ `2026-11-06T08:05:00+07:00`.
- Thời gian nghiệp vụ do server ở timezone `Asia/Ho_Chi_Minh` quyết định.
- List endpoint dùng `page` mặc định 1 và `page_size` mặc định 20, tối đa 100.
- Route chỉ validate/serialize và gọi service; không đặt nghiệp vụ trong route.

Response thành công:

```json
{
  "success": true,
  "data": {},
  "error": null
}
```

Response lỗi:

```json
{
  "success": false,
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "full_name is required"
  }
}
```

## 2. Error codes

| Code | HTTP đề xuất | Ý nghĩa |
| --- | ---: | --- |
| `VALIDATION_ERROR` | 422 | Path, query, JSON hoặc multipart không hợp lệ. |
| `EMPLOYEE_NOT_FOUND` | 404 | Không tồn tại nhân viên. |
| `EMPLOYEE_INACTIVE` | 409 | Nhân viên đã ngừng hoạt động. |
| `EMPLOYEE_CODE_EXISTS` | 409 | `employee_code` đã tồn tại. |
| `DEVICE_NOT_FOUND` | 404 | Không tồn tại thiết bị. |
| `DEVICE_INACTIVE` | 409 | Thiết bị bị vô hiệu hóa. |
| `NO_FACE` | 422 | Không phát hiện khuôn mặt. |
| `MULTIPLE_FACES` | 422 | Có nhiều hơn một khuôn mặt. |
| `NOT_RECOGNIZED` | 404 | Không matching được nhân viên. |
| `LOW_CONFIDENCE` | 422 | Matching dưới ngưỡng cấu hình. |
| `FACE_MODEL_UNAVAILABLE` | 503 | Model ONNX chưa tải hoặc OpenCV không thể nạp model. |
| `DUPLICATE_ATTENDANCE` | 409 | Cùng nhân viên đã chấm công trong 30 giây. |
| `ATTENDANCE_ALREADY_COMPLETED` | 409 | Đã có CHECK_IN và CHECK_OUT trong ngày. |
| `INTERNAL_ERROR` | 500 | Lỗi server không công bố chi tiết nội bộ. |

## 3. Health

### `GET /api/v1/health`

- **Mục đích:** kiểm tra tiến trình API đang hoạt động; không kiểm tra sâu phần
  cứng.
- **Parameters/body:** không có.
- **Success:** `200 OK`.
- **Lỗi:** `500 INTERNAL_ERROR` nếu ứng dụng không thể tạo response.

```json
{
  "success": true,
  "data": {
    "status": "ok",
    "service": "smart-attendance-api"
  },
  "error": null
}
```

### Proxy căn chỉnh camera cục bộ

Ba endpoint dưới đây chỉ phục vụ trang `/camera-preview`, không phải API công
khai cho Internet:

| Method | Path | Kết quả |
| --- | --- | --- |
| `GET` | `/api/v1/camera/device-health?device_host=<PRIVATE_IPV4>` | JSON health của ESP32. |
| `GET` | `/api/v1/camera/snapshot?device_host=<PRIVATE_IPV4>` | Một JPEG mới, `Cache-Control: no-store`. |
| `POST` | `/api/v1/camera/preview-start?device_host=<PRIVATE_IPV4>` | Bật phiên QVGA và Wi-Fi low-latency có giới hạn. |
| `POST` | `/api/v1/camera/preview-stop?device_host=<PRIVATE_IPV4>` | Deinit camera và trả Wi-Fi về balanced. |
| `POST` | `/api/v1/camera/recognize?device_host=<PRIVATE_IPV4>` | Yêu cầu ESP32 chụp một frame và gửi tới Face AI. |

Proxy chỉ chấp nhận IPv4 private/loopback, dùng cổng thiết bị cấu hình cố định,
chỉ cho phép năm path trên và giới hạn response 6 MiB. Snapshot được kiểm tra
`image/jpeg`, header `FF D8`, footer `FF D9` và chỉ đi qua RAM.
FastAPI và ESP32 có thể tái sử dụng HTTP/1.1 keep-alive cho nhiều snapshot,
nhưng mỗi response vẫn chứa đúng một JPEG và không tạo video stream.

## 4. Employees

Employee representation:

```json
{
  "id": 1,
  "employee_code": "NV001",
  "full_name": "Nguyen Van An",
  "active": true,
  "created_at": "2026-11-06T07:30:00+07:00",
  "updated_at": "2026-11-06T07:30:00+07:00"
}
```

### `GET /api/v1/employees`

- **Mục đích:** danh sách nhân viên cho Dashboard.
- **Query:** `page`, `page_size`, `active` (boolean, tùy chọn), `search` (tìm
  theo code/tên, tùy chọn).
- **Body:** không có.
- **Success:** `200 OK`.
- **Lỗi:** `422 VALIDATION_ERROR`.

```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": 1,
        "employee_code": "NV001",
        "full_name": "Nguyen Van An",
        "active": true,
        "created_at": "2026-11-06T07:30:00+07:00",
        "updated_at": "2026-11-06T07:30:00+07:00"
      }
    ],
    "page": 1,
    "page_size": 20,
    "total": 1
  },
  "error": null
}
```

### `POST /api/v1/employees`

- **Mục đích:** tạo nhân viên.
- **Parameters:** không có.
- **Body:** `employee_code` và `full_name` bắt buộc; `active` mặc định `true`.
- **Success:** `201 Created` với employee representation.
- **Lỗi:** `422 VALIDATION_ERROR`, `409 EMPLOYEE_CODE_EXISTS`.

Request:

```json
{
  "employee_code": "NV001",
  "full_name": "Nguyen Van An",
  "active": true
}
```

Response:

```json
{
  "success": true,
  "data": {
    "id": 1,
    "employee_code": "NV001",
    "full_name": "Nguyen Van An",
    "active": true,
    "created_at": "2026-11-06T07:30:00+07:00",
    "updated_at": "2026-11-06T07:30:00+07:00"
  },
  "error": null
}
```

### `GET /api/v1/employees/{id}`

- **Mục đích:** lấy một nhân viên.
- **Path:** `id` — integer dương.
- **Body:** không có.
- **Success:** `200 OK` với employee representation.
- **Lỗi:** `422 VALIDATION_ERROR`, `404 EMPLOYEE_NOT_FOUND`.

```json
{
  "success": true,
  "data": {
    "id": 1,
    "employee_code": "NV001",
    "full_name": "Nguyen Van An",
    "active": true,
    "created_at": "2026-11-06T07:30:00+07:00",
    "updated_at": "2026-11-06T07:30:00+07:00"
  },
  "error": null
}
```

### `PATCH /api/v1/employees/{id}`

- **Mục đích:** cập nhật tên hoặc trạng thái; cần ít nhất một trường.
- **Path:** `id` — integer dương.
- **Body:** `full_name` và/hoặc `active`; không đổi `employee_code` trong MVP.
- **Success:** `200 OK` với employee representation đã cập nhật.
- **Lỗi:** `422 VALIDATION_ERROR`, `404 EMPLOYEE_NOT_FOUND`.

Request:

```json
{
  "full_name": "Nguyen Van An Updated",
  "active": true
}
```

Response:

```json
{
  "success": true,
  "data": {
    "id": 1,
    "employee_code": "NV001",
    "full_name": "Nguyen Van An Updated",
    "active": true,
    "created_at": "2026-11-06T07:30:00+07:00",
    "updated_at": "2026-11-06T09:00:00+07:00"
  },
  "error": null
}
```

## 5. Faces

### `POST /api/v1/faces/enroll`

- **Mục đích:** tạo face profile cho một nhân viên từ 3–5 JPEG.
- **Content-Type:** `multipart/form-data`.
- **Form fields:** `employee_id` (integer bắt buộc), `files` (3–5 file JPEG).
- **Success:** `201 Created`.
- **Lỗi:** `422 VALIDATION_ERROR`, `404 EMPLOYEE_NOT_FOUND`,
  `409 EMPLOYEE_INACTIVE`, `422 NO_FACE`, `422 MULTIPLE_FACES`,
  `503 FACE_MODEL_UNAVAILABLE`.

Response:

```json
{
  "success": true,
  "data": {
    "employee_id": 1,
    "model_name": "face-embedding-v1",
    "accepted_images": 4,
    "profile_active": true
  },
  "error": null
}
```

### `POST /api/v1/faces/recognize`

- **Mục đích:** nhận diện một JPEG và yêu cầu AttendanceService chấm công.
- **Content-Type:** `multipart/form-data`.
- **Form fields:** `device_id`, `event_id`, `correlation_id` và `file` JPEG;
  tất cả bắt buộc.
- **Success:** `200 OK`. Gửi lại cùng `event_id` trả cùng kết quả, không insert
  lần hai.
- FastAPI giữ replay gần nhất trong cache bounded; `attendance.process` vẫn là
  nguồn idempotency chính và kiểm tra device dưới `ScriptLock` sau khi match.
- **Lỗi:** `422 VALIDATION_ERROR`, `404 DEVICE_NOT_FOUND`,
  `409 DEVICE_INACTIVE`, `422 NO_FACE`, `422 MULTIPLE_FACES`,
  `404 NOT_RECOGNIZED`, `422 LOW_CONFIDENCE`,
  `409 DUPLICATE_ATTENDANCE`, `409 ATTENDANCE_ALREADY_COMPLETED`,
  `503 FACE_MODEL_UNAVAILABLE`.

Response:

```json
{
  "success": true,
  "data": {
    "event_id": "1ee7d798-63a7-4ec4-bc5c-b66f43521e72",
    "employee": {
      "id": 1,
      "employee_code": "NV001",
      "full_name": "Nguyen Van An"
    },
    "source": "face",
    "attendance_action": "CHECK_IN",
    "confidence": 0.91,
    "event_time": "2026-11-06T08:05:00+07:00",
    "late_minutes": 5,
    "early_leave_minutes": 0,
    "working_minutes": null
  },
  "error": null
}
```

### `DELETE /api/v1/faces/{employee_id}`

- **Mục đích:** vô hiệu hóa/xóa face profiles của nhân viên; không xóa employee.
- **Path:** `employee_id` — integer dương.
- **Body:** không có.
- **Success:** `200 OK`; thao tác idempotent, `deleted_profiles` có thể bằng 0.
- **Lỗi:** `422 VALIDATION_ERROR`, `404 EMPLOYEE_NOT_FOUND`.

```json
{
  "success": true,
  "data": {
    "employee_id": 1,
    "deleted_profiles": 1
  },
  "error": null
}
```

## 6. Fingerprint credentials

### `POST /api/v1/fingerprints/credentials`

- **Mục đích:** bind một slot đã enroll trong AS608 với employee trên đúng
  device; không upload ảnh hoặc template vân tay.
- **Body:** `employee_id`, `device_id`, `finger_id` (`0..999`).
- **Success:** `201 Created`; bind lại cùng employee/device/slot là idempotent.
- **Lỗi:** `404 EMPLOYEE_NOT_FOUND`, `409 EMPLOYEE_INACTIVE`,
  `404 DEVICE_NOT_FOUND`, `409 DEVICE_INACTIVE`,
  `409 FINGERPRINT_SLOT_CONFLICT`, `503 STORAGE_UNAVAILABLE`.

```json
{
  "success": true,
  "data": {
    "credential_id": "11111111-1111-4111-8111-111111111111",
    "employee_id": 9,
    "device_id": "esp32-s3-cam-01",
    "finger_id": 7,
    "active": true,
    "created_at": "2026-11-15T08:00:00+07:00"
  },
  "error": null
}
```

Fingerprint scan đi vào MQTT theo `MQTT_CONTRACT.md`, không có REST endpoint
công khai nhận `employee_id` từ ESP32. FastAPI luôn resolve
`(device_id, finger_id)` trước khi gọi AttendanceService.

## 7. Attendance và access history

### `GET /api/v1/attendance`

- **Mục đích:** tra cứu lịch sử attendance.
- **Query:** `date_from`, `date_to` (ISO date), `employee_id`, `device_id`,
  `source` (`face|fingerprint`), `page`, `page_size`; đều tùy chọn.
- **Body:** không có.
- **Success:** `200 OK`.
- **Lỗi:** `422 VALIDATION_ERROR`, `404 EMPLOYEE_NOT_FOUND` khi filter ID không
  tồn tại.

```json
{
  "success": true,
  "data": {
    "items": [
      {
        "event_id": "1ee7d798-63a7-4ec4-bc5c-b66f43521e72",
        "employee_id": 1,
        "device_id": "esp32-s3-cam-01",
        "source": "face",
        "attendance_action": "CHECK_IN",
        "confidence": 0.91,
        "event_time": "2026-11-06T08:05:00+07:00",
        "late_minutes": 5,
        "early_leave_minutes": 0,
        "working_minutes": null
      }
    ],
    "page": 1,
    "page_size": 20,
    "total": 1
  },
  "error": null
}
```

### `GET /api/v1/access-events`

- **Mục đích:** tra cứu lịch sử xác thực vân tay dùng cho dashboard.
- **Query:** `date_from`, `date_to`, `employee_id`, `device_id`,
  `access_result` (`GRANTED|DENIED`), `page`, `page_size`; đều tùy chọn.
- **Body:** không có.
- **Success:** `200 OK`.
- **Lỗi:** `422 VALIDATION_ERROR` hoặc `503 STORAGE_UNAVAILABLE`.

Mỗi item có `employee=null` khi mẫu vân tay chưa được đăng ký; khi được nhận
diện, object `employee` chứa `id`, `employee_code` và `full_name` để dashboard
không phải gọi thêm API.

```json
{
  "success": true,
  "data": {
    "items": [
      {
        "event_id": "11111111-1111-4111-8111-111111111111",
        "employee_id": 9,
        "employee": {
          "id": 9,
          "employee_code": "NV009",
          "full_name": "Tri"
        },
        "device_id": "esp32-s3-cam-01",
        "finger_id": 7,
        "access_result": "GRANTED",
        "reason": "AUTHORIZED_FINGERPRINT",
        "event_time": "2026-11-22T09:10:00+07:00",
        "door_action": "UNLOCK",
        "execution_status": "AUTHORIZED_PENDING_ACTUATOR"
      }
    ],
    "page": 1,
    "page_size": 20,
    "total": 1
  },
  "error": null
}
```

## 8. Devices

Device representation:

```json
{
  "device_id": "esp32-s3-cam-01",
  "name": "Main Attendance Device",
  "active": true,
  "status": "ONLINE",
  "last_seen_at": "2026-11-06T08:12:05+07:00",
  "firmware_version": "stage0-camera-v0.6.2"
}
```

### `GET /api/v1/devices`

- **Mục đích:** danh sách thiết bị và trạng thái gần nhất.
- **Query:** `page`, `page_size`, `active`, `status`; đều tùy chọn.
- **Body:** không có.
- **Success:** `200 OK`.
- **Lỗi:** `422 VALIDATION_ERROR`.

```json
{
  "success": true,
  "data": {
    "items": [
      {
        "device_id": "esp32-s3-cam-01",
        "name": "Main Attendance Device",
        "active": true,
        "status": "ONLINE",
        "last_seen_at": "2026-11-06T08:12:05+07:00",
        "firmware_version": "stage0-camera-v0.6.2"
      }
    ],
    "page": 1,
    "page_size": 20,
    "total": 1
  },
  "error": null
}
```

### `GET /api/v1/devices/{device_id}`

- **Mục đích:** lấy chi tiết một thiết bị.
- **Path:** `device_id`.
- **Body:** không có.
- **Success:** `200 OK` với device representation.
- **Lỗi:** `422 VALIDATION_ERROR`, `404 DEVICE_NOT_FOUND`.

```json
{
  "success": true,
  "data": {
    "device_id": "esp32-s3-cam-01",
    "name": "Main Attendance Device",
    "active": true,
    "status": "ONLINE",
    "last_seen_at": "2026-11-06T08:12:05+07:00",
    "firmware_version": "stage0-camera-v0.6.2"
  },
  "error": null
}
```

### `GET /api/v1/devices/{device_id}/mqtt-status`

- **Mục đích:** đọc heartbeat MQTT mới nhất đang giữ trong FastAPI.
- **Success:** `200 OK`; `status` tự chuyển thành `OFFLINE` và `stale=true`
  nếu không có heartbeat mới trong hơn 45 giây.
- **Lỗi:** `404 DEVICE_STATUS_UNKNOWN` nếu backend chưa từng nhận heartbeat.

Response còn có `uptime_ms`, `heartbeat_age_seconds`, `last_seen_at` và
`firmware_version`. Endpoint này phục vụ giám sát thời gian thực; sheet `Devices`
vẫn là dữ liệu cấu hình thiết bị.

### `POST /api/v1/devices/{device_id}/commands/capture-face`

- **Mục đích:** yêu cầu thiết bị online chạy đúng một lượt camera attendance.
- **Success:** `202 Accepted`, trạng thái ban đầu `PUBLISHED`.
- **Lỗi:** `409 DEVICE_OFFLINE`, `503 MQTT_UNAVAILABLE`.

### `POST /api/v1/devices/{device_id}/commands/enroll-fingerprint`

- **Body:** `{ "finger_id": 2 }`.
- **Mục đích:** enroll hai mẫu vào slot AS608; endpoint này không tự bind slot
  với nhân viên. Sau khi `COMPLETED` vẫn phải dùng endpoint credential bind.
- **Success:** `202 Accepted`, trạng thái ban đầu `PUBLISHED`.
- **Lỗi:** `409 DEVICE_OFFLINE`, `422 VALIDATION_ERROR`, `503 MQTT_UNAVAILABLE`.

### `GET /api/v1/devices/{device_id}/commands/{command_id}`

- **Mục đích:** đọc trạng thái mới nhất `PUBLISHED`, `ACCEPTED`, `COMPLETED`,
  `REJECTED` hoặc `FAILED`.
- **Lỗi:** `404 COMMAND_NOT_FOUND`.

## 9. Ghi chú idempotency

- `event_id` do nguồn tạo và phải unique toàn hệ thống. Nhận lại cùng ID trả kết
  quả đã lưu, không tạo row mới.
- Không có endpoint RFID/access hoặc command mở cửa trong phạm vi hiện tại.
