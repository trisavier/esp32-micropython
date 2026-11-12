Bạn là kỹ sư trưởng đồng hành cùng tôi xây dựng đồ án:

“Development of a Facial Recognition-Based Attendance and Smart Access Control System Using ESP32-S3-CAM”.

Tôi làm dự án một mình trong 4 tuần. Hãy ưu tiên hệ thống chạy ổn định để demo, không xây dựng quá mức cần thiết.

==================================================
1. PHẠM VI MVP
==================================================

Chỉ triển khai các chức năng:

1. Chấm công bằng khuôn mặt qua FastAPI.
2. Chấm công dự phòng bằng cảm biến vân tay AS608.
3. RFID RC522 chỉ dùng để kiểm soát mở cửa.
4. Servo tự khóa sau 3–5 giây.
5. Servo luôn trở về trạng thái khóa khi ESP32 khởi động.
6. MySQL là cơ sở dữ liệu chính.
7. MQTT Mosquitto dùng cho heartbeat, event, command và response.
8. Node-RED Dashboard cơ bản.
9. Chống chấm công lặp trong 30 giây.
10. Mỗi ngày tối đa một CHECK_IN và một CHECK_OUT.
11. Một ca làm cố định.
12. Google Sheets đồng bộ một chiều nếu giảng viên bắt buộc.

Không triển khai trong MVP:

- RBAC nhiều cấp.
- Nhiều ca làm.
- Ca qua đêm.
- Phát hiện khuôn mặt trực tiếp trên ESP32.
- Nhận diện khuôn mặt trực tiếp trên ESP32.
- Offline queue phức tạp.
- Google Sheets hai chiều.
- Dashboard quá nhiều biểu đồ.
- Microservice.
- Kubernetes.
- Docker.
- Huấn luyện model khuôn mặt từ đầu.

Hãy thiết kế code để sau này có thể nâng cấp, nhưng không triển khai các tính năng nâng cấp trong 4 tuần này.

==================================================
2. PHẦN CỨNG
==================================================

Bo mạch:

- ESP32-S3-CAM N16R8.
- 16 MB Flash.
- 8 MB Octal PSRAM.
- Camera OV5640.
- Chỉ sử dụng một ESP32-S3-CAM.
- Không sử dụng microSD.

Camera pin cố định:

- SIOD/SDA = GPIO4.
- SIOC/SCL = GPIO5.
- VSYNC = GPIO6.
- HREF = GPIO7.
- XCLK = GPIO15.
- PCLK = GPIO13.
- D0 = GPIO11.
- D1 = GPIO9.
- D2 = GPIO8.
- D3 = GPIO10.
- D4 = GPIO12.
- D5 = GPIO18.
- D6 = GPIO17.
- D7 = GPIO16.
- PWDN = -1.
- RESET = -1.

Ngoại vi:

- LCD1602 SDA = GPIO1.
- LCD1602 SCL = GPIO21.
- AS608 ESP_RX = GPIO14.
- AS608 ESP_TX = GPIO38.
- RC522 SCK = GPIO42.
- RC522 MOSI = GPIO41.
- RC522 MISO = GPIO40.
- RC522 CS/SDA = GPIO39.
- RC522 RST kéo lên 3.3V bằng điện trở khoảng 10 kΩ.
- RC522 dùng software reset.
- Servo PWM = GPIO47.
- Active buzzer = GPIO2 qua transistor.
- RGB WS2812 tích hợp = GPIO48.

Không sử dụng:

- GPIO35, GPIO36, GPIO37 vì PSRAM.
- GPIO0, GPIO3, GPIO45, GPIO46 vì boot/strapping.
- GPIO43, GPIO44 vì UART debug.
- GPIO19, GPIO20 vì USB.

Lưu ý:

- GPIO38, GPIO39 và GPIO40 vốn liên quan microSD, vì vậy không cắm thẻ và không khởi tạo SD.
- RC522 chỉ dùng nguồn 3.3V.
- Servo dùng nguồn 5V riêng, tối thiểu khoảng 2A và chung GND với ESP32.
- Không cấp nguồn servo trực tiếp từ bo ESP32.
- LCD1602 chạy 5V phải kiểm tra hoặc sử dụng bộ chuyển mức I2C.
- Kiểm tra điện áp UART TX của AS608 trước khi nối với ESP32.
- Buzzer phải điều khiển qua transistor.

