# System Architecture — MVP

## 1. Phạm vi và nguyên tắc

Kiến trúc này dành cho một người triển khai MVP trong bốn tuần. Hệ thống là
một ứng dụng FastAPI nguyên khối, không dùng microservice, Docker hoặc
Kubernetes. MySQL là nguồn dữ liệu chính; FastAPI là nơi duy nhất đưa ra quyết
định nghiệp vụ.

Tài liệu được thiết kế ở Giai đoạn 1. Đến Giai đoạn 6, schema MySQL, REST
foundation, AttendanceService và Face AI YuNet/SFace đã được triển khai. Face AI
đang chờ xác nhận bằng 3–5 người thật; Mosquitto, ngoại vi, Node-RED và Google
Sheets vẫn chưa được triển khai.

## 2. Thành phần và trách nhiệm

| Thành phần | Trách nhiệm |
| --- | --- |
| ESP32-S3-CAM | Chụp một ảnh JPEG tại một thời điểm; đọc AS608 và RC522; điều khiển servo, LCD, RGB và buzzer; kết nối Wi-Fi/MQTT; thực thi lệnh cửa còn hạn; gửi heartbeat và response. |
| FastAPI backend | Cung cấp REST API; xử lý face detection/embedding/matching; áp dụng toàn bộ quy tắc attendance và access; kiểm tra thiết bị/thẻ/nhân viên; ghi MySQL; publish command và response MQTT. |
| MySQL | Nguồn dữ liệu chính cho nhân viên, credential, attendance, access, thiết bị và hàng đợi đồng bộ tùy chọn. Không tự chứa logic nghiệp vụ ngoài constraint bảo vệ dữ liệu. |
| Mosquitto MQTT | Vận chuyển heartbeat, device event, backend command và response. Broker không quyết định nghiệp vụ. |
| Node-RED Dashboard | Hiển thị trạng thái realtime từ MQTT và dữ liệu lịch sử từ FastAPI; CRUD nhân viên và yêu cầu mở cửa qua REST. Không truy cập MySQL trực tiếp. |
| Google Sheets (tùy chọn) | Nhận bản sao báo cáo một chiều từ `sync_queue`; lỗi đồng bộ không rollback giao dịch MySQL. |

## 3. Sơ đồ kiến trúc

```mermaid
flowchart LR
    ESP[ESP32-S3-CAM\nOV5640 + AS608 + RC522 + Servo]
    API[FastAPI monolith\nBusiness rules + Face AI]
    DB[(MySQL\nSource of truth)]
    MQTT[(Mosquitto MQTT)]
    NR[Node-RED Dashboard]
    GS[Google Sheets\nOptional, one-way]

    ESP -->|JPEG multipart / REST| API
    ESP <-->|Heartbeat, events, commands, responses| MQTT
    API <-->|Events, commands, responses| MQTT
    API <-->|Transactions| DB
    NR -->|REST queries and actions| API
    MQTT -->|Realtime status| NR
    DB -->|sync_queue via worker| GS
```

Ranh giới quan trọng: Node-RED không có kết nối MySQL; ESP32 không tự quyết
định attendance hay quyền RFID; Google Sheets không ghi ngược về MySQL.

## 4. Các luồng chính

### 4.1 Face attendance

1. ESP32 chụp một JPEG VGA và gửi multipart tới FastAPI.
2. FastAPI phát hiện khuôn mặt và yêu cầu đúng một khuôn mặt.
3. FastAPI tạo embedding, matching và tìm `employee_id`.
4. `AttendanceService` dùng thời gian server, kiểm tra idempotency, duplicate 30
   giây và giới hạn CHECK_IN/CHECK_OUT trong ngày.
5. FastAPI ghi MySQL trong transaction và trả kết quả REST.
6. Frame được ESP32 giải phóng trong `finally`. Luồng này không mở cửa.

### 4.2 Fingerprint attendance

