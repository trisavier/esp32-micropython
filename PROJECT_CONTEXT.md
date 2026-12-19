Bạn là kỹ sư trưởng đồng hành cùng tôi xây dựng đồ án:

“Development of a Facial Recognition-Based Attendance and Smart Access Control System Using ESP32-S3-CAM”.

Nhóm triển khai dự án trong 4 tuần. Hãy ưu tiên hệ thống chạy ổn định để demo,
không xây dựng quá mức cần thiết.

==================================================
1. PHẠM VI MVP
==================================================

Chỉ triển khai các chức năng:

1. Chấm công bằng khuôn mặt qua FastAPI.
2. Kiểm soát mở cửa bằng cảm biến vân tay AS608.
3. Hai LED thường báo trạng thái: xanh GPIO47 và đỏ GPIO48.
5. Không dùng servo. Relay/cơ cấu cửa là tùy chọn và mặc định tắt cho tới khi
   xác nhận phần cứng, nguồn riêng và GPIO an toàn.
6. Google Sheets là kho dữ liệu chính, được truy cập qua Google Apps Script Web App.
7. MQTT Mosquitto dùng cho heartbeat, event, command và response.
8. Node-RED Dashboard cơ bản.
9. Chống chấm công lặp trong 30 giây.
10. Mỗi ngày tối đa một CHECK_IN và một CHECK_OUT.
11. Một ca làm cố định.
12. Google Drive chỉ lưu ảnh enrollment nếu bật rõ ràng; mặc định chỉ lưu embedding.

Không triển khai trong MVP:

- RBAC nhiều cấp.
- Nhiều ca làm.
- Ca qua đêm.
- Phát hiện khuôn mặt trực tiếp trên ESP32.
- Nhận diện khuôn mặt trực tiếp trên ESP32.
- Offline queue phức tạp.
- Cho người dùng sửa trực tiếp các sheet nghiệp vụ thay cho API.
- Dashboard quá nhiều biểu đồ.
- Microservice.
- Kubernetes.
- Docker.
- Huấn luyện model khuôn mặt từ đầu.
- RFID RC522; tạm hoãn ngày 2026-11-21 cho đến khi hệ thống lõi ổn định.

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

- TFT ILI9341 SCK = GPIO42, MOSI = GPIO41, MISO = GPIO40.
- TFT CS = GPIO21, DC = GPIO1; RESET và backlight không chiếm GPIO.
- TFT touch và khe microSD không sử dụng.
- AS608 ESP_RX = GPIO14.
- AS608 ESP_TX = GPIO38.
- Nút CANCEL/RESET camera = GPIO2, active-low, nối giữa GPIO2 và GND.
- LED xanh thường = GPIO47, active-high, nối tiếp điện trở 220–330 Ω xuống GND.
- LED đỏ thường = GPIO48, active-high, nối tiếp điện trở 220–330 Ω xuống GND.
- Nút quét mặt = GPIO39, active-low, nối giữa GPIO39 và GND, dùng pull-up nội bộ.
- Kết quả face giữ trên TFT/LED 5 giây; sau đó hai LED tắt và TFT trở về READY.

Không sử dụng:

- GPIO35, GPIO36, GPIO37 vì PSRAM.
- GPIO0, GPIO3, GPIO45, GPIO46 vì boot/strapping.
- GPIO43, GPIO44 vì UART debug.
- GPIO19/20 là USB native nhưng được dùng làm I2C SDA/SCL cho PCA9685 trong
  cấu hình hiện tại; board nạp qua CH343/UART0 ở GPIO43/44 nên không dùng USB
  native đồng thời.

Lưu ý:

- GPIO38, GPIO39 và GPIO40 vốn liên quan microSD, vì vậy không cắm thẻ và không khởi tạo SD.
- PCA9685 SDA=GPIO47, SCL=GPIO48, servo SG90 ở channel 0 chỉ mô phỏng cửa;
  hai LED trạng thái được tháo/tắt khi dùng I2C, relay vẫn tắt mặc định.
- TFT chỉ nhận logic 3.3V từ ESP32; phải xác nhận điện áp VCC/backlight đúng theo
  module thật trước khi cấp nguồn.