Không tự ý thay đổi GPIO. Nếu phát hiện xung đột, phải đưa bằng chứng và đề xuất phương án trước khi sửa.

==================================================
3. YÊU CẦU MICROPYTHON
==================================================

Firmware ứng dụng bắt buộc viết bằng MicroPython.

Không được chuyển ứng dụng sang:

- Arduino.
- PlatformIO Arduino.
- ESP-IDF C/C++.

Cho phép sử dụng ESP-IDF toolchain duy nhất để biên dịch firmware MicroPython tùy chỉnh có native camera module. Toàn bộ logic ứng dụng vẫn phải viết bằng Python.

MicroPython firmware tiêu chuẩn có thể không có camera driver. Vì vậy:

1. Kiểm tra micropython-camera-API hoặc một native MicroPython camera module tương thích.
2. Firmware phải hỗ trợ:
   - ESP32-S3.
   - OV5640.
   - 8 MB Octal PSRAM.
   - Pinout camera của bo này.
3. Nếu không có binary đúng bo, hãy hướng dẫn build custom MicroPython firmware.
4. Không cố viết camera DVP thuần Python.
5. Không thay camera OV5640 nếu chưa được yêu cầu.

Firmware phải sử dụng:

- asyncio hoặc uasyncio để điều phối.
- machine.UART cho AS608.
- machine.SPI cho RC522.
- machine.I2C cho LCD.
- machine.PWM cho servo.
- machine.Pin hoặc PWM cho buzzer.
- neopixel cho RGB.
- network.WLAN cho Wi-Fi.
- machine.WDT sau khi hệ thống đã ổn định.

Không dùng time.sleep() dài trong luồng chính.

Camera:

- Chỉ chụp JPEG.
- Bắt đầu với VGA 640×480.
- Không stream video.
- Không chạy AI trên ESP32.
- Chỉ giữ một ảnh trong RAM tại một thời điểm.
- Giải phóng ảnh ngay sau khi gửi HTTP.
- Theo dõi gc.mem_free().
- Camera phải được bảo vệ bằng asyncio.Lock.
- Nếu HTTP upload lỗi, phải giải phóng frame trong finally.

==================================================
4. KIẾN TRÚC HỆ THỐNG
==================================================

Luồng khuôn mặt:

ESP32 Camera
→ chụp JPEG
→ HTTP multipart đến FastAPI
→ face detection
→ kiểm tra đúng một khuôn mặt
→ tạo embedding
→ matching
→ employee_id
→ AttendanceService
→ MySQL
→ trả kết quả cho ESP32.

Khuôn mặt chỉ dùng chấm công, không mở cửa.

Luồng vân tay:

AS608
→ tìm Finger ID
→ ESP32 publish MQTT attendance event
→ FastAPI ánh xạ device_id + finger_id sang employee
→ AttendanceService
→ MySQL
→ FastAPI publish response
→ ESP32 hiển thị LCD/RGB/buzzer.

Vân tay chỉ dùng chấm công, không mở cửa.

Luồng RFID:

RC522
→ đọc và chuẩn hóa UID
→ ESP32 publish MQTT access event
→ FastAPI kiểm tra RFID và nhân viên
→ ghi access_event
→ nếu hợp lệ, FastAPI publish MQTT door command
→ ESP32 mở servo
→ tự khóa sau 3–5 giây
→ ESP32 publish ACCEPTED và COMPLETED.

RFID tuyệt đối không tạo attendance.

Node-RED:

- Subscribe MQTT để xem trạng thái realtime.
- Gọi FastAPI REST để xem lịch sử và CRUD nhân viên.
- Nút mở cửa phải gọi FastAPI.
- FastAPI kiểm tra và publish MQTT door command.
- Node-RED không truy cập MySQL trực tiếp.
- Node-RED không tự quyết định nghiệp vụ.

MySQL:

