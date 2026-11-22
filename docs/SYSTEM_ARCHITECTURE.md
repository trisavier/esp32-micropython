# System Architecture — Google Sheets MVP

## 1. Phạm vi và trạng thái migration

Hệ thống vẫn là một ứng dụng FastAPI nguyên khối chạy trực tiếp trên Windows.
Theo quyết định của nhóm ngày 2026-11-12, Google Sheets thay MySQL làm kho dữ
liệu chính và Google Apps Script Web App làm cổng persistence.

Face AI YuNet/SFace, REST API và giao diện `/face-test` tiếp tục chạy trong
FastAPI. Employee/Attendance/FaceProfiles đã chuyển sang Apps Script và vượt
kiểm thử lưu trữ thật trên Version 4. Mã MySQL cũ đã được loại khỏi working
tree; lịch sử Git vẫn giữ bản rollback.

## 2. Thành phần và trách nhiệm

| Thành phần | Trách nhiệm |
| --- | --- |
| ESP32-S3-CAM | Nút GPIO39 yêu cầu một lần chụp JPEG; nút GPIO2 reset camera/UI; đọc AS608; điều khiển TFT ILI9341 và hai LED thường xanh/đỏ; gọi FastAPI và giao tiếp MQTT. Không gọi Apps Script trực tiếp. TFT/LED chỉ hiển thị kết quả. Relay cửa là tùy chọn fail-secure và hiện tắt. Không dùng servo hoặc buzzer. |
| FastAPI | Giữ REST API công khai; chạy YuNet/SFace cho điểm danh; validate fingerprint access request; cache embedding active; gọi repository Apps Script với timeout hữu hạn. |
| Apps Script Web App | Xác thực API token; route action JSON; dùng `LockService` cho read-check-write; kiểm tra uniqueness/idempotency; đọc và ghi các worksheet theo contract. Không chạy Face AI. |
| Google Sheets | Kho dữ liệu chính cho employee, face embedding, credential, face attendance, fingerprint access và device. Sheet RFID vẫn chỉ là cấu trúc dự phòng. |
| Google Drive | Tùy chọn lưu JPEG enrollment riêng tư. Mặc định tắt; không dùng link công khai. |
| Mosquitto MQTT | Vận chuyển heartbeat, event, command và response; không quyết định nghiệp vụ. |
| Node-RED / Web UI | Chỉ gọi REST FastAPI và subscribe MQTT. Không gọi Apps Script hoặc Sheets trực tiếp. |

## 3. Sơ đồ kiến trúc

```mermaid
flowchart LR
    ESP[ESP32-S3-CAM\nOV5640 + button + AS608 + TFT + green/red LEDs]
    UI[Web UI / Node-RED]
    API[FastAPI monolith\nREST + rules + YuNet/SFace]
    CACHE[Embedding cache\nin memory]
    GAS[Apps Script Web App\nAuth + LockService + JSON actions]
    GS[(Google Sheets\nPrimary data store)]
    GD[(Google Drive\nPrivate images, optional)]
    MQTT[(Mosquitto MQTT)]

    ESP -->|JPEG multipart / REST| API
    ESP <-->|events, commands, responses| MQTT
    API <-->|events, commands, responses| MQTT
    UI -->|REST| API
    MQTT -->|realtime status| UI
    API <-->|HTTPS JSON + token| GAS
    API <--> CACHE
    GAS <--> GS
    GAS -. optional .-> GD
```

Ranh giới bắt buộc: ESP32/UI không biết Apps Script token; Apps Script không
nhận JPEG recognition và không chạy OpenCV; Google Sheets không thay thế cache
embedding trong luồng nhận diện nóng.

## 4. Face enrollment và recognition

### Enrollment

1. UI gửi 3–5 JPEG multipart tới `POST /api/v1/faces/enroll`.
2. FastAPI yêu cầu đúng một khuôn mặt trong từng ảnh và tạo embedding SFace.
3. Mỗi embedding được chuẩn hóa float32 128 chiều rồi mã hóa Base64.
4. Repository gửi một request `faces.replace` gồm toàn bộ batch tới Apps Script.
5. Apps Script append batch mới dưới một `enrollment_id`, sau đó cập nhật
   `Employees.active_face_enrollment_id` trong cùng vùng `ScriptLock`.
6. FastAPI refresh cache. Ảnh JPEG được giải phóng; mặc định không lưu ảnh gốc.

Việc dùng con trỏ `active_face_enrollment_id` giúp batch cũ vẫn còn để audit
nhưng chỉ một batch được nhận diện. Nếu append batch mới lỗi, con trỏ chưa đổi
và batch cũ vẫn hoạt động.