- Kiểm tra điện áp UART TX của AS608 trước khi nối với ESP32.
- GPIO2 không còn dùng cho buzzer.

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
- machine.SPI cho TFT ILI9341.
- Native `jpeg` decoder của camera firmware để đưa JPEG QVGA/VGA lên TFT RGB565.
- machine.Pin cho hai LED thường xanh GPIO47 và đỏ GPIO48.
- machine.Pin `PULL_UP` cho nút quét mặt GPIO39; debounce 50 ms và chờ thả nút.
- machine.Pin `PULL_UP` cho nút CANCEL/RESET GPIO2.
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
→ Apps Script Web API
→ Google Sheets
→ trả kết quả cho ESP32.

Khuôn mặt chỉ dùng chấm công, không mở cửa.

Luồng vân tay:

AS608
→ tìm Finger ID
→ ESP32 publish MQTT `ACCESS_REQUEST`
→ FastAPI chuyển yêu cầu tới Apps Script
→ Apps Script kiểm tra device + fingerprint credential + employee
→ ghi `AccessEvents` với `GRANTED` hoặc `DENIED`
→ FastAPI publish response
→ ESP32 hiển thị tên/kết quả trên TFT và hai LED
→ chỉ kích relay cục bộ nếu `GRANTED` và relay đã được cấu hình an toàn.

Vân tay chỉ dùng kiểm soát cửa, không tạo bản ghi chấm công.

RFID RC522 không nằm trong runtime hiện tại; chỉ xem xét lại sau khi hệ thống lõi
Face + AS608 + camera/TFT ổn định hoàn toàn.

Node-RED:

- Subscribe MQTT để xem trạng thái realtime.
- Gọi FastAPI REST để xem lịch sử và CRUD nhân viên.
- Dashboard không có nút mở cửa.
- Node-RED không truy cập Google Sheets hoặc Apps Script trực tiếp.
- Node-RED không tự quyết định nghiệp vụ.

Google Sheets và Apps Script:

- Google Sheets là kho dữ liệu chính của MVP.
- Apps Script là cổng lưu trữ duy nhất và cung cấp JSON API cho FastAPI.
- FastAPI xử lý Face AI và nghiệp vụ; Apps Script kiểm tra lại các bất biến dữ
  liệu trong vùng `LockService` trước khi ghi.
- ESP32, Dashboard và Node-RED không gọi Apps Script trực tiếp.
- API dùng token lưu trong `.env` và Script Properties; không commit token.
- Không công khai ảnh khuôn mặt bằng `ANYONE_WITH_LINK`.

==================================================
5. QUY TẮC NGHIỆP VỤ
==================================================

Attendance:

- Runtime mới chỉ dùng `source = face`; dữ liệu fingerprint cũ được giữ để đọc lịch sử.
- Lần đầu trong ngày là CHECK_IN.
- Lần thứ hai là CHECK_OUT.
- Không ghi quá hai lượt mỗi ngày.
- Chống lặp trong 30 giây.
- Chống lặp áp dụng cho các lượt chấm công khuôn mặt của cùng employee.
- event_id phải unique.
- Gửi lại event_id không tạo bản ghi mới.
- Dùng thời gian của server.
- Timezone Asia/Ho_Chi_Minh.

Access:

- Vân tay đã bind với employee active và device active trả `GRANTED`.
- Device/credential/employee không tồn tại hoặc inactive trả `DENIED`.
- Mọi quyết định được ghi idempotent vào `AccessEvents`.
- Mất MQTT/backend, response lỗi hoặc timeout luôn giữ cửa khóa.
- Relay chỉ kích khi `GRANTED`; cấu hình mặc định không có GPIO relay.

Một ca cố định:

- SHIFT_START mặc định 08:00.
- SHIFT_END mặc định 17:00.
- Cấu hình bằng biến môi trường.
- Tính late_minutes.
- Tính early_leave_minutes.
- Tính working_minutes khi có CHECK_OUT.

==================================================
6. MQTT CONTRACT
==================================================

Sử dụng các topic:

smart-attendance/{device_id}/status

smart-attendance/{device_id}/events/access

smart-attendance/{device_id}/events/security

smart-attendance/{device_id}/commands/enroll-fingerprint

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

GET /api/v1/devices
GET /api/v1/devices/{device_id}

Có thể thêm endpoint cần thiết nhưng không xây dựng API dư thừa.