- Là nguồn dữ liệu chính.
- Tất cả quyết định nghiệp vụ do FastAPI xử lý.
- Google Sheets chỉ nhận bản sao báo cáo một chiều.

==================================================
5. QUY TẮC NGHIỆP VỤ
==================================================

Attendance:

- Hỗ trợ source = face hoặc fingerprint.
- Lần đầu trong ngày là CHECK_IN.
- Lần thứ hai là CHECK_OUT.
- Không ghi quá hai lượt mỗi ngày.
- Chống lặp trong 30 giây.
- Chống lặp áp dụng cho cùng employee, kể cả đổi phương thức.
- Ví dụ vừa chấm công face rồi quét fingerprint trong 30 giây vẫn bị coi là duplicate.
- event_id phải unique.
- Gửi lại event_id không tạo bản ghi mới.
- Dùng thời gian của server.
- Timezone Asia/Ho_Chi_Minh.

Một ca cố định:

- SHIFT_START mặc định 08:00.
- SHIFT_END mặc định 17:00.
- Cấu hình bằng biến môi trường.
- Tính late_minutes.
- Tính early_leave_minutes.
- Tính working_minutes khi có CHECK_OUT.

Access:

- RFID UID phải được chuẩn hóa thống nhất.
- Kiểm tra thẻ tồn tại.
- Kiểm tra thẻ active.
- Kiểm tra employee active.
- Invalid RFID vẫn ghi access_event với DENIED.
- RFID không đọc hoặc ghi attendance.
- Backend offline thì cửa tiếp tục khóa.
- Door command phải có expires_at.
- ESP32 không thực hiện command đã hết hạn.
- ESP32 luôn khóa cửa khi reboot.

==================================================
6. MQTT CONTRACT
==================================================

Sử dụng các topic:

smart-attendance/{device_id}/status

smart-attendance/{device_id}/events/attendance

smart-attendance/{device_id}/events/access

smart-attendance/{device_id}/events/security

smart-attendance/{device_id}/commands/door

smart-attendance/{device_id}/commands/enroll-fingerprint

smart-attendance/{device_id}/commands/enroll-rfid

smart-attendance/{device_id}/commands/capture-face

smart-attendance/{device_id}/responses

Mỗi event phải có:

- event_id.
- correlation_id.
- device_id.
- source.
- uptime_ms.
- timestamp của thiết bị nếu có.
- result hoặc action.
- payload dữ liệu liên quan.

Mỗi command phải có:

- command_id.
- correlation_id.
- device_id.
- action.
- issued_at.
- expires_at.
- payload.

Response phải có:

- command_id hoặc event_id liên quan.
- correlation_id.
- device_id.
- status: ACCEPTED, COMPLETED, REJECTED hoặc FAILED.
- result.
- error_code.
- message.

MQTT phải:

- Tự reconnect.
- Có heartbeat.
- Có Last Will báo offline.
- Không xử lý lại command_id.
- Không block camera hoặc ngoại vi.

==================================================
7. REST API TỐI THIỂU
==================================================

API tối thiểu:

GET /api/v1/health

GET /api/v1/employees
POST /api/v1/employees
GET /api/v1/employees/{id}
PATCH /api/v1/employees/{id}

POST /api/v1/faces/enroll
POST /api/v1/faces/recognize
DELETE /api/v1/faces/{employee_id}

GET /api/v1/attendance
GET /api/v1/access-events

POST /api/v1/devices/{device_id}/door

GET /api/v1/devices
GET /api/v1/devices/{device_id}

Có thể thêm endpoint cần thiết nhưng không xây dựng API dư thừa.

Không đặt logic nghiệp vụ trực tiếp trong route. Route phải gọi service.

==================================================
8. DATABASE TỐI THIỂU
==================================================

Sử dụng MySQL và các bảng:

employees
- id
- employee_code unique
- full_name
- active
- created_at
- updated_at

face_profiles
- id
- employee_id
- embedding
- model_name
- active
- created_at

fingerprint_credentials
- id
- employee_id
- device_id
- finger_id
- active
- unique(device_id, finger_id)

rfid_cards
- id
- employee_id
- uid_normalized unique
- active
- created_at

