# Smart Attendance — Trạng thái và hướng dẫn chạy

## Trạng thái dự án

```text
STAGE_0_STATUS = HARDWARE_VALIDATED
STAGE_1_STATUS = COMPLETED
STAGE_2_STATUS = COMPLETED
STAGE_3_STATUS = ACCEPTED_WITH_PARTIAL_SOAK
STAGE_4_STATUS = COMPLETED
STAGE_5_STATUS = COMPLETED
STAGE_6_STATUS = WAITING_FOR_REAL_FACE_VALIDATION
```

ESP32-S3-CAM đã chạy được MicroPython, nhận OV5640, Flash 16 MiB và PSRAM 8 MiB.
Chuỗi chính đạt 100/100 JPEG VGA, Wi-Fi reconnect 1/1 và upload 20/20. Bài soak
camera + Wi-Fi chạy ổn 6 phút 13 giây rồi được người dùng dừng, nên Giai đoạn 3
được chấp nhận để tiếp tục nhưng không ghi sai HW-11 thành PASS 10 phút.

Dự án đang ở **Giai đoạn 6 — Face AI**. YuNet/SFace, enrollment, recognition,
xóa profile và luồng recognition → AttendanceService đã vượt qua test model,
MySQL và HTTP multipart bằng ảnh mẫu. Chưa đánh dấu hoàn tất cho tới khi kiểm
thử enrollment/recognition với 3–5 người thật dùng trong demo.

## Tài liệu thiết kế Giai đoạn 1

- [Kiến trúc hệ thống](docs/SYSTEM_ARCHITECTURE.md)
- [REST API contract](docs/REST_API_CONTRACT.md)
- [MQTT contract](docs/MQTT_CONTRACT.md)
- [Mô hình dữ liệu](docs/DATA_MODEL.md)
- [Kiểm thử phần cứng bị hoãn](docs/DEFERRED_HARDWARE_TESTS.md)

Giai đoạn 6 chưa triển khai MQTT, AS608, RC522, servo, Node-RED hoặc Google
Sheets. Face AI chỉ tạo attendance và không gửi lệnh mở cửa.

Cây thư mục và trách nhiệm của từng vùng được mô tả tại
[`docs/PROJECT_STRUCTURE.md`](docs/PROJECT_STRUCTURE.md).

## Giai đoạn 4 — thiết lập MySQL và FastAPI

### 1. Cài MySQL trực tiếp trên Windows

Cài MySQL Community Server 8.x bằng MySQL Installer, bật Windows service và ghi
nhớ user/password cục bộ. Dự án không dùng Docker hoặc WSL.

Kiểm tra MySQL client:

```powershell
mysql --version
```

### 2. Tạo cấu hình backend cục bộ

```powershell
Copy-Item .\.env.example .\.env
notepad .\.env
```

Thay `MYSQL_USER` và `MYSQL_PASSWORD` bằng credential MySQL cục bộ. `.env` đã
nằm trong `.gitignore` và không được commit.

### 3. Tạo schema và seed demo

Từ thư mục gốc dự án:

```powershell
mysql --user=root --password --execute="SOURCE database/schema.sql"
```

`database/schema.sql` tạo database `smart_attendance`, 8 bảng theo data
contract, khóa ngoại, unique constraint, index, một thiết bị và ba nhân viên
demo. Script không drop bảng và có thể chạy lại.

### 4. Cài dependency và kiểm tra database

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
.\.venv\Scripts\python.exe -m backend.database
```

Lệnh thứ hai chỉ PASS khi `.env`, MySQL service, database và quyền user đều hợp
lệ.

### 5. Chạy FastAPI chính

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

Các endpoint hoạt động trong Giai đoạn 4:

- `GET /health` — tương thích hướng dẫn cũ.
- `GET /api/v1/health` — health contract chính thức.
- `GET /api/v1/employees` — danh sách, phân trang và tìm kiếm.
- `POST /api/v1/employees` — tạo nhân viên.
- `GET /api/v1/employees/{employee_id}` — chi tiết nhân viên.
- `PATCH /api/v1/employees/{employee_id}` — đổi tên/trạng thái.
- `GET /docs` — Swagger UI.

Chạy kiểm thử không cần MySQL:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_*.py" -v
```

## Giai đoạn 5 — AttendanceService

`backend/attendance_service.py` là điểm duy nhất áp dụng nghiệp vụ chấm công:

