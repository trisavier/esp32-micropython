# MQTT Contract — v1

## 1. Phạm vi

MQTT vận chuyển trạng thái, sự kiện, lệnh và response giữa một ESP32-S3-CAM và
FastAPI. Mosquitto không xử lý nghiệp vụ. Payload là JSON UTF-8 và không chứa
mật khẩu Wi-Fi, broker credential, API key hoặc dữ liệu bí mật.

## 2. Quy tắc `device_id`

- `device_id` được cấp khi đăng ký thiết bị và không đổi theo địa chỉ IP.
- Chỉ dùng chữ thường ASCII, số và dấu `-`.
- Regex: `^[a-z0-9][a-z0-9-]{2,63}$`.
- Không chứa `/`, khoảng trắng, MAC address đầy đủ hoặc thông tin cá nhân.
- Giá trị demo chuẩn: `esp32-s3-cam-01`.
- `device_id` trong topic và payload phải giống nhau; sai khác bị từ chối.

## 3. Topic, hướng truyền và policy

| Topic | Publisher → Subscriber | QoS | Retain |
| --- | --- | ---: | --- |
| `smart-attendance/{device_id}/status` | ESP32 → FastAPI, Node-RED | 1 | Có |
| `smart-attendance/{device_id}/events/attendance` | ESP32 → FastAPI | 1 | Không |
| `smart-attendance/{device_id}/events/access` | ESP32 → FastAPI | 1 | Không |
| `smart-attendance/{device_id}/events/security` | ESP32 → FastAPI, Node-RED | 1 | Không |
| `smart-attendance/{device_id}/commands/door` | FastAPI → ESP32 | 1 | Không |
| `smart-attendance/{device_id}/commands/enroll-fingerprint` | FastAPI → ESP32 | 1 | Không |
| `smart-attendance/{device_id}/commands/enroll-rfid` | FastAPI → ESP32 | 1 | Không |
| `smart-attendance/{device_id}/commands/capture-face` | FastAPI → ESP32 | 1 | Không |
| `smart-attendance/{device_id}/responses` | ESP32 ↔ FastAPI | 1 | Không |

QoS 1 được chọn để có at-least-once delivery; vì vậy idempotency là bắt buộc.
Không dùng retained command/event/response để tránh thực thi dữ liệu cũ.

## 4. Kiểu và quy ước chung

| Kiểu logic | JSON type | Quy tắc |
| --- | --- | --- |
| Identifier | string | UUID v4, lowercase, unique. |
| Timestamp | string | ISO 8601 có offset, ví dụ `2026-11-06T08:12:00+07:00`. |
| Uptime | integer | Millisecond không âm từ lúc boot. |
| Status/action | string | Giá trị enum viết hoa trừ `source`. |
| Payload/result | object hoặc null | Chỉ chứa dữ liệu cần thiết cho thao tác. |

Backend dùng timezone `Asia/Ho_Chi_Minh` cho nghiệp vụ và lưu thời gian server.
Device timestamp chỉ phục vụ chẩn đoán, không quyết định `event_time`.

## 5. Status envelope

Các trường bắt buộc: `schema_version`, `device_id`, `status`,
`firmware_version`, `uptime_ms`, `timestamp`. `free_heap` và `rssi` là tùy chọn.

Heartbeat online:

```json
{
  "schema_version": "1.0",
  "device_id": "esp32-s3-cam-01",
  "status": "ONLINE",
  "firmware_version": "stage0-camera-v0.6.2",
  "uptime_ms": 120000,
  "timestamp": "2026-11-06T08:12:00+07:00",
  "free_heap": 7123456,
  "rssi": -55
}
```

## 6. Event envelope