1. AS608 tìm `finger_id` cục bộ.
2. ESP32 publish attendance event qua MQTT.
3. FastAPI ánh xạ `(device_id, finger_id)` tới nhân viên.
4. Cùng một `AttendanceService` xử lý như face, kể cả chống trùng xuyên phương
   thức.
5. FastAPI publish kết quả tới topic response để ESP32 hiển thị phản hồi.
6. Luồng này không mở cửa.

### 4.3 RFID access control

1. RC522 đọc và chuẩn hóa UID rồi ESP32 publish access event.
2. FastAPI kiểm tra card tồn tại, card active và employee active.
3. FastAPI luôn ghi `access_events`, kể cả kết quả `DENIED` và không tìm thấy
   nhân viên.
4. Nếu hợp lệ, FastAPI publish door command có `expires_at`.
5. ESP32 trả `ACCEPTED`, mở servo, tự khóa sau 3–5 giây rồi trả `COMPLETED`.
6. RFID tuyệt đối không ghi `attendance_events`.

### 4.4 Door command từ Dashboard

1. Node-RED gọi `POST /api/v1/devices/{device_id}/door`.
2. FastAPI kiểm tra thiết bị và tạo command còn hạn.
3. FastAPI publish command qua MQTT; Node-RED không publish trực tiếp.
4. ESP32 trả `ACCEPTED` và `COMPLETED`, hoặc `REJECTED`/`FAILED`.

### 4.5 Device heartbeat

1. ESP32 publish trạng thái online định kỳ lên topic retained `status`.
2. FastAPI cập nhật `devices.last_seen_at` bằng thời gian server.
3. Last Will retained chuyển trạng thái thành offline khi kết nối mất bất thường.
4. Node-RED chỉ hiển thị trạng thái nhận từ MQTT/FastAPI.

### 4.6 Command response

Mỗi command/event dùng một `correlation_id`. Response tham chiếu đúng
`command_id` hoặc `event_id`, đi qua các trạng thái `ACCEPTED`, `COMPLETED`,
`REJECTED` hoặc `FAILED`. Backend và ESP32 đều phải bỏ qua identifier đã xử lý.

## 5. Luồng khởi động ESP32

1. Đặt servo về trạng thái **khóa trước mọi kết nối mạng**.
2. Khởi tạo RGB/buzzer/LCD, camera, AS608 và RC522; lỗi ngoại vi không được làm
   cửa mở.
3. Kết nối Wi-Fi với retry không block dài.
4. Đồng bộ thời gian để kiểm tra `expires_at`.
5. Kết nối MQTT, cấu hình Last Will và subscribe command topics.
6. Publish trạng thái online và bắt đầu heartbeat.
7. Chỉ bật watchdog sau khi các luồng chính đã ổn định.

## 6. Quy tắc an toàn bắt buộc

- Backend hoặc MQTT offline thì cửa tiếp tục khóa; không có allow-list RFID
  offline trong MVP.
- RFID chỉ kiểm soát cửa, không tạo attendance.
- Face và fingerprint chỉ tạo attendance, không mở cửa.
- ESP32 từ chối command hết hạn, sai `device_id` hoặc `command_id` đã xử lý.
- Servo luôn khóa khi boot và tự khóa sau 3–5 giây.
- Camera dùng một framebuffer; không giữ nhiều JPEG trong RAM và luôn trả buffer
  sau capture/upload.
- Device payload không chứa mật khẩu Wi-Fi, broker credential hoặc secret.
- Tất cả quyết định về nhân viên, attendance và access thuộc FastAPI.

## 7. Triển khai MVP

Các tiến trình chạy trực tiếp trên Windows: FastAPI trong `.venv`, MySQL,
Mosquitto và Node-RED cài cục bộ. Google Sheets chỉ được bật khi bắt buộc.
Thiết kế này giữ một backend và một database để giảm rủi ro tích hợp trong thời
gian bốn tuần.