Không đặt logic nghiệp vụ trực tiếp trong route. Route phải gọi service.

==================================================
8. GOOGLE SHEETS DATA STORE TỐI THIỂU
==================================================

Sử dụng một Google Spreadsheet và các worksheet cố định. `employee_id` tiếp tục
là số nguyên dương để giữ nguyên REST API hiện tại; Apps Script cấp số dưới
`ScriptLock`. Event, profile, enrollment, command và request ID dùng UUID v4.
Hàng tiêu đề là contract và không được đổi thủ công.

Employees
- employee_id unique
- employee_code unique
- full_name
- active
- active_face_enrollment_id nullable
- created_at
- updated_at

FaceProfiles
- profile_id unique
- enrollment_id
- employee_id
- profile_index
- embedding_base64
- model_name
- created_at
- drive_file_id nullable

FingerprintCredentials
- credential_id unique
- employee_id
- device_id
- finger_id
- active
- unique(device_id, finger_id)

AttendanceEvents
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

AccessEvents
- event_id unique
- employee_id nullable
- device_id
- uid_normalized
- result
- reason
- event_time
- command_id nullable, giữ rỗng vì không dùng remote door command
- execution_status = AUTHORIZED_PENDING_ACTUATOR hoặc NOT_EXECUTED

Devices
- device_id unique
- name
- active
- last_seen_at
- firmware_version
- status

RequestLog
- request_id unique
- action
- response_json
- created_at

Google Sheets không có foreign key hoặc transaction. Apps Script bắt buộc:

- Dùng `LockService.getScriptLock()` cho mọi thao tác read-check-write.
- Kiểm tra token trước khi đọc hoặc ghi dữ liệu nhạy cảm.
- Chống trùng `employee_code`, `event_id`, `(device_id, finger_id)` và
  `uid_normalized` bằng code.
- Dùng `RequestLog` để trả lại cùng kết quả khi FastAPI retry một action ghi có
  cùng `request_id`; cùng request ID nhưng khác action phải bị từ chối.
- Ghi batch bằng `setValues()`, không `appendRow()` lặp trong vòng lặp lớn.
- Không tự tạo nhân viên khi nhận attendance của ID không tồn tại.
- Chỉ dùng thời gian server theo `Asia/Ho_Chi_Minh`.
- Trả JSON theo envelope `success`, `data`, `error` thống nhất với FastAPI.

Migration Apps Script đã vượt toàn bộ kiểm thử. Schema/code MySQL cũ đã được
loại khỏi working tree; lịch sử Git vẫn giữ bản dự phòng.

==================================================
9. CẤU TRÚC THƯ MỤC ĐƠN GIẢN
==================================================

Target sau migration:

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
│   ├── tft_display.py
│   ├── fingerprint.py
│   ├── wifi_manager.py
│   └── mqtt_client.py
│
├── backend/
│   ├── main.py
│   ├── face_service.py
│   ├── attendance_service.py
│   ├── employee_service.py
│   ├── sheets_repository.py
│   ├── mqtt_service.py
│   ├── mock_camera_receiver.py
│   └── requirements.txt
│
├── google_apps_script/
│   ├── Code.gs
│   ├── Setup.gs
│   └── appsscript.json
│
├── tests/
│   └── README.md
│
└── docs/
    └── PROJECT_STRUCTURE.md

Quy tắc migration:

- Apps Script integration đã đạt; MySQL legacy đã được dọn khỏi working tree.
- Giữ nguyên REST API công khai để firmware và giao diện không phải đổi theo
  persistence.
- `sheets_repository.py` là adapter duy nhất trong FastAPI được biết URL/token
  Apps Script.
- Apps Script source phải nằm trong repository; deployment ID, Spreadsheet ID,
  Drive folder ID và token không được commit.
- Không sao chép nguyên script nhóm gửi nếu chưa sửa các lỗi contract và bảo
  mật đã liệt kê ở Mục 10.
- Không tạo thêm nhiều thư mục hoặc dependency nếu chưa cần.
- Không dùng Docker hoặc WSL.

Chạy trực tiếp trên Windows:

- FastAPI chạy trong Python virtual environment.
- Apps Script và Google Sheets chạy trên Google Workspace.
- Mosquitto cài trực tiếp.
- Node-RED cài trực tiếp.
- MicroPython upload bằng Thonny hoặc mpremote.