- Chỉ nhận nguồn `face` hoặc `fingerprint`; RFID không tạo attendance.
- `event_id` UUID v4 là khóa idempotency; gửi lại trả đúng kết quả cũ.
- Event đầu ngày là `CHECK_IN`, event thứ hai là `CHECK_OUT`, tối đa hai event.
- Chống trùng trong khoảng dưới 30 giây cho cùng nhân viên, kể cả khác nguồn.
- Dùng thời gian server UTC+7 và cấu hình `SHIFT_START`, `SHIFT_END` trong `.env`.
- Giao dịch MySQL khóa row nhân viên để tuần tự hóa các request cạnh tranh.

Endpoint mới:

- `GET /api/v1/attendance` — lọc theo khoảng ngày, nhân viên, thiết bị, nguồn và
  phân trang.

Giai đoạn này cố ý không tạo endpoint công khai để ghi attendance. Các adapter
face/fingerprint tương lai sẽ gọi AttendanceService sau khi xác thực danh tính.

Chạy toàn bộ kiểm thử với MySQL thật:

```powershell
$env:RUN_MYSQL_INTEGRATION_TESTS='1'
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_*.py" -v
Remove-Item Env:\RUN_MYSQL_INTEGRATION_TESTS
```

## Giai đoạn 6 — Face AI

Backend dùng YuNet để phát hiện khuôn mặt và SFace để tạo embedding 128 chiều.
Ảnh JPEG chỉ được xử lý trong RAM; MySQL chỉ lưu embedding trong
`face_profiles`, không lưu ảnh thô.

### 1. Cài dependency và tải model

Từ thư mục gốc `smart-attendance`:

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
.\.venv\Scripts\python.exe -m backend.download_face_models
```

Script tải hai model ONNX từ OpenCV Zoo, kiểm tra SHA-256 và đặt chúng trong
`backend/models/`. Các file model được `.gitignore` bỏ qua.

### 2. Chạy API

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

Mở `http://127.0.0.1:8000/docs` để sử dụng:

- `POST /api/v1/faces/enroll`: `employee_id` và 3–5 JPEG, mỗi ảnh phải có đúng
  một khuôn mặt.
- `POST /api/v1/faces/recognize`: `device_id`, UUID v4 `event_id`, UUID v4
  `correlation_id` và một JPEG.
- `DELETE /api/v1/faces/{employee_id}`: vô hiệu hóa profile, không xóa nhân viên.

Giao diện kiểm thử đơn giản cho người dùng:

```text
http://127.0.0.1:8000/face-test
```

Trang này cho phép tạo/chọn nhân viên, kéo thả 3–5 ảnh có xem trước, tự tạo UUID
khi nhận diện và xem lịch sử attendance. Nó chỉ gọi các API hiện có và không
thay thế Node-RED Dashboard của giai đoạn sau.

Ngưỡng cosine mặc định `0.363` lấy từ mốc LFW của SFace và cấu hình bằng
`FACE_RECOGNITION_THRESHOLD`. Phải đo lại bằng ảnh thật của nhóm demo trước khi
chốt ngưỡng; không được đánh giá độ chính xác chỉ từ ảnh mẫu.

### 3. Chạy test backend, MySQL và model

```powershell
$env:RUN_MYSQL_INTEGRATION_TESTS='1'
$env:RUN_FACE_MODEL_TESTS='1'
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_*.py" -v
Remove-Item Env:\RUN_MYSQL_INTEGRATION_TESTS
Remove-Item Env:\RUN_FACE_MODEL_TESTS
```

Điều kiện đóng Giai đoạn 6 còn thiếu: enrollment và nhận diện đúng 3–5 người
thật, kiểm tra `NO_FACE`, `MULTIPLE_FACES`, `NOT_RECOGNIZED` và hiệu chỉnh ngưỡng
trong điều kiện ánh sáng demo.

## Firmware được chọn

Không dùng firmware `ESP32_GENERIC_S3` chính thức như một giải pháp hoàn chỉnh:
biến thể đó hỗ trợ ESP32-S3 và PSRAM nhưng không mặc định chứa native camera
module.

Firmware thực sự vượt qua bài test phần cứng là bản phát hành `v0.5.0` của
`micropython-camera-API`:

```text
mpy_cam-v1.26.1-ESP32_GENERIC_S3-SPIRAM_OCT.zip
ZIP SHA-256: eadfcd514722bb7a6aeb2878b93ed4875c32f9d02e48d5069ba2dabfc1ce9bf
BIN SHA-256: 8ac359241ee39799d71bec0212238b2e02f8c5162f407157cf61d2be69b1786b
```

Bản `v0.6.2` ban đầu trong thư mục `firmware/` nhận đủ Flash/PSRAM nhưng gặp
`FB-OVF` khi chuyển OV5640 sang JPEG VGA trên bo này. Giai đoạn 4 không thay đổi
binary/ZIP lịch sử đó; không dùng lại `firmware.bin` hiện có để reflash nếu chưa
đối chiếu checksum với binary v0.5.0 ở trên.

Lý do chọn:

- Target là `ESP32_GENERIC_S3`.
- Variant `SPIRAM_OCT` phù hợp 8 MB Octal PSRAM của N16R8.
- Firmware có native `camera` module và driver liệt kê hỗ trợ OV5640.
- Binary generic nhận pin camera lúc tạo `Camera`, nên không cần giả định bo dùng
  pinout của một model có sẵn.
- Script dùng `fb_count=1`, JPEG VGA 640×480 và chỉ giữ một frame tại một thời
  điểm.

Pin được truyền đúng theo `PROJECT_CONTEXT.md`:

```text
SIOD=4, SIOC=5, VSYNC=6, HREF=7, XCLK=15, PCLK=13
D0=11, D1=9, D2=8, D3=10, D4=12, D5=18, D6=17, D7=16
PWDN=-1, RESET=-1
```

Không cắm thẻ microSD và không khởi tạo SD trong test.

## 1. Tạo môi trường Python trên Windows

Mở PowerShell tại thư mục `smart-attendance`:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
```

Nếu PowerShell chặn script kích hoạt, có thể chạy trực tiếp:

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
```

## 2. Chạy các FastAPI app hiện tại

Hai FastAPI app vẫn tách biệt theo trách nhiệm. Chỉ chạy
một trong hai lệnh dưới đây trên cổng `8000`; muốn chạy đồng thời phải chủ động
đổi cổng cho một app.

### Mock camera receiver

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.mock_camera_receiver:app --host 0.0.0.0 --port 8000
```

Server chỉ có `POST /upload-test`. Endpoint nhận `device_id` và `file` dạng
multipart, từ chối file rỗng hoặc JPEG thiếu marker `FF D8`/`FF D9`, rồi trả:

```json
{"success": true, "filename": "capture_001.jpg", "size": 12345}
```

Cho phép Python qua Windows Defender Firewall cho mạng riêng nếu Windows hỏi.

### Backend chính

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

Kiểm tra bằng trình duyệt hoặc PowerShell tại `http://127.0.0.1:8000/health`.
Response tương thích là `{"status":"ok"}`. Endpoint chính thức
`/api/v1/health` và CRUD `/api/v1/employees` được triển khai trong Giai đoạn 4.

## 3. Xác định IP máy tính

Trong PowerShell khác:

```powershell
ipconfig
```

Lấy `IPv4 Address` của adapter Wi-Fi đang cùng mạng với ESP32, ví dụ
`192.168.1.20`. Không dùng `127.0.0.1` trong cấu hình ESP32.

## 4. Tạo file secrets cục bộ

```powershell
Copy-Item .\firmware\config.example.py .\firmware\secrets.py
notepad .\firmware\secrets.py
```

Thay SSID, mật khẩu và IP máy tính. `firmware/secrets.py` đã nằm trong
`.gitignore`; không commit file này.

## 5. Flash firmware camera MicroPython

Cài công cụ:

```powershell
.\.venv\Scripts\python.exe -m pip install esptool mpremote
```

Firmware đã tải được giữ trong `firmware/` để không làm sai đường dẫn của bài
test. Có thể kiểm tra checksum archive:

```powershell
Get-FileHash .\firmware\mpy_cam-v1.27.0-ESP32_GENERIC_S3-SPIRAM_OCT.zip -Algorithm SHA256
```

Đặt bo vào download mode nếu bo yêu cầu, thay `COM4` và đường dẫn firmware bằng
giá trị thật:

```powershell
.\.venv\Scripts\python.exe -m esptool --chip esp32s3 --port COM4 erase_flash
.\.venv\Scripts\python.exe -m esptool --chip esp32s3 --port COM4 --baud 460800 write_flash 0x0 .\firmware\firmware.bin
```