| Trường | Type | Bắt buộc | Mô tả |
| --- | --- | --- | --- |
| `schema_version` | string | Có | `1.0`. |
| `event_id` | string | Có | UUID unique toàn hệ thống. |
| `correlation_id` | string | Có | UUID liên kết event với response/command. |
| `device_id` | string | Có | Phải khớp topic. |
| `source` | string | Có | `fingerprint`, `rfid` hoặc `security`. |
| `uptime_ms` | integer | Có | Uptime device. |
| `timestamp` | string hoặc null | Có | Thời gian device nếu đã đồng bộ; có thể `null`. |
| `action` | string | Có | Loại yêu cầu, ví dụ `ATTENDANCE_SCAN`. |
| `payload` | object | Có | Dữ liệu theo action. |

Fingerprint attendance:

```json
{
  "schema_version": "1.0",
  "event_id": "aa11e4f0-8c40-4fe8-8cf2-b1213317be12",
  "correlation_id": "0eb87433-ae19-45b1-9819-da4fed975b18",
  "device_id": "esp32-s3-cam-01",
  "source": "fingerprint",
  "uptime_ms": 125000,
  "timestamp": "2026-11-06T08:15:00+07:00",
  "action": "ATTENDANCE_SCAN",
  "payload": {
    "finger_id": 7
  }
}
```

RFID access request:

```json
{
  "schema_version": "1.0",
  "event_id": "45fc2ea1-d47a-4b88-af4b-5b93d15009c5",
  "correlation_id": "605cd390-baf9-4c68-9201-e1e10e4b3798",
  "device_id": "esp32-s3-cam-01",
  "source": "rfid",
  "uptime_ms": 130000,
  "timestamp": "2026-11-06T08:16:00+07:00",
  "action": "ACCESS_REQUEST",
  "payload": {
    "uid_normalized": "04A1B2C3"
  }
}
```

## 7. Command envelope

| Trường | Type | Bắt buộc | Mô tả |
| --- | --- | --- | --- |
| `schema_version` | string | Có | `1.0`. |
| `command_id` | string | Có | UUID unique. |
| `correlation_id` | string | Có | Giữ nguyên từ request nguồn hoặc do REST tạo. |
| `device_id` | string | Có | Phải khớp topic. |
| `action` | string | Có | Command action. |
| `issued_at` | string | Có | ISO 8601 do backend tạo. |
| `expires_at` | string | Có | ISO 8601; phải sau `issued_at`. |
| `payload` | object | Có | Tham số command, có thể là object rỗng. |

Door command:

```json
{
  "schema_version": "1.0",
  "command_id": "1f3a574e-e95d-4f74-82db-1ebc2a14675c",
  "correlation_id": "605cd390-baf9-4c68-9201-e1e10e4b3798",
  "device_id": "esp32-s3-cam-01",
  "action": "OPEN_DOOR",
  "issued_at": "2026-11-06T08:16:01+07:00",
  "expires_at": "2026-11-06T08:16:11+07:00",
  "payload": {
    "open_seconds": 4,
    "reason": "RFID_GRANTED"
  }
}
```

ESP32 không thực hiện command khi `expires_at` đã qua, clock chưa đồng bộ,
`device_id` sai hoặc `command_id` đã tồn tại trong cache xử lý gần đây.

## 8. Response envelope

| Trường | Type | Bắt buộc | Mô tả |
| --- | --- | --- | --- |
| `schema_version` | string | Có | `1.0`. |
| `command_id` | string hoặc null | Có | Có khi response cho command. |
| `event_id` | string hoặc null | Có | Có khi response cho event. |
| `correlation_id` | string | Có | Khớp request nguồn. |
| `device_id` | string | Có | Thiết bị liên quan. |
| `responder` | string | Có | `device` hoặc `backend`. |
| `status` | string | Có | `ACCEPTED`, `COMPLETED`, `REJECTED`, `FAILED`. |
| `result` | object hoặc null | Có | Kết quả thành công/tiến trình. |
| `error_code` | string hoặc null | Có | Null khi không lỗi. |
| `message` | string | Có | Thông báo ngắn, không chứa stack trace. |

