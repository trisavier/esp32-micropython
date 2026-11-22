# Data Model — Google Sheets Contract

## 1. Nguyên tắc

Google Sheets là kho dữ liệu chính và chỉ Apps Script được đọc/ghi các worksheet
nghiệp vụ. FastAPI gọi Apps Script bằng action JSON có token; ESP32, Node-RED và
trình duyệt không truy cập sheet trực tiếp.

- Tên worksheet và thứ tự cột là contract cố định.
- `employee_id` là số nguyên dương ổn định để giữ nguyên REST API hiện tại và
  được cấp dưới `ScriptLock`. Event/profile/enrollment/command/request ID dùng
  UUID v4; `device_id`, `employee_code` và `finger_id` là định danh
  nghiệp vụ.
- Boolean được ghi bằng giá trị boolean thực, không dùng chữ tùy ý.
- Timestamp dùng ISO 8601 có offset `+07:00`; ngày nghiệp vụ dùng `YYYY-MM-DD`.
- Không xóa vật lý hồ sơ trong MVP; dùng `active` hoặc đổi con trỏ enrollment.
- Mọi read-check-write phải nằm trong `LockService.getScriptLock()`.
- Apps Script chịu trách nhiệm uniqueness/idempotency vì Sheets không có unique
  constraint, foreign key hoặc transaction.
- Không dùng một worksheet mới cho từng ngày. Báo cáo ngày/tháng được tạo từ
  bảng event chuẩn hóa.

## 2. Các worksheet

```text
Employees
FaceProfiles
Devices
FingerprintCredentials
RfidCards
AttendanceEvents
AccessEvents
RequestLog
```

## 3. `Employees`

| Cột | Bắt buộc | Quy tắc |
| --- | --- | --- |
| `employee_id` | Có | Số nguyên dương, unique, không đổi; Apps Script cấp dưới lock. |
| `employee_code` | Có | Chuỗi đã trim, unique không phân biệt hoa/thường. |
| `full_name` | Có | Chuỗi đã trim, không rỗng. |
| `active` | Có | Boolean. |
| `active_face_enrollment_id` | Không | UUID batch đang được nhận diện; rỗng nghĩa là chưa có mặt active. |
| `created_at` | Có | ISO 8601 do server tạo. |
| `updated_at` | Có | ISO 8601 do server tạo. |

Không tự tạo employee khi nhận attendance hoặc access event. API tạo employee
phải cấp `max(employee_id) + 1` và kiểm tra `employee_code` trùng trong cùng
`ScriptLock`; quy mô demo nhỏ nên thao tác scan này được chấp nhận.

## 4. `FaceProfiles`

| Cột | Bắt buộc | Quy tắc |
| --- | --- | --- |
| `profile_id` | Có | UUID v4, unique. |
| `enrollment_id` | Có | UUID v4 chung cho batch 3–5 ảnh. |
| `employee_id` | Có | Phải tham chiếu employee tồn tại và active lúc enrollment. |
| `profile_index` | Có | Số nguyên 1–5, unique trong enrollment. |
| `embedding_base64` | Có | 128 float32 little-endian đã chuẩn hóa rồi Base64. |
| `model_name` | Có | Tên/version SFace tạo vector. |
| `created_at` | Có | ISO 8601. |
| `drive_file_id` | Không | Chỉ có khi bật lưu JPEG riêng tư. Không phải URL công khai. |

Một employee có nhiều batch lịch sử nhưng chỉ batch trùng với
`Employees.active_face_enrollment_id` được tải vào cache nhận diện. Replace face:

1. Validate đủ 3–5 embedding và mọi giá trị float hữu hạn ở FastAPI.
2. Apps Script append cả batch mới với một `enrollment_id`.
3. Chỉ sau khi append thành công mới đổi con trỏ active của employee.
4. Delete face chỉ xóa con trỏ active; không cần xóa vật lý row lịch sử.

Mặc định không lưu JPEG. Nếu bật lưu, Drive file giữ quyền riêng tư và chỉ Apps
Script/FastAPI có quyền phù hợp mới truy cập.

## 5. `Devices`

| Cột | Bắt buộc | Quy tắc |
| --- | --- | --- |
| `device_id` | Có | Unique, khớp MQTT topic. |
| `name` | Có | Tên hiển thị. |
| `active` | Có | Boolean. |
| `last_seen_at` | Không | ISO 8601 thời gian server. |
| `firmware_version` | Không | Chuỗi phiên bản. |
| `status` | Có | `ONLINE`, `OFFLINE` hoặc `UNKNOWN`. |

## 6. `FingerprintCredentials`

