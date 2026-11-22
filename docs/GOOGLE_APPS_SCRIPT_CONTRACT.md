# Google Apps Script Web API Contract

## 1. Vai trò

Apps Script là persistence gateway giữa FastAPI và Google Sheets. Web App không
chạy Face AI, không nhận request trực tiếp từ ESP32 và không thay thế REST API
công khai của FastAPI.

Source hiện tại đã deploy thành Version 5 ngày 2026-11-19. Các action Face của
Version 4 đã vượt integration test round-trip thật; Version 5 bổ sung
`fingerprints.bind` và `fingerprints.resolve`, đã vượt health/setup và phép
resolve read-only trên deployment thật. Credential binding và attendance row
fingerprint vẫn được kiểm thử riêng qua FastAPI/MQTT.

## 2. Transport và xác thực

- `GET ?action=health` chỉ trả trạng thái không nhạy cảm.
- Mọi thao tác dữ liệu dùng `POST` với body JSON UTF-8.
- Body có `action`, `api_token`, `request_id` và `payload`.
- `api_token` được so sánh với `PropertiesService.getScriptProperties()` trước
  mọi thao tác dữ liệu.
- Token không đặt trong source, query string, log hoặc response.
- FastAPI phải follow redirect của Apps Script, đặt timeout hữu hạn và xác nhận
  response là JSON envelope hợp lệ.

Request chung:

```json
{
  "action": "employees.list",
  "api_token": "local-secret-not-committed",
  "request_id": "96cb2cf0-53c4-4d45-a17b-284c55e55f6f",
  "payload": {}
}
```

## 3. Action tối thiểu theo giai đoạn

### Giai đoạn 4 — foundation

| Action | Mục đích |
| --- | --- |
| `health` | Kiểm tra Web App, Spreadsheet và version schema. |
| `setup.verify` | Kiểm tra đủ worksheet/header, không tự phá dữ liệu. |
| `employees.list` | Danh sách có phân trang/lọc active/search. |
| `employees.get` | Lấy một employee. |
| `employees.create` | Tạo employee ID số nguyên dưới lock và code unique. |
| `employees.update` | Sửa name/active dưới lock. |

`setupSmartAttendance()` là hàm quản trị chạy thủ công trong Apps Script editor,
không phải Web API action. Hàm chỉ tạo sheet còn thiếu/header cho sheet rỗng và
từ chối ghi đè nếu header hiện có sai contract.

### Giai đoạn 5 — attendance

| Action | Mục đích |
| --- | --- |
| `attendance.process` | Atomic read-check-write CHECK_IN/CHECK_OUT. |
| `attendance.find_by_event_id` | Idempotent lookup. |
| `attendance.list` | Lịch sử có filter và phân trang. |
| `devices.list` | Danh sách device. |
| `devices.get` | Kiểm tra device active. |

### Giai đoạn 6 — face profiles

| Action | Mục đích |
| --- | --- |
| `faces.replace` | Append batch 3–5 embedding và đổi active pointer. |
| `faces.list_active` | Trả active embeddings cho cache FastAPI. |
| `faces.delete` | Xóa active pointer, idempotent. |

### Giai đoạn 8 — fingerprint credentials

| Action | Mục đích |
| --- | --- |
| `fingerprints.bind` | Bind idempotent một slot AS608 với employee/device active; giữ unique `(device_id, finger_id)`. |
| `fingerprints.resolve` | Resolve credential active và trả employee để FastAPI gọi AttendanceService. |

### Giai đoạn 9 và 11 — fingerprint access history

RFID/RC522 được tạm hoãn ngày 2026-11-21. Runtime hiện tại dùng AS608 cho
access và ghi mọi quyết định vào `AccessEvents`.

| Action | Mục đích |
| --- | --- |
| `access.process_fingerprint` | Ghi idempotent một quyết định `GRANTED`/`DENIED`. |
| `access.list` | Lịch sử access có filter ngày, employee, device, result và phân trang. |

## 4. Concurrency và idempotency

Mọi action ghi phải:

1. Validate payload trước khi lấy lock nếu có thể.
2. Lấy `LockService.getScriptLock()` với timeout hữu hạn.
3. Đọc lại state bên trong lock.
4. Kiểm tra unique/idempotency.
5. Ghi bằng range batch.
6. `SpreadsheetApp.flush()` khi cần xác nhận write.
7. Nhả lock trong `finally`.

`request_id` bảo vệ retry các action không có `event_id` bằng worksheet
`RequestLog`; action event dùng `event_id` làm idempotency key nghiệp vụ.

## 5. Face data

FastAPI gửi embedding đã chuẩn hóa:

```json
{
  "action": "faces.replace",
  "api_token": "...",
  "request_id": "...",
  "payload": {
    "employee_id": "...",
    "enrollment_id": "...",
    "model_name": "SFace-2021dec",
    "profiles": [
      {
        "profile_id": "...",
        "profile_index": 1,
        "embedding_base64": "..."
      }
    ]
  }
}
```

Apps Script không tự nhận diện ảnh. Nó chỉ validate độ dài Base64 hợp lý, lưu
batch và trả metadata; FastAPI chịu trách nhiệm giải mã/kiểm tra chính xác 128
float32 hữu hạn khi đọc lại.

## 6. Đánh giá script nhóm cung cấp

Các phần có thể tái sử dụng ý tưởng:

- `doGet`/`doPost` và `ContentService` trả JSON.
- Tự tạo worksheet/header trong bước setup có chủ đích.
- Dashboard thêm nhân viên là tham khảo UX.
- `Utilities.base64Decode()` và `DriveApp.createFile()` nếu sau này bật lưu ảnh.

Các phần bắt buộc thay trước khi deploy:

- Không dùng URL Markdown bị chèn vào source (`[https://...](https://...)`).
- Không dùng `setSharing(ANYONE_WITH_LINK, VIEW)` cho ảnh khuôn mặt.
- Không tự tạo employee khi nhận attendance của ID lạ.
- Không chỉ chặn mọi lần chấm công sau lần đầu trong ngày; phải hỗ trợ một
  CHECK_IN và một CHECK_OUT cùng duplicate window 30 giây.
- Thêm API token, Script Properties, `LockService`, `event_id` và `request_id`.
- Không trả danh sách photo URL để "học" khuôn mặt; FastAPI cần embedding SFace.
- Không tạo worksheet mới theo từng ngày cho dữ liệu chuẩn hóa.
- Không phụ thuộc `SpreadsheetApp.getActiveSpreadsheet()` nếu standalone
  deployment không có active file; dùng Spreadsheet ID từ Script Properties.

Script ban đầu do nhóm gửi chỉ là tài liệu tham khảo. Artifact trong
`google_apps_script/` là bản đã viết lại theo contract và đã được kiểm thử;
không dùng bản tham khảo nguyên trạng để deploy.