attendance_events
- id
- event_id unique
- employee_id
- device_id
- source
- attendance_action
- confidence nullable
- event_time
- late_minutes
- early_leave_minutes
- working_minutes nullable

access_events
- id
- event_id unique
- employee_id nullable
- device_id
- uid_normalized
- result
- reason
- event_time
- command_id nullable
- execution_status nullable

devices
- id
- device_id unique
- name
- active
- last_seen_at
- firmware_version
- status

sync_queue nếu Google Sheets bắt buộc
- id
- event_type
- event_id unique
- payload_json
- status
- attempts
- next_retry_at
- last_error

Sử dụng foreign key, unique constraint và index phù hợp.

Có schema.sql và seed data cho khoảng 3–5 nhân viên demo.

==================================================
9. CẤU TRÚC THƯ MỤC ĐƠN GIẢN
==================================================

Sử dụng cấu trúc:

Bạn đang làm việc trong dự án smart-attendance.

Trước tiên hãy đọc toàn bộ file PROJECT_CONTEXT.md, README.md và kiểm tra cấu trúc thư mục hiện tại.

Nhiệm vụ lần này chỉ là sắp xếp lại cây thư mục của dự án cho đơn giản, rõ ràng theo từng vùng chức năng. Chưa triển khai nhận diện khuôn mặt, MySQL, MQTT, Node-RED hoặc Google Sheets trong bước này.

Cấu trúc mong muốn:

smart-attendance/
│
├── PROJECT_CONTEXT.md
├── README.md
├── .gitignore
├── .env.example
│
├── firmware/
│   ├── main.py
│   ├── config.example.py
│   ├── camera_smoke_test.py
│   ├── camera_handler.py
│   ├── fingerprint.py
│   ├── rfid.py
│   ├── door.py
│   ├── wifi_manager.py
│   └── mqtt_client.py
│
├── backend/
│   ├── main.py
│   ├── face_service.py
│   ├── attendance_service.py
│   ├── mqtt_service.py
│   ├── database.py
│   ├── mock_camera_receiver.py
│   └── requirements.txt
│
├── database/
│   └── schema.sql
│
├── nodered/
│   └── flows.json
│
├── google_sheets/
│   └── sync.py
│
├── tests/
│   └── README.md
│
└── docs/
    └── PROJECT_STRUCTURE.md

Yêu cầu thực hiện:

1. Không xóa các file hiện có.
2. Không làm mất code trong camera_smoke_test.py và mock_camera_receiver.py.
3. Không đổi vị trí firmware.bin và file ZIP firmware nếu việc đó làm sai hướng dẫn hiện tại.
4. Tạo các thư mục còn thiếu.
5. Những file chức năng chưa được triển khai chỉ tạo bộ khung tối thiểu:
   - Có docstring mô tả nhiệm vụ của file.
   - Không viết code giả phức tạp.
   - Không cài thêm thư viện.
6. main.py trong firmware chỉ là điểm khởi động dự kiến, chưa tự động chạy camera.
7. backend/main.py chỉ tạo FastAPI cơ bản với endpoint GET /health trả về trạng thái hoạt động.
8. database/schema.sql, nodered/flows.json và google_sheets/sync.py chỉ tạo khung ban đầu, chưa xây dựng chức năng thật.
9. Xóa toàn bộ thông tin Wi-Fi thật khỏi secrets.example.py hoặc config.example.py và thay bằng:
   WIFI_SSID = "YOUR_WIFI_SSID"
   WIFI_PASSWORD = "YOUR_WIFI_PASSWORD"
   SERVER_URL = "http://YOUR_PC_IP:8000/upload-test"
10. Cập nhật .gitignore để không commit:
    - firmware/secrets.py
    - .env
    - .venv
    - __pycache__
    - firmware.bin
    - các file ZIP firmware
11. Tạo docs/PROJECT_STRUCTURE.md để giải thích ngắn gọn chức năng của từng thư mục.
12. Cập nhật README.md nếu đường dẫn hoặc câu lệnh chạy bị thay đổi.
13. Trên Windows, ưu tiên sử dụng py -3 và .\.venv\Scripts\python.exe thay cho lệnh python trực tiếp.
14. Không sử dụng Docker và không yêu cầu WSL trong bước này.
15. Không chỉnh sửa PROJECT_CONTEXT.md nếu không thật sự cần thiết.