File thật chứa secret:

- .env
- firmware/secrets.py

Hai file này phải nằm trong `.gitignore`. Apps Script secret nằm trong Script
Properties, không nằm trong source `.gs`.

==================================================
10. GOOGLE SHEETS
==================================================

Google Sheets + Apps Script là persistence chính của MVP theo quyết định của
nhóm ngày 2026-11-12.

Luồng:

FastAPI
→ HTTPS JSON
→ Apps Script Web App
→ Google Sheets.

Face enrollment:

3–5 JPEG
→ FastAPI kiểm tra đúng một khuôn mặt mỗi ảnh
→ SFace tạo embedding
→ chuẩn hóa float32 và mã hóa Base64
→ Apps Script ghi `FaceProfiles`
→ cập nhật `Employees.active_face_enrollment_id`.

Quy tắc:

- Chỉ FastAPI được gọi Apps Script; ESP32 và giao diện gọi FastAPI.
- Apps Script có `doGet` cho health và `doPost` cho action JSON.
- API token nằm trong `.env` và Script Properties, không nằm trong URL và
  không được commit.
- Dùng `LockService` cho thao tác ghi có kiểm tra uniqueness/idempotency.
- `event_id` chống ghi trùng và cùng event phải trả lại kết quả đã lưu.
- Attendance dùng một sheet `AttendanceEvents`, không tạo một sheet mới mỗi
  ngày; báo cáo ngày/tháng là view hoặc sheet báo cáo riêng.
- Mặc định không lưu JPEG enrollment sau khi tạo embedding.
- Nếu bật lưu ảnh, file nằm trong thư mục Drive riêng tư và sheet chỉ giữ
  `drive_file_id`; không dùng `ANYONE_WITH_LINK` hay URL công khai.
- FastAPI cache embedding đang active trong RAM và refresh sau enrollment,
  delete hoặc theo TTL; nhận diện không gọi Sheets cho từng phép so sánh.
- Apps Script lỗi thì request ghi thất bại rõ ràng; FastAPI không được trả
  thành công giả.
- Quota, timeout và lỗi mạng phải có timeout/retry hữu hạn ở FastAPI.

Đoạn Apps Script do thành viên nhóm cung cấp chỉ là bản tham khảo. Không deploy
nguyên trạng vì chưa có token, `LockService`, embedding SFace, CHECK_OUT,
duplicate window 30 giây, event idempotency và đang công khai ảnh Drive.

==================================================
11. CÁCH LÀM VIỆC
==================================================

Không viết toàn bộ dự án trong một lần.

Thực hiện lần lượt theo giai đoạn:

Giai đoạn 0: MicroPython camera feasibility.
Giai đoạn 1: Cập nhật kiến trúc và contract cho Google Sheets + Apps Script.
Giai đoạn 2: Điều chỉnh repository và cấu hình migration.
Giai đoạn 3: Hardware smoke test.
Giai đoạn 4: Google Sheets + Apps Script foundation.
Giai đoạn 5: EmployeeService và AttendanceService trên Apps Script.
Giai đoạn 6: Face AI và lưu face embedding trên Google Sheets.
Giai đoạn 7: Firmware camera và HTTP.
Giai đoạn 8: AS608 driver, enrollment, credential mapping và MQTT foundation.
Giai đoạn 9: AS608 fingerprint access; tiếp tục tạm hoãn RC522.
Giai đoạn 10: MQTT heartbeat và command.
Giai đoạn 11: Node-RED Dashboard.
Giai đoạn 12: Báo cáo và định dạng Google Sheets.
Giai đoạn 13: Tích hợp, test và demo.

Trạng thái ngày 2026-11-22: Giai đoạn 9 đã PASS soak 30 phút với 180/180
mẫu health, không có lỗi. Giai đoạn 10 đã có heartbeat 15 giây, retained Last
Will, stale timeout 45 giây và command `capture-face` chạy thật với response
`ACCEPTED`/`COMPLETED`. Command trùng ID không chạy lại. Đường đi
`enroll-fingerprint` đã PASS validation; enroll thật cần thao tác hai lần đặt tay.
Test restart dịch vụ Mosquitto thật còn chờ quyền quản trị Windows.