### Recognition

1. Preview start prewarm model và active profiles trong background.
2. ESP32 hoặc UI gửi một JPEG tới `POST /api/v1/faces/recognize`.
3. FastAPI phát hiện đúng một mặt, tạo embedding và so sánh với cache active.
4. Khi match đạt threshold, FastAPI gửi thẳng `attendance.process` tới Apps Script;
   không lặp thêm request lookup event/device trước đó.
5. Apps Script khóa ghi, kiểm tra event replay, employee/device, duplicate 30
   giây và số action trong ngày rồi append CHECK_IN/CHECK_OUT.
6. FastAPI cache bounded kết quả event gần nhất và trả cho nguồn gọi. Khuôn mặt
   không mở cửa.

## 5. Attendance atomicity trên Sheets

Google Sheets không có transaction/unique constraint. `attendance.process`
phải thực hiện toàn bộ các bước sau dưới một `ScriptLock`:

1. Nếu `event_id` đã tồn tại, trả đúng event cũ.
2. Kiểm tra employee và device tồn tại, active.
3. Lấy event gần nhất của employee xuyên mọi source; dưới 30 giây trả duplicate.
4. Lấy event cùng ngày: 0 row tạo CHECK_IN, 1 row CHECK_IN tạo CHECK_OUT, đủ hai
   action thì từ chối.
5. Tính late/early/working bằng thời gian server `Asia/Ho_Chi_Minh`.
6. Append đúng một row, flush, trả row vừa ghi và nhả lock trong `finally`.

FastAPI validate trước để trả lỗi sớm; Apps Script vẫn phải kiểm tra lại các bất
biến trên vì đây là biên ghi dữ liệu có cạnh tranh.

## 6. Fingerprint và MQTT

- AS608 gửi `ACCESS_REQUEST` qua MQTT → FastAPI → Apps Script action
  `access.process_fingerprint`; nó không gọi `AttendanceService`.
- Apps Script quyết định `GRANTED`/`DENIED` và ghi `AccessEvents` idempotent.
- Firmware chỉ mở relay khi `GRANTED`; khi relay chưa được lắp, TFT/LED vẫn báo
  quyết định nhưng cửa không được kích.
- Heartbeat cập nhật `Devices` qua FastAPI/Apps Script; Node-RED chỉ hiển thị.
- RC522/RFID được tạm hoãn ngày 2026-11-21 và không có trong runtime hiện tại.

TFT thay LCD1602 và dùng landscape 320x240. JPEG vẫn được gửi nguyên bản tới
FastAPI; song song, firmware giải mã vào framebuffer RGB565 dùng lại để hiển thị
cục bộ, không lưu ảnh. Touch và microSD không tham gia MVP. Lỗi TFT không được
làm hỏng attendance.

## 7. Bảo mật và vận hành

- `APPS_SCRIPT_URL` và `APPS_SCRIPT_TOKEN` nằm trong `.env`; token tương ứng nằm
  trong Script Properties. Không đặt token trong query string hoặc source.
- Deployment chạy với quyền chủ sở hữu và chỉ trả dữ liệu sau khi xác thực.
- Không dùng `DriveApp.Access.ANYONE_WITH_LINK` cho dữ liệu sinh trắc học.
- Không trả raw embedding hoặc Drive file ID cho ESP32/Node-RED nếu không cần.
- FastAPI có timeout và retry hữu hạn chỉ cho request đọc hoặc request ghi có
  `event_id`/request ID idempotent.
- Health phải phân biệt FastAPI sống và Apps Script/Sheets truy cập được.
- Quota/timeout Apps Script phải được ghi log rõ; không trả thành công giả.

## 8. Trình tự migration an toàn

1. Chốt contract này và data model.
2. Thêm source Apps Script và setup worksheet, chưa đổi runtime FastAPI.
3. Viết `sheets_repository.py` cùng test mock/contract.
4. Chuyển EmployeeService và AttendanceService, chạy test cạnh tranh thật — đã
   hoàn thành ngày 2026-11-13 trên Apps Script Version 3.
5. Chuyển FaceProfiles — hoàn thành storage round-trip ngày 2026-11-13 trên
   Apps Script Version 4 và hoàn thành kiểm thử recognition thật với 3 người,
   `NO_FACE`, `MULTIPLE_FACES`, `NOT_RECOGNIZED` ngày 2026-11-14.
6. Dependency/config MySQL đã được gỡ sau khi integration Apps Script đạt;
   lịch sử Git vẫn giữ bản cũ.

Không triển khai tất cả bước migration trong một commit khó rollback.