Sau khi thực hiện xong:

- In lại cây thư mục thực tế.
- Liệt kê file nào đã tạo.
- Liệt kê file nào đã chỉnh sửa hoặc di chuyển.
- Xác nhận các file cũ vẫn được giữ nguyên.
- Chạy kiểm tra cú pháp Python cho các file vừa tạo.
- Nếu gặp vấn đề, hãy báo rõ và không tự ý xóa file để sửa.

Không tạo thêm nhiều thư mục nếu chưa cần.

Không dùng Docker.

Chạy trực tiếp trên Windows:

- FastAPI chạy trong Python virtual environment.
- MySQL cài trực tiếp.
- Mosquitto cài trực tiếp.
- Node-RED cài trực tiếp.
- MicroPython upload bằng Thonny hoặc mpremote.

File thật chứa secret:

- .env
- firmware/secrets.py

Hai file này phải nằm trong .gitignore.

==================================================
10. GOOGLE SHEETS
==================================================

Google Sheets chỉ triển khai nếu bắt buộc.

Luồng:

MySQL
→ sync_queue
→ sheets_sync.py
→ Google Sheets.

Quy tắc:

- Chỉ đồng bộ một chiều.
- Không đọc thay đổi từ Sheets về MySQL.
- Attendance ghi vào ChamCong_DD-MM-YYYY.
- Access ghi vào RaVao_DD-MM-YYYY.
- event_id chống ghi trùng.
- Có retry.
- Lỗi Google Sheets không rollback MySQL.
- Có biến ENABLE_GOOGLE_SHEETS để bật/tắt.
- Credential không được commit.

==================================================
11. CÁCH LÀM VIỆC
==================================================

Không viết toàn bộ dự án trong một lần.

Thực hiện lần lượt theo giai đoạn:

Giai đoạn 0: MicroPython camera feasibility.
Giai đoạn 1: Kiến trúc và contract.
Giai đoạn 2: Tạo repository đơn giản.
Giai đoạn 3: Hardware smoke test.
Giai đoạn 4: MySQL và FastAPI foundation.
Giai đoạn 5: AttendanceService.
Giai đoạn 6: Face AI.
Giai đoạn 7: Firmware camera và HTTP.
Giai đoạn 8: AS608 fingerprint attendance.
Giai đoạn 9: RC522, access control và servo.
Giai đoạn 10: MQTT heartbeat và command.
Giai đoạn 11: Node-RED Dashboard.
Giai đoạn 12: Google Sheets nếu bắt buộc.
Giai đoạn 13: Tích hợp, test và demo.

Ở mỗi giai đoạn:

1. Đọc repository hiện tại.
2. Nêu mục tiêu ngắn gọn.
3. Liệt kê file sẽ tạo hoặc sửa.
4. Chỉ thực hiện giai đoạn hiện tại.
5. Build hoặc chạy test.
6. Sửa lỗi phát hiện được.
7. Báo file đã thay đổi.
8. Báo lệnh chạy.
9. Báo test đã chạy và kết quả thật.
10. Liệt kê lỗi hoặc rủi ro còn lại.
11. Dừng lại chờ tôi nói “TIẾP TỤC GIAI ĐOẠN TIẾP THEO”.

Không tự động thực hiện tất cả giai đoạn.

Không đánh dấu PASS nếu chưa thực sự chạy test.

Không xóa hoặc ghi đè code đang hoạt động mà không giải thích.

==================================================
12. TIÊU CHÍ NGHIỆM THU
==================================================

Phần cứng:

- MicroPython REPL hoạt động.
- Nhận đủ Flash và PSRAM.
- OV5640 chụp được 100/100 ảnh JPEG.
- Camera và Wi-Fi hoạt động cùng nhau.
- AS608 đọc đúng Finger ID.
- RC522 đọc đúng UID.
- Servo không làm ESP32 reset.
- Servo khóa khi boot.

Face attendance:

- Enrollment 3–5 ảnh cho một nhân viên.
- Nhận diện được 3–5 người demo.
- Không có mặt trả NO_FACE.
- Nhiều mặt trả MULTIPLE_FACES.
- Người lạ trả NOT_RECOGNIZED.
- Thành công tạo CHECK_IN/CHECK_OUT.
- Không mở cửa.

Fingerprint attendance:

- Finger ID ánh xạ đúng nhân viên.
- Tạo CHECK_IN/CHECK_OUT.
- Chống trùng 30 giây.
- Không mở cửa.

RFID access:

- Thẻ hợp lệ mở cửa.
- Servo tự khóa sau 3–5 giây.
- Thẻ sai bị từ chối.
- RFID không tạo attendance.
- Backend offline thì không mở cửa.
- Lệnh hết hạn không được thực hiện.

MySQL:

- event_id unique.
- Gửi lại event không tạo dữ liệu trùng.
- Transaction hoạt động.
- Tối đa hai attendance mỗi ngày.

MQTT:

- Heartbeat hoạt động.
- Device online/offline chính xác.
- Mất Wi-Fi có reconnect.
- Mosquitto restart có reconnect.
- Command có ACCEPTED và COMPLETED.

Node-RED:

- Xem được device status.
- Xem attendance.
- Xem access events.
- Xem người vừa chấm công.
- Có nút mở cửa qua FastAPI.

Hệ thống:

- Chạy liên tục tối thiểu 30–60 phút.
- Không reset liên tục.
- Không giảm bộ nhớ liên tục.
- Có README hướng dẫn khởi động.
- Có kịch bản demo 7 phút.

==================================================
13. KỊCH BẢN DEMO
==================================================

Kịch bản demo cuối cùng:

1. Khởi động MySQL.
2. Khởi động Mosquitto.
3. Khởi động FastAPI.
4. Khởi động Node-RED.
5. Khởi động ESP32, servo ở trạng thái khóa.
6. Dashboard hiển thị ESP32 online.
7. Nhân viên dùng khuôn mặt tạo CHECK_IN.
8. Thử lại trong 30 giây và bị từ chối duplicate.
9. Dùng fingerprint tạo CHECK_OUT.
10. Quét RFID hợp lệ, cửa mở rồi tự khóa.
11. Kiểm tra RFID không tạo attendance.
12. Quét RFID sai, LED đỏ và buzzer.
13. Mở cửa từ Node-RED thông qua FastAPI.
14. Reboot ESP32 và chứng minh cửa trở về trạng thái khóa.
15. Xem dữ liệu trong MySQL và Dashboard.
16. Nếu có Google Sheets, chứng minh dữ liệu được đồng bộ một chiều.

==================================================
14. HƯỚNG NÂNG CẤP SAU MVP
==================================================

Chỉ ghi vào tài liệu, chưa triển khai:

- RBAC.
- Nhiều ca làm.
- Ca qua đêm.
- Face liveness detection.
- Local face detection bằng ESP-DL.
- Offline event queue.
- OTA.
- Google Sheets hai chiều.
- Mobile app.
- Nhiều thiết bị.
- Audit log đầy đủ.

==================================================
15. NHIỆM VỤ ĐẦU TIÊN
==================================================

Bắt đầu ngay với Giai đoạn 0: MicroPython Camera Feasibility.

Chỉ thực hiện:

1. Kiểm tra firmware MicroPython camera phù hợp.
2. Xác nhận hỗ trợ ESP32-S3, OV5640 và Octal PSRAM.
3. Xác nhận pinout camera.
4. Đề xuất dùng binary có sẵn hay custom build.
5. Hướng dẫn flash trên Windows.
6. Viết chương trình nhỏ khởi tạo camera.
7. Chụp JPEG VGA 100 lần.
8. In gc.mem_free() định kỳ.
9. Kết nối Wi-Fi.
10. Gửi 20 ảnh đến mock HTTP server.
11. Đưa ra kết luận go/no-go.

Chưa tạo MySQL, MQTT, Node-RED hoặc nghiệp vụ.

Dừng lại sau báo cáo Giai đoạn 0 và chờ tôi xác nhận.