Giai đoạn 11 đang thực hiện. Source đã có Apps Script action `access.list`,
repository/service FastAPI và endpoint `GET /api/v1/access-events`. FlowFuse
Dashboard 2 v1.37.0 đã được cài trong thư mục Node-RED của người dùng; flow dự án
được giữ riêng ở `nodered/smart-attendance-flow.json` để không ghi đè các flow
DHT22/Wokwi cũ. Full suite hiện có 116 test PASS, 6 integration test tùy chọn
skip. Flow đã được hợp nhất vào Node-RED mà không xóa flow cũ; còn phải deploy
Apps Script version mới và kiểm thử bảng `AccessEvents` thật trước khi đánh dấu
Giai đoạn 11 hoàn tất.

Địa chỉ giao diện demo duy nhất là
`http://127.0.0.1:1880/dashboard/smart-attendance`. Form đăng ký khuôn mặt đã
được tích hợp trực tiếp; `/face-test` chỉ là trang kỹ thuật dự phòng.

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
- Hai LED thường báo đúng xanh/đỏ, không cùng sáng và không làm ESP32 reset.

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

Google Sheets + Apps Script:

- event_id unique.
- Gửi lại event không tạo dữ liệu trùng.
- `LockService` ngăn hai request cạnh tranh ghi trùng.
- Tối đa hai attendance mỗi ngày.
- API token sai bị từ chối.
- Embedding round-trip Base64 khôi phục đúng 128 float32 hữu hạn.
- Ảnh Drive không được chia sẻ công khai.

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
- Không có nút mở cửa; chỉ xem lịch sử GRANTED/DENIED.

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

1. Kiểm tra Apps Script Web App health và quyền truy cập Spreadsheet.
2. Khởi động Mosquitto.
3. Khởi động FastAPI.
4. Khởi động Node-RED.
5. Khởi động ESP32, hai LED xanh/đỏ đều tắt ở trạng thái sẵn sàng.
6. Dashboard hiển thị ESP32 online.
7. Đăng ký 3–5 ảnh cho một nhân viên và thấy embedding trong `FaceProfiles`.
8. Nhân viên dùng khuôn mặt tạo CHECK_IN.
9. Thử lại trong 30 giây và bị từ chối duplicate.
10. Dùng fingerprint tạo CHECK_OUT.
11. Reboot ESP32 và xác nhận camera/AS608/TFT/hai LED khởi tạo lại an toàn.
12. Xem dữ liệu nhất quán trong Google Sheets và Dashboard.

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
- Cho phép sửa trực tiếp sheet nghiệp vụ mà không qua Apps Script validation.
- Mobile app.
- Nhiều thiết bị.
- Audit log đầy đủ.

==================================================
15. NHIỆM VỤ HIỆN TẠI
==================================================

Tiếp tục Giai đoạn 11 theo thứ tự: deploy Apps Script có `access.list`, import
flow Node-RED mà không ghi đè flow cũ, xác nhận FastAPI/Mosquitto/ESP32 đang chạy,
sau đó kiểm thử status, attendance, access history và giao diện dashboard thật.
Chỉ khi các mục này ổn định mới chuyển Giai đoạn 12.

==================================================
16. TIẾN ĐỘ THỰC TẾ ĐẾN 2026-11-21
==================================================

- Giai đoạn 4–6 đã deploy và PASS integration thật trên Apps Script Version 4.
- Giai đoạn 7 camera OV5640 đã PASS trên ESP32-S3-CAM thật.
- Source Stage 8 đã có AS608, MQTT, FastAPI fingerprint adapter và Apps Script
  `fingerprints.bind`/`fingerprints.resolve`; sau khi thêm Stage 9, full suite mới
  nhất có 101 test PASS, 6 test opt-in skip.
- AS608 thật trên COM19 chạy 57.600 baud, capacity 300, security level 3. Năm
  template test cũ đã xóa theo yêu cầu; slot 1 và 2 được enroll lại.
- Module thật không hỗ trợ ổn định high-speed search `0x1B` (status `0x17`).
  Production driver đã chuyển sang search chuẩn `0x04`; `scan_once()` PASS với
  `finger_id=1`, confidence 122.
- ESP32 đã kết nối Wi-Fi và Mosquitto LAN cổng 1883; broker event-response test
  PASS.