`command_id` và `event_id` không được đồng thời `null`; response chỉ tham chiếu
một loại request.

ACCEPTED response:

```json
{
  "schema_version": "1.0",
  "command_id": "1f3a574e-e95d-4f74-82db-1ebc2a14675c",
  "event_id": null,
  "correlation_id": "605cd390-baf9-4c68-9201-e1e10e4b3798",
  "device_id": "esp32-s3-cam-01",
  "responder": "device",
  "status": "ACCEPTED",
  "result": {
    "action": "OPEN_DOOR"
  },
  "error_code": null,
  "message": "Door command accepted"
}
```

COMPLETED response:

```json
{
  "schema_version": "1.0",
  "command_id": "1f3a574e-e95d-4f74-82db-1ebc2a14675c",
  "event_id": null,
  "correlation_id": "605cd390-baf9-4c68-9201-e1e10e4b3798",
  "device_id": "esp32-s3-cam-01",
  "responder": "device",
  "status": "COMPLETED",
  "result": {
    "door_state": "LOCKED",
    "open_duration_ms": 4000
  },
  "error_code": null,
  "message": "Door opened and relocked"
}
```

REJECTED response:

```json
{
  "schema_version": "1.0",
  "command_id": "1f3a574e-e95d-4f74-82db-1ebc2a14675c",
  "event_id": null,
  "correlation_id": "605cd390-baf9-4c68-9201-e1e10e4b3798",
  "device_id": "esp32-s3-cam-01",
  "responder": "device",
  "status": "REJECTED",
  "result": null,
  "error_code": "COMMAND_EXPIRED",
  "message": "Door command has expired"
}
```

FAILED response:

```json
{
  "schema_version": "1.0",
  "command_id": "1f3a574e-e95d-4f74-82db-1ebc2a14675c",
  "event_id": null,
  "correlation_id": "605cd390-baf9-4c68-9201-e1e10e4b3798",
  "device_id": "esp32-s3-cam-01",
  "responder": "device",
  "status": "FAILED",
  "result": {
    "door_state": "LOCKED"
  },
  "error_code": "SERVO_ERROR",
  "message": "Servo did not reach the requested position"
}
```

Backend response cho fingerprint event dùng cùng envelope với `command_id` là
`null`, `event_id` từ event, `responder` là `backend`, và `result` chứa
`attendance_action`, `employee_id` và `event_time`.

## 9. Idempotency và thứ tự xử lý

- `event_id` và `command_id` phải unique; khuyến nghị UUID v4.
- FastAPI lưu/tra cứu `event_id` trước khi tạo dữ liệu để xử lý MQTT QoS 1.
- ESP32 giữ cache bounded các `command_id` gần đây và không thực thi lại.
- `correlation_id` không dùng làm unique key; nó chỉ nối một chuỗi thao tác.
- `ACCEPTED` có thể đến trước `COMPLETED`; consumer không suy ra completion từ
  việc đã nhận command.
- Message không đúng schema, topic/device mismatch hoặc identifier không hợp lệ
  bị reject và ghi log, không được làm cửa mở.

## 10. Last Will, heartbeat và reconnect

- Heartbeat interval: 15 giây.
- Backend coi thiết bị stale/offline khi không có heartbeat trong 45 giây.
- Last Will publish retained lên topic `status` với QoS 1:

```json
{
  "schema_version": "1.0",
  "device_id": "esp32-s3-cam-01",
  "status": "OFFLINE",
  "firmware_version": "stage0-camera-v0.6.2",
  "uptime_ms": 0,
  "timestamp": null
}
```

- Sau reconnect, ESP32 resubscribe command topics rồi publish heartbeat online
  retained mới.
- Retry dùng backoff giới hạn 1, 2, 4, 8, 16 và tối đa 30 giây; không block
  camera hoặc ngoại vi.
- Mất MQTT/backend không thay đổi trạng thái fail-safe: cửa vẫn khóa.