| Cột | Bắt buộc | Quy tắc |
| --- | --- | --- |
| `credential_id` | Có | UUID v4, unique. |
| `employee_id` | Có | Employee tồn tại. |
| `device_id` | Có | Device tồn tại. |
| `finger_id` | Có | Số template AS608. |
| `active` | Có | Boolean. |
| `created_at` | Có | ISO 8601. |

`(device_id, finger_id)` phải unique trong toàn sheet.

## 7. `RfidCards` — dự phòng

| Cột | Bắt buộc | Quy tắc |
| --- | --- | --- |
| `card_id` | Có | UUID v4, unique. |
| `employee_id` | Có | Employee tồn tại. |
| `uid_normalized` | Có | Hex uppercase, không dấu cách/dấu phân cách, unique. |
| `active` | Có | Boolean. |
| `created_at` | Có | ISO 8601. |

Worksheet này chỉ được giữ để tương thích cấu trúc cũ. Runtime hiện tại không
đọc hoặc ghi dữ liệu RFID.

## 8. `AttendanceEvents`

| Cột | Bắt buộc | Quy tắc |
| --- | --- | --- |
| `event_id` | Có | UUID v4, unique/idempotency key. |
| `employee_id` | Có | Employee active. |
| `device_id` | Có | Device active. |
| `source` | Có | Runtime mới chỉ ghi `face`; giá trị `fingerprint` cũ được giữ để đọc lịch sử. |
| `attendance_action` | Có | `CHECK_IN` hoặc `CHECK_OUT`. |
| `confidence` | Không | Face confidence; fingerprint để rỗng. |
| `event_time` | Có | ISO 8601 do server quyết định. |
| `attendance_date` | Có | Ngày local `YYYY-MM-DD`. |
| `late_minutes` | Có | Số nguyên không âm. |
| `early_leave_minutes` | Có | Số nguyên không âm. |
| `working_minutes` | Không | Chỉ có ở CHECK_OUT. |

`attendance.process` phải khóa, kiểm tra event replay, duplicate xuyên source
trong 30 giây và tối đa một CHECK_IN + một CHECK_OUT mỗi employee/ngày trước
khi append. Gửi lại cùng `event_id` trả event cũ, không tạo row mới.

## 9. `AccessEvents`

| Cột | Bắt buộc | Quy tắc |
| --- | --- | --- |
| `event_id` | Có | UUID v4, unique. |
| `employee_id` | Không | Rỗng khi UID không ánh xạ. |
| `device_id` | Có | Device nhận event. |
| `uid_normalized` | Có | Vân tay dùng `FINGERPRINT:{finger_id}`. |
| `result` | Có | `GRANTED` hoặc `DENIED`. |
| `reason` | Có | Mã lý do ổn định. |
| `event_time` | Có | ISO 8601 thời gian server. |
| `command_id` | Không | Cột tương thích schema cũ; để rỗng vì không dùng servo/door command. |
| `execution_status` | Có | `AUTHORIZED_PENDING_ACTUATOR` hoặc `NOT_EXECUTED`. |

Action `access.process_fingerprint` kiểm tra device, credential và employee trong
một idempotent write. Mỗi lần quét đều ghi `GRANTED` hoặc `DENIED`. Firmware chỉ
được kích relay khi kết quả là `GRANTED`; relay hiện mặc định tắt cho tới khi xác
nhận nguồn, module relay và GPIO thực tế.

## 10. `RequestLog`

| Cột | Bắt buộc | Quy tắc |
| --- | --- | --- |
| `request_id` | Có | UUID v4, unique. |
| `action` | Có | Tên action ghi đã xử lý. |
| `response_json` | Có | JSON data thành công để trả lại khi retry. |
| `created_at` | Có | ISO 8601. |

Action ghi không có `event_id`, ví dụ create/update employee, kiểm tra
`request_id` dưới `ScriptLock`. Nếu đã xử lý cùng action, trả lại kết quả cũ;
nếu request ID đã dùng cho action khác thì trả `REQUEST_ID_CONFLICT`.

## 11. Envelope Apps Script

Mọi response JSON dùng cùng dạng:

```json
{
  "success": true,
  "data": {},
  "error": null
}
```

Lỗi dùng:

```json
{
  "success": false,
  "data": null,
  "error": {
    "code": "STABLE_ERROR_CODE",
    "message": "Safe message"
  }
}
```

Không trả token, embedding hàng loạt, stack trace, Spreadsheet ID hoặc Drive ID
cho client không cần dữ liệu đó.

## 12. Dữ liệu cũ và migration

Migration sang Google Sheets + Apps Script đã hoàn tất. Mã/schema MySQL cũ đã
được loại khỏi working tree; lịch sử Git vẫn giữ bản cũ nếu cần đối chiếu. Dữ
liệu demo thật trên Sheets phải được tạo qua Apps Script setup hoặc API, không
sửa tay các worksheet nghiệp vụ.
