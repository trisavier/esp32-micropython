# REST API Contract — v1

> Trạng thái Giai đoạn 6: đã triển khai health, CRUD employees,
> AttendanceService, attendance history và ba endpoint Face AI. Face AI đang chờ
> xác nhận bằng khuôn mặt người dùng thật; access, devices và door command vẫn là
> contract cho các giai đoạn sau.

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
| `RFID_NOT_FOUND` | 404 | UID chưa đăng ký. |
| `RFID_INACTIVE` | 409 | Thẻ đã bị vô hiệu hóa. |
| `DOOR_COMMAND_REJECTED` | 409 | Không thể phát lệnh cửa an toàn. |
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

## 6. Attendance và access history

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

- **Mục đích:** tra cứu mọi lần quét RFID, kể cả `DENIED`.
- **Query:** `date_from`, `date_to`, `employee_id`, `device_id`, `result`
  (`GRANTED|DENIED`), `page`, `page_size`; đều tùy chọn.
- **Body:** không có.
- **Success:** `200 OK`.
- **Lỗi:** `422 VALIDATION_ERROR`.

```json
{
  "success": true,
  "data": {
    "items": [
      {
        "event_id": "45fc2ea1-d47a-4b88-af4b-5b93d15009c5",
        "employee_id": null,
        "device_id": "esp32-s3-cam-01",
        "uid_normalized": "04A1B2C3",
        "result": "DENIED",
        "reason": "RFID_NOT_FOUND",
        "event_time": "2026-11-06T08:10:00+07:00",
        "command_id": null,
        "execution_status": null
      }
    ],
    "page": 1,
    "page_size": 20,
    "total": 1
  },
  "error": null
}
```

## 7. Door command

### `POST /api/v1/devices/{device_id}/door`

- **Mục đích:** để Node-RED/operator yêu cầu mở cửa thông qua FastAPI.
- **Path:** `device_id`.
- **Body:** `reason` bắt buộc; `open_seconds` tùy chọn trong khoảng 3–5, mặc
  định theo cấu hình server.
- **Success:** `202 Accepted`; chỉ xác nhận command đã publish, chưa khẳng định
  servo hoàn tất.
- **Lỗi:** `422 VALIDATION_ERROR`, `404 DEVICE_NOT_FOUND`,
  `409 DEVICE_INACTIVE`, `409 DOOR_COMMAND_REJECTED`.

Request:

```json
{
  "reason": "NODE_RED_MANUAL_OPEN",
  "open_seconds": 4
}
```

Response:

```json
{
  "success": true,
  "data": {
    "command_id": "1f3a574e-e95d-4f74-82db-1ebc2a14675c",
    "correlation_id": "50f93bb3-0df0-4ec9-8053-fbbb58913ba7",
    "device_id": "esp32-s3-cam-01",
    "status": "PUBLISHED",
    "issued_at": "2026-11-06T08:12:00+07:00",
    "expires_at": "2026-11-06T08:12:10+07:00"
  },
  "error": null
}
```

## 8. Devices

Device representation:

```json
{
  "device_id": "esp32-s3-cam-01",
  "name": "Main Door Device",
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
        "name": "Main Door Device",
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
    "name": "Main Door Device",
    "active": true,
    "status": "ONLINE",
    "last_seen_at": "2026-11-06T08:12:05+07:00",
    "firmware_version": "stage0-camera-v0.6.2"
  },
  "error": null
}
```

## 9. Ghi chú idempotency

- `event_id` do nguồn tạo và phải unique toàn hệ thống. Nhận lại cùng ID trả kết
  quả đã lưu, không tạo row mới.
- Door endpoint tạo `command_id` mới cho mỗi request hợp lệ. ESP32 không thực
  thi lại command ID đã biết.
- `202 Accepted` của door endpoint không đồng nghĩa cửa đã mở; trạng thái cuối
  đến từ MQTT `COMPLETED` hoặc `FAILED`.