Nếu flash ở 460800 không ổn định, bỏ `--baud 460800`. Sau khi flash, reset bo và
mở serial ở 115200 baud. REPL phải hiện dấu nhắc `>>>`.

## 6. Phạm vi firmware hiện tại

Bước tổ chức cấu trúc này chỉ sử dụng binary camera đã có trong `firmware/` và
không yêu cầu Docker, WSL hoặc custom build. Nếu binary không chạy trên bo thật,
việc đánh giá custom build sẽ được thực hiện ở một bước riêng sau khi có log
phần cứng.

## 7. Upload file lên ESP32

Với `mpremote`, thay `COM4` bằng cổng thật:

```powershell
.\.venv\Scripts\python.exe -m mpremote connect COM4 fs cp .\firmware\secrets.py :secrets.py
.\.venv\Scripts\python.exe -m mpremote connect COM4 fs cp .\firmware\hardware_config.py :hardware_config.py
.\.venv\Scripts\python.exe -m mpremote connect COM4 fs cp .\firmware\camera_smoke_test.py :camera_smoke_test.py
```

Với Thonny:

1. Chọn interpreter MicroPython (ESP32) và đúng cổng COM.
2. Lưu `secrets.py` vào root của thiết bị với tên `secrets.py`.
3. Lưu `hardware_config.py` vào root của thiết bị với tên `hardware_config.py`.
4. Lưu `camera_smoke_test.py` vào root của thiết bị.
5. Mở `camera_smoke_test.py` từ thiết bị và nhấn Run.

## 8. Chạy test và lưu log

Giữ mock server đang chạy, sau đó chạy bằng `mpremote`:

```powershell
.\.venv\Scripts\python.exe -m mpremote connect COM4 exec "import camera_smoke_test; camera_smoke_test.main()" 2>&1 | Tee-Object -FilePath .\stage0_hardware.log
```

Trong Thonny, chạy script rồi bấm vào Shell, nhấn `Ctrl+A`, `Ctrl+C` và dán toàn
bộ log vào file văn bản. Log phải bắt đầu từ lúc reset để giữ các dòng native
driver nhận PSRAM và cảm biến camera.

Trình tự tự động của script:

1. In thông tin firmware, kích thước flash, Python heap và IDF heap.
2. Yêu cầu đúng 16 MiB flash và một Python heap đủ lớn để chứng minh bản build
   Octal-PSRAM đang hoạt động.
3. Khởi tạo camera bằng pin cố định, JPEG VGA, một framebuffer.
4. Chụp 100 ảnh; từng ảnh phải không rỗng và có `FF D8 ... FF D9`.
5. Giải phóng framebuffer trong `finally` sau từng lần chụp.
6. Chạy `gc.collect()` và in `gc.mem_free()` sau mỗi 10 ảnh.
7. Kết nối Wi-Fi, chủ động disconnect rồi reconnect thành công một lần.
8. Chụp và gửi 20 ảnh multipart tới `/upload-test`, có socket timeout 15 giây.
9. Luôn giải phóng frame trong `finally`, kể cả khi upload lỗi.

## 9. Điều kiện đánh giá log phần cứng

Chỉ kết luận PASS khi log thật thể hiện đầy đủ:

- REPL hoạt động sau flash.
- `flash_bytes=16777216`.
- Boot log xác nhận 8 MB Octal PSRAM; heap không ở mức RAM nội nhỏ.
- Native camera driver nhận OV5640, không phải chỉ dòng mô tả do script in.
- `[RESULT] CAPTURE=100/100`.
- `[RESULT] WIFI_RECONNECT=1/1`.
- `[RESULT] UPLOAD=20/20` và server nhận đủ 20 request HTTP 200.
- Không có reset, treo hoặc traceback.
- Các mẫu `[MEM]` sau `gc.collect()` không giảm liên tục.
- `[RESULT] HARDWARE_TEST_SEQUENCE=COMPLETED`.

Log bo thật đã xác nhận toàn bộ chuỗi chính. Riêng soak camera + Wi-Fi 10 phút
được dừng thủ công ở 6 phút 13 giây, nên được ghi
`ACCEPTED_WITH_PARTIAL_SOAK`, không ghi sai thành PASS 10 phút.