- Apps Script Stage 8 đã deploy thành Version 5 ngày 2026-11-19; health/setup và
  `fingerprints.resolve` read-only đã PASS trên deployment thật.
- Stage 8 đã đóng ngày 2026-11-19: slot 1 bind với Employee 9 (NV01, Trí), AS608
  trả confidence 196, MQTT response `COMPLETED`, event
  `142b4ff5-7f49-4cd1-83ee-95bfb76804bc` được đọc lại từ Google Sheets với
  `source=fingerprint`, `CHECK_IN`, confidence rỗng. Replay cùng event ID không
  tạo row thứ hai; probe slot lạ trả `FINGERPRINT_NOT_REGISTERED`.
- Source Stage 9 đã đổi AS608 sang access: topic `events/access`, action
  `ACCESS_REQUEST`, Apps Script `access.process_fingerprint` và `AccessEvents`.
  Quét vân tay không gọi `AttendanceService`. Relay fail-secure hiện tắt vì
  `DOOR_RELAY_PIN=None`; GPIO47/48 vẫn dùng cho hai LED xanh/đỏ. Source, mock test
  và broker integration test đã PASS trước khi triển khai thật.
- Apps Script Version 6 đã deploy ngày 2026-11-22 và health thật trả
  `api_version=stage9-fingerprint-access-v1`, `setup_ready=true`. FastAPI đã
  restart bằng source mới. Firmware mới đã nạp COM19; lượt thật `finger_id=1`,
  confidence `163`, event `b45fc4e2-453d-49c8-a64c-7208131f3f41` trả
  `COMPLETED/GRANTED` cho Employee 9. Relay vẫn bị vô hiệu hóa an toàn; còn chờ
  người dùng xác nhận trực quan TFT/LED và chưa kiểm thử cơ cấu cửa thật.
- `AUTO_START_FINGERPRINT_ACCESS=True` đã được bật trên COM19 ngày 2026-11-22.
  Camera server và AS608 dùng chung một `WiFiManager` để tránh lỗi kết nối đồng
  thời, đồng thời có workflow lock để không ghi đè TFT/LED. Boot thật đã hiện
  AS608 loop + device HTTP + GPIO39 + GPIO2; đặt ngón tự động trả `GRANTED` và
  tự dọn TFT/hai LED sau 5 giây, không cần lệnh REPL.
- Stability gate trước Stage 9 đã PASS ngày 2026-11-19: camera + Wi-Fi + TFT chạy
  602,4 giây, 112/112 snapshot JPEG hợp lệ, không reset hoặc tự tắt preview. Sau
  lệnh stop, `camera_active=false` và `preview_active=false`.
- Nút RESET camera GPIO2 không chỉ gọi native `deinit`: firmware còn giành lại
  XCLK GPIO15 và ép LOW, đồng thời công bố `camera_clock_stopped` trong device
  health. Vì phần cứng đang dùng `PWDN=-1`, RESET không cắt nguồn 3,3 V của
  OV5640; muốn tắt nguồn hoàn toàn cần PWDN thật hoặc mạch công tắc nguồn.
- LCD1602 đã được thay bằng target TFT SPI 2.8 inch 240x320; controller
  `ILI9341` được người dùng xác nhận ngày 2026-11-19. TFT thật đã nhận SPI và hiện
  màu đỏ; layout attendance tổng hợp chạy không exception. Source có driver,
  JPEG preview, attendance overlay và fail-open; cấu hình thật đã bật TFT.
  Touch/microSD chưa dùng. Chưa xác nhận trực quan đủ toàn bộ màu, JPEG và overlay
  nên HW-13 chỉ được ghi kiểm tra một phần, dù cổng ổn định 10 phút đã PASS.
- Ngày 2026-11-21, luồng quét mặt đã thêm preview cục bộ: ba frame QVGA liên
  tiếp được scale phủ TFT landscape 320×240 trước ảnh VGA nhận diện. Driver hỗ
  trợ cả `decode_into()` mới và `decode()` của firmware camera v0.5.0 đang nạp.
  Test an toàn không gửi attendance trên COM19 PASS với ba JPEG 9.744/11.037/
  7.103 byte; heap sau frame cuối còn 8.047.424 byte, camera deinit và XCLK LOW.
