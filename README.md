# Smart Attendance — Trạng thái và hướng dẫn chạy

## Bản 2.0 dùng SQLite từ ngày 24/12/2026

Chạy `.\run-smart-attendance.cmd` như trước. FastAPI lưu dữ liệu tại
`data/smart-attendance.sqlite3` trên laptop. ESP32 và máy tính cần kết nối được
với nhau trên mạng nội bộ. Luồng quét và ghi dữ liệu không phụ thuộc Internet.
Google Sheets giữ nguyên dữ liệu trước khi chuyển. Không có đồng bộ hai chiều.

FastAPI phục vụ cả trang web và API trên cổng `8000`. Mosquitto tiếp tục dùng
cổng `1883` cho ESP32. Không cần khởi động Node-RED hay mở cổng `1880`.
Nếu đã lưu địa chỉ dashboard cũ, hãy đổi dấu trang sang trang báo cáo.

- [Báo cáo chấm công](http://127.0.0.1:8000/attendance-report)
- [Đăng ký nhân viên, khuôn mặt và vân tay](http://127.0.0.1:8000/face-enrollment)
- [Xem trước camera](http://127.0.0.1:8000/camera-preview)
- [Thử nhận diện khuôn mặt](http://127.0.0.1:8000/face-test)
- [Kiểm tra kho dữ liệu đang chạy](http://127.0.0.1:8000/api/v1/storage/health)
- [Hướng dẫn sao lưu, khôi phục và chuyển máy](docs/SQLITE.md)

## Dựng lại trên máy Windows mới

Cài Git LFS và Python 3.11, sau đó chạy các lệnh sau trong PowerShell.

```powershell
git lfs install
git clone https://github.com/trisavier/esp32-micropython.git smart-attendance2.0
Set-Location -LiteralPath .\smart-attendance2.0
git lfs pull
git lfs fsck
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt mpremote
if (!(Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
if (!(Test-Path -LiteralPath firmware/secrets.py)) { Copy-Item -LiteralPath firmware/config.example.py -Destination firmware/secrets.py }
```

Hai model đang chạy nằm trong `backend/models/`. Checkpoint và báo cáo nằm
trong [training](training/README.md). Cấu hình riêng và cơ sở dữ liệu nhân viên
được giữ ngoài Git. Nếu cài đặt mới hoàn toàn, chạy
`.\.venv\Scripts\python.exe -m backend.sqlite_admin init`. Nếu chuyển dữ liệu từ máy cũ,
xem [hướng dẫn khôi phục SQLite](docs/SQLITE.md) trước khi khởi động.

Để kết nối ESP32, cài Mosquitto và cấu hình cổng 1883 trên mạng nội bộ.
Bật `MQTT_ENABLED=true` trong `.env`. Điền Wi-Fi, địa chỉ máy chủ và các tùy chọn
phần cứng phù hợp trong `firmware/secrets.py`. Trên bo đã có MicroPython hỗ trợ
camera và JPEG, dùng `.\run-smart-attendance.cmd -FlashFirmware` để nạp mã Python.

## Xóa nhân viên

Trên laptop chạy FastAPI, mở [Đăng ký nhân viên](http://127.0.0.1:8000/face-enrollment).
Chọn một người trong danh sách, bấm **Xóa nhân viên** ở phần **Hồ sơ đang chọn**,
kiểm tra tên và mã, nhập mật khẩu quản trị dùng chung với phần xóa chấm công rồi
bấm **Xác nhận xóa**.

- Hệ thống sao lưu SQLite vào `data/backups/before-employee-delete/` trước khi xóa.
  Nếu sao lưu thất bại, hồ sơ vẫn được giữ nguyên.
- Nhân viên chưa có lịch sử chấm công, mở cửa và chưa gán vân tay sẽ được xóa
  hẳn khỏi danh sách nhân viên. Có thể dùng lại mã.
- Với hồ sơ đã có lịch sử hoặc đã gán vân tay, hệ thống giữ mã và tên để tra cứu
  báo cáo, ngừng tính vào số nhân viên đang hoạt động và thu hồi quyền mở cửa.
  Mẫu trong AS608 vẫn còn, vị trí vân tay đó vẫn được giữ riêng.
- Cả hai trường hợp đều xóa mẫu khuôn mặt của người đã chọn trong cơ sở dữ liệu
  đang dùng. Các bản sao lưu trước đó vẫn chứa dữ liệu cũ.

## Xóa lượt chấm công hôm nay

1. Trên laptop chạy FastAPI, mở [Báo cáo theo ngày](http://127.0.0.1:8000/attendance-report?view=summary).
   Chọn **Xóa** ở dòng đúng nhân viên hôm nay theo giờ Việt Nam.
2. Lần đầu, đặt mật khẩu quản trị dài 10–128 ký tự. Bước này chỉ tạo mật khẩu.
3. Kiểm tra nhân viên và phạm vi xóa, nhập mật khẩu rồi xác nhận riêng.
   Chọn **Chỉ xóa giờ ra, giữ giờ vào** (`CHECK_OUT`) hoặc **Xóa cả giờ vào
   và giờ ra** (`ALL`). Nếu mới có `CHECK_IN`, tùy chọn **Xóa giờ vào**
   (`ALL`) chỉ xóa lượt vào duy nhất.

FastAPI lưu giá trị băm có muối trong `data/.attendance-admin-v1` và tạo bản
sao đã kiểm tra tại `data/backups/before-attendance-reset/` trước mỗi lần xóa.
Lượt quét mới vẫn chịu quy tắc chống trùng 30 giây tính từ lượt gần nhất còn
lưu. Xem [quy trình và cách khôi phục](docs/SQLITE.md).

## Mô hình khuôn mặt đang cấu hình (23/12/2026)

Máy chủ hiện được cấu hình dùng `face_detection_yunet_n_640.onnx` và
`face_recognition_arcface_w600k_r50.onnx` trong `backend/models/`. Ảnh từ
ESP32-S3-CAM vẫn gửi tới FastAPI như trước; phép suy luận diễn ra trên máy tính.
ArcFace tạo vector 512 `float32`; `FACE_MODEL_NAME=arcface-w600k-r50-v1` giữ
chúng tách khỏi hồ sơ SFace 128 chiều đã lưu. Chỉ nhân viên chưa có hồ sơ
ArcFace mới cần đăng ký 3–5 ảnh. Mẫu ArcFace đã chuyển sang SQLite vẫn dùng
được ngay. Ảnh gốc cũ không
được lưu để tự chuyển đổi hồ sơ. Ngưỡng cosine `0.50` trong `.env` chỉ là giá
trị bắt đầu; cần đo với ảnh thật của người đã đăng ký và người lạ trước khi
dùng cho kiểm soát ra vào.

Hai file ONNX được sao chép từ gói `YuNet-ArcFace-Windows-x64` mà người dùng
cung cấp. File ONNX bị Git bỏ qua, vì vậy khi chuyển máy phải chép kèm chúng.
Tài liệu 640 epoch, checkpoint, số liệu và biểu đồ của YuNet nằm trong
[training/README.md](training/README.md).
Trên thiết bị, một lần bấm nút GPIO39 mở xem camera liên tục trên TFT và tự thử
nhận diện trong tối đa 30 giây. Kết quả `NO_FACE` hoặc `NOT_RECOGNIZED` hiện
ngay dưới hình camera rồi tiếp tục chờ;
khi nhận đúng nhân viên, hệ thống ghi một lượt điểm danh rồi dừng camera.
Nếu nhân viên đã CHECK_IN và CHECK_OUT trong ngày, TFT vẫn hiện tên kèm
`DONE TODAY` và server không tạo lượt thứ ba.
Nút GPIO2 dừng phiên quét và đưa màn hình về trạng thái sẵn sàng.

## Vận hành bản 2.0 ngày 24/12/2026

[Kết quả đo trên ESP32 và máy chủ, các bước còn cần xác minh](docs/REVIEW_2026-12-24.md)

Chạy `.\run-smart-attendance.cmd` từ thư mục `smart-attendance2.0`.
Sau khi sửa backend, dùng `.\run-smart-attendance.cmd -RestartBackend -NoResetDevice`.
Launcher ưu tiên cổng USB COM19 và bỏ qua Bluetooth. Khi có nhiều bộ chuyển USB
và không có COM19, đặt `$env:ESP32_PORT` thành tên cổng USB của board.
Sau khi reset, launcher đợi heartbeat mới từ thiết bị. Bản tin ONLINE lưu tại
broker từ phiên trước không xác nhận được bo đang chạy.

Camera và TFT dùng chung một JPEG VGA mỗi lần gửi. Trong lúc đợi phản hồi,
ảnh xem trước tiếp tục cập nhật. Hai nút GPIO39 và GPIO2 ghi nhận cả lần nhấn
ngắn. Nếu một ảnh mất hơn 1,5 giây để có kết quả, TFT hiện `WAITING SERVER`.
Mỗi lần gửi HTTP trong chế độ này chờ tối đa 5 giây. Khi mạng lỗi, bo thử lại
với cùng mã sự kiện trong giới hạn phiên 30 giây. Nếu TFT hiện `SERVER TIMEOUT`,
kiểm tra lịch sử trên web trước khi quét lại vì máy chủ có thể đã ghi nhận.
Chỉ báo thành công sau khi máy chủ xác nhận đã ghi SQLite. Bấm reset không hoàn tác
một sự kiện đã gửi lên máy chủ.

Log serial `[FACE] upload_ms` đo từ đầu phiên tới lúc bắt đầu gửi,
`reply_ms` đo lượt gửi và chờ phản hồi gần nhất, `total_ms` tính từ đầu phiên.
Đối với lượt khớp, `run_logs/fastapi.err.log` có dòng `Face timings` ghi
thời gian AI, so khớp và xử lý điểm danh bằng mili giây.
Sau khi kết thúc, `camera_active=false` và `camera_clock_stopped=true` là
trạng thái nghỉ bình thường. Nếu quét trùng, tên nhân viên có thể được dùng
lại trong 120 giây sau lần tra cứu. SQLite vẫn kiểm tra quy tắc điểm danh mỗi lượt.

Trang đăng ký yêu cầu chọn nhân viên trước khi lưu ảnh hoặc vân tay.
Khi đổi nhân viên, trang bỏ các ảnh chưa lưu của người trước.

## Lịch sử các giai đoạn thử nghiệm

Các mục dưới đây ghi lại cấu hình cũ dùng SFace, Google Sheets, Apps Script
và Node-RED. Dùng hướng dẫn bản 2.0 ở đầu trang để vận hành. Tệp Node-RED
cũ được lưu riêng tại `Backup/node-red-legacy/`.

```text
STAGE_0_STATUS = HARDWARE_VALIDATED
STAGE_1_STATUS = COMPLETED_REVISED_FOR_APPS_SCRIPT
STAGE_2_STATUS = COMPLETED_REVISED_FOR_APPS_SCRIPT
STAGE_3_STATUS = COMPLETED_REAL_10_MINUTE_SOAK
STAGE_4_STATUS = COMPLETED_REAL_APPS_SCRIPT_INTEGRATION_TEST
STAGE_5_STATUS = COMPLETED_REAL_APPS_SCRIPT_ATTENDANCE_TEST
STAGE_6_STATUS = COMPLETED_REAL_FACE_VALIDATION
STAGE_7_STATUS = COMPLETED_REAL_ESP32_CAMERA_HTTP_TEST
STAGE_8_STATUS = COMPLETED_REAL_AS608_MQTT_GOOGLE_SHEETS_TEST
STAGE_9_STATUS = COMPLETED_REAL_30_MINUTE_SOAK
STAGE_10_STATUS = CORE_IMPLEMENTED_PENDING_BROKER_RESTART_AND_REAL_ENROLL
STAGE_11_STATUS = IN_PROGRESS_ACCESS_API_AND_NODERED_FLOW_READY
STORAGE_TARGET = GOOGLE_SHEETS_APPS_SCRIPT
```

ESP32-S3-CAM đã chạy được MicroPython, nhận OV5640, Flash 16 MiB và PSRAM 8 MiB.
Chuỗi chính đạt 100/100 JPEG VGA, Wi-Fi reconnect 1/1 và upload 20/20. Ngày
2026-11-19, bài soak lại camera + Wi-Fi + TFT chạy đủ 602,4 giây với 112/112 JPEG
hợp lệ, không reset hoặc tự tắt preview; sau khi dừng, camera và preview đều về
trạng thái không hoạt động. HW-11 và cổng ổn định trước Giai đoạn 9 đã PASS.

Nhóm đã quyết định thay MySQL bằng Google Sheets + Apps Script vào ngày
2026-11-12. Kiến trúc/contract đã được cập nhật; EmployeeService và
AttendanceService và FaceService đã chuyển sang Apps Script và vượt kiểm thử
tích hợp lưu trữ thật. Bản MySQL cũ chỉ còn trong lịch sử Git.

YuNet/SFace, enrollment, recognition, xóa profile và luồng recognition →
AttendanceService đã có code. Embedding 128 float32 đã lưu/đọc đúng từng byte
qua Apps Script Version 4. Giai đoạn 6 đã hoàn thành kiểm thử thật với 3 người,
đủ các nhánh `NO_FACE`, `MULTIPLE_FACES`, `NOT_RECOGNIZED` và CHECK_IN/CHECK_OUT.

## Tài liệu thiết kế Giai đoạn 1

- [Kiến trúc hệ thống](docs/SYSTEM_ARCHITECTURE.md)
- [Apps Script Web API contract](docs/GOOGLE_APPS_SCRIPT_CONTRACT.md)
- [REST API contract](docs/REST_API_CONTRACT.md)
- [MQTT contract](docs/MQTT_CONTRACT.md)
- [Mô hình dữ liệu](docs/DATA_MODEL.md)
- [Kiểm thử phần cứng bị hoãn](docs/DEFERRED_HARDWARE_TESTS.md)
- [TFT ILI9341 thay LCD1602](docs/TFT_DISPLAY.md)

Apps Script đã được deploy bằng tài khoản Google thật, tạo đủ tám worksheet và
vượt health/setup/Employee CRUD/Attendance/FaceProfiles integration test ngày
2026-11-13.
Giai đoạn 8 đã có driver AS608, credential mapping Apps Script và MQTT. AS608 thật
trên COM19 đã PASS UART, enrollment
và nhận dạng; ESP32 cũng đã kết nối Mosquitto qua LAN. Apps Script Stage 8 đã
deploy thành Version 5 ngày 2026-11-19. Slot 1 đã bind với nhân viên thử nghiệm,
event MQTT thật đã trả `COMPLETED` và row Google Sheets `source=fingerprint` đã
được đọc lại đúng. Ngày 2026-11-21, kiến trúc được đổi thành camera chấm công và
AS608 kiểm soát mở cửa; RC522/RFID vẫn bị hoãn. Source Giai đoạn 9 đã có topic
`events/access`, action `access.process_fingerprint` và ghi `AccessEvents`, nhưng
Apps Script Version 6 và lượt AS608 thật đã PASS ngày 2026-11-22. Relay thật vẫn
chưa kiểm thử. Bản 2.0 dùng GPIO47/48 cho SDA/SCL của PCA9685, LED xanh
ở CH1 và đỏ ở CH2. Servo SG90 cắm trực tiếp vào CH0. Relay tắt.
Nút nhấn active-low ở GPIO39 yêu cầu đúng một lượt nhận diện khuôn mặt; firmware
chống dội 50 ms, yêu cầu thả nút trước lượt tiếp theo và bỏ qua nhấn khi camera bận.
Camera tắt ngay sau khi xử lý xong; kết quả/LED được giữ 5 giây rồi hai LED tắt và
TFT trở về `CAMERA READY` để báo rõ thiết bị đã nghỉ.
Giai đoạn 9 đã PASS soak 30 phút với 180/180 mẫu, 0 lỗi ngày 2026-11-22.
Giai đoạn 10 đã bắt đầu: ESP32 publish heartbeat retained mỗi 15 giây,
Last Will `OFFLINE`, backend validate heartbeat và đánh dấu stale sau 45 giây.
MQTT command `capture-face` đã PASS phần cứng với chuỗi `ACCEPTED` rồi
`COMPLETED`; command trùng ID chỉ phát lại response và không chạy camera lần hai.
`enroll-fingerprint` đã PASS đường đi và nhánh validation an toàn; lượt enroll
thật cần người vận hành đặt cùng một ngón tay hai lần. Giai đoạn 11 đã bổ sung
`GET /api/v1/access-events`, Apps Script `access.list`, cài FlowFuse Dashboard 2
và tạo flow riêng tại `nodered/smart-attendance-flow.json`. Flow đã được nhập
vào `%USERPROFILE%\.node-red\flows.json` bằng cách hợp nhất, giữ nguyên flow
cũ; source Apps Script mới cũng cần tạo
một deployment version mới trước khi kiểm thử dashboard với dữ liệu thật.

Địa chỉ demo của Giai đoạn 11 trước khi chuyển giao diện sang FastAPI là
`http://127.0.0.1:1880/dashboard/smart-attendance`. Dashboard đã gom trạng thái
thiết bị, lịch sử điểm danh, access vân tay và form đăng ký khuôn mặt 3–5 ảnh.
Trang `/face-test` chỉ giữ làm công cụ kỹ thuật dự phòng.

LCD1602 đã được thay trong source bằng TFT SPI 2.8 inch 240x320, controller
ILI9341 đã được người dùng xác nhận ngày 2026-11-19 và chạy landscape 320x240.
TFT thật đã nhận lệnh SPI và hiện màu đỏ; layout attendance tổng hợp chạy không
exception, sau đó camera + Wi-Fi + TFT vượt bài soak 602,4 giây. Firmware có thể
hiển thị JPEG vừa chụp, trạng thái nhận diện, tên và CHECK_IN/CHECK_OUT. Phần hiển
thị trực quan đủ toàn bộ màu/JPEG/overlay vẫn giữ trạng thái kiểm tra một phần,
không được ghi sai thành PASS toàn bộ HW-13.

Cây thư mục và trách nhiệm của từng vùng được mô tả tại
[`docs/PROJECT_STRUCTURE.md`](docs/PROJECT_STRUCTURE.md).

## Migration Google Sheets + Apps Script

Target mới:

```text
ESP32/Web → FastAPI → Apps Script Web App → Google Sheets
                            └─────────────→ Google Drive (tùy chọn, private)
```

- FastAPI chạy YuNet và ArcFace, giữ nguyên REST API.
- Apps Script xác thực token, dùng `LockService` và ghi worksheet chuẩn hóa.
- Embedding float32 được mã hóa Base64 trong `FaceProfiles`.
- Ảnh JPEG enrollment mặc định không lưu; không dùng link Drive công khai.
- Script nhóm cung cấp chỉ là tham khảo và chưa được deploy nguyên trạng.

Foundation, Employee/Attendance và FaceProfiles đã deploy, đồng thời vượt
integration test thật. Giai đoạn 6 đã hoàn thành kiểm thử nhận diện bằng ảnh
thật của 3 người. Xem contract trong `docs/`.

### Cấu hình migration đã chuẩn bị ở Giai đoạn 2

`.env.example` có các biến mới:

```dotenv
STORAGE_BACKEND=google_sheets
APPS_SCRIPT_URL=https://script.google.com/macros/s/YOUR_DEPLOYMENT_ID/exec
APPS_SCRIPT_TOKEN=YOUR_RANDOM_SECRET_TOKEN
APPS_SCRIPT_TIMEOUT_SECONDS=10
STORE_FACE_IMAGES=false
FACE_CACHE_TTL_SECONDS=300
```

`backend/sheets_repository.py` đã có HTTPS JSON transport và đã gọi deployment
thật thành công. EmployeeService, AttendanceService và FaceService dùng
repository này. Active face embedding được cache trong RAM 300 giây, prewarm
trong lúc căn chỉnh và được làm mới sau enrollment/delete. Token thật chỉ ghi trong `.env` và Script
Properties.

### Deploy Apps Script foundation — cần thực hiện trên tài khoản Google

1. Tạo một Google Spreadsheet mới, ví dụ `Smart Attendance Data`.
2. Sao chép phần ID nằm giữa `/d/` và `/edit` trong URL của Spreadsheet.
3. Mở **Extensions → Apps Script** từ Spreadsheet.
4. Chép nội dung `google_apps_script/Code.gs` và `Setup.gs` vào hai file tương
   ứng. Bật hiển thị manifest rồi chép `appsscript.json` nếu cần.
5. Trong **Project Settings → Script Properties**, thêm:

```text
SPREADSHEET_ID = ID vừa sao chép
API_TOKEN = chuỗi bí mật ít nhất 24 ký tự
```

Tạo token trên PowerShell từ thư mục dự án:

```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
```

6. Chọn hàm `setupSmartAttendance`, nhấn **Run** và cấp quyền. Hàm tạo bảy
   worksheet chuẩn; nếu gặp header sai nó dừng và không ghi đè dữ liệu.
   `RfidCards` không còn bắt buộc; nếu tab cũ vẫn tồn tại, hàm sẽ giữ nguyên tab đó.
7. Chọn **Deploy → New deployment → Web app**:
   - Execute as: **Me**.
   - Who has access: **Anyone** để FastAPI gọi được; API vẫn được bảo vệ bằng
     token.
8. Sao chép URL kết thúc bằng `/exec`.
9. Điền URL/token vào `.env` và tạm đặt:

```dotenv
STORAGE_BACKEND=google_sheets
APPS_SCRIPT_URL=https://script.google.com/macros/s/DEPLOYMENT_ID/exec
APPS_SCRIPT_TOKEN=TOKEN_VUA_TAO
```

10. Chạy integration test thật:

```powershell
$env:RUN_APPS_SCRIPT_INTEGRATION_TESTS='1'
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_stage4_apps_script_integration.py" -v
Remove-Item Env:\RUN_APPS_SCRIPT_INTEGRATION_TESTS
```

Test tạo một employee `GASTEST...`, kiểm tra create/get/list/update rồi chuyển
employee test thành inactive. Không báo Giai đoạn 4 PASS nếu chưa có output thật
từ lệnh này.

Kết quả thật ngày 2026-11-13: Web App health trả `status=ok`,
`setup_ready=true`; integration test chạy 1 test trong khoảng 24 giây và trả
`OK`. Giai đoạn 4 được đánh dấu hoàn tất. Deployment URL, Spreadsheet ID và
token thật chỉ tồn tại trong cấu hình cục bộ/Google, không ghi vào repository.

## Giai đoạn 5 — Employee/Attendance trên Apps Script

`backend/employee_service.py` và `backend/attendance_service.py` hiện gọi
`backend/sheets_repository.py`. Apps Script thực hiện các action employee,
device và attendance; toàn bộ read-check-write của attendance nằm dưới
`ScriptLock`.

Các quy tắc đã được kiểm tra thật:

- replay cùng `event_id` trả lại đúng event cũ;
- chống trùng dưới 30 giây xuyên nguồn face/fingerprint;
- event đầu ngày là `CHECK_IN`, event thứ hai là `CHECK_OUT`, event thứ ba bị từ
  chối;
- thời gian do server `Asia/Ho_Chi_Minh` quyết định;
- chuẩn hóa ngày do Google Sheets có thể trả cột ngày dưới dạng `Date`;
- hai request đồng thời được tuần tự hóa và chỉ một request được ghi.

Chạy integration test Giai đoạn 5:

```powershell
$env:RUN_STAGE5_APPS_SCRIPT_INTEGRATION_TESTS='1'
try {
    .\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_stage5_apps_script_integration.py" -v
} finally {
    Remove-Item Env:\RUN_STAGE5_APPS_SCRIPT_INTEGRATION_TESTS -ErrorAction SilentlyContinue
}
```

Kết quả thật ngày 2026-11-13 trên Apps Script Version 3: `2 tests`, thời gian
`83.717s`, kết quả `OK`. Dữ liệu test dùng mã riêng và employee test được chuyển
thành inactive để giữ audit; không báo PASS giả từ mock.

## Chạy FastAPI và kiểm thử

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

Các endpoint nền tảng:

- `GET /health` — tương thích hướng dẫn cũ.
- `GET /api/v1/health` — health contract chính thức.
- `GET /api/v1/employees` — danh sách, phân trang và tìm kiếm.
- `POST /api/v1/employees` — tạo nhân viên.
- `GET /api/v1/employees/{employee_id}` — chi tiết nhân viên.
- `PATCH /api/v1/employees/{employee_id}` — đổi tên/trạng thái.
- `GET /docs` — Swagger UI.

Chạy toàn bộ kiểm thử:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_*.py" -v
```

## Giai đoạn 6 đã hoàn thành — Face AI + Google Sheets

Backend dùng YuNet để phát hiện khuôn mặt và ArcFace để tạo vector 512 chiều.
Các giá trị `float32` little-endian được chuẩn hóa, mã hóa Base64 và lưu trong
`FaceProfiles`. Mặc định hệ thống không lưu ảnh thô.
`Employees.active_face_enrollment_id` chọn bộ ảnh đăng ký đang hoạt động.

### 1. Cài dependency và tải model

Từ thư mục gốc `smart-attendance2.0`:

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
```

Chép hai file ONNX ghi ở đầu tài liệu vào `backend/models/`. Kiểm tra đường dẫn
trong `.env` theo `.env.example` và đồng bộ góc xoay camera 90° với firmware.
Lệnh `python -m backend.download_face_models` chỉ tải bộ YuNet và SFace cũ.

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

Ngưỡng cosine đang dùng cho ArcFace là `FACE_RECOGNITION_THRESHOLD=0.50`.
Đo trên nhiều người đã đăng ký và người lạ trước khi điều chỉnh ngưỡng.

### 3. Chạy test backend, model và Apps Script thật

```powershell
$env:RUN_FACE_MODEL_TESTS='1'
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_*.py" -v
Remove-Item Env:\RUN_FACE_MODEL_TESTS
```

Kiểm tra round-trip embedding trên deployment thật:

```powershell
$env:RUN_STAGE6_APPS_SCRIPT_INTEGRATION_TESTS='1'
try {
    .\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_stage6_apps_script_integration.py" -v
} finally {
    Remove-Item Env:\RUN_STAGE6_APPS_SCRIPT_INTEGRATION_TESTS -ErrorAction SilentlyContinue
}
```

Kết quả thật ngày 2026-11-13 trên Apps Script Version 4: `1 test`, `33.849s`,
`OK`. Test tạo 3 embedding, đọc lại đúng 512 byte mỗi embedding, xóa active
pointer và chuyển employee thử thành inactive; không dùng ảnh khuôn mặt giả để
tuyên bố độ chính xác.

Kết quả kiểm thử ảnh người thật ngày 2026-11-13:

- Employee `7` đăng ký thành công 3 ảnh bằng model `opencv-sface-2021dec`; Sheets
  trả đúng 3 active profile với index `1, 2, 3`.
- Ảnh mới của Employee `7` được nhận diện đúng và tạo `CHECK_IN` lúc 18:52:22,
  `CHECK_OUT` lúc 18:56:32 qua thiết bị `esp32-s3-cam-01`; cả hai confidence
  `1.0` và đã được đọc lại từ Apps Script/Sheets.
- Ảnh một người khác chưa đăng ký trả đúng `NOT_RECOGNIZED` (`Face was not
  recognized`) và không tạo attendance.
- JPEG trống 640×480 gửi end-to-end tới `/api/v1/faces/recognize` trả đúng HTTP
  `422`, mã `NO_FACE` và không tạo attendance.
- Employee `8` (Phương) đăng ký thành công 3 ảnh; Sheets trả đúng 3 active
  profile. Một ảnh mới được nhận diện đúng và tạo `CHECK_IN` lúc 20:01:54 với
  confidence `1.0`.
- Nhân viên thử nghiệm có 3 active profile và đã tạo đủ `CHECK_IN`, `CHECK_OUT`.
- Employee `10` (Luân) có 3 active profile, được nhận diện đúng và đã tạo
  `CHECK_IN`. Đến ngày 2026-11-14 đã xác nhận đủ 3 người demo bằng dữ liệu thật.
- Một JPEG chứa đồng thời hai khuôn mặt trả đúng HTTP `422`, mã
  `MULTIPLE_FACES` (`Expected exactly one face, detected 2`). Kiểm tra trực tiếp
  sau đó xác nhận số attendance của Employee `8`, `9`, `10` vẫn lần lượt là
  `1`, `2`, `1`, nên request bị từ chối không tạo attendance.

Giai đoạn 6 đã đóng ngày 2026-11-14: enrollment và nhận diện đúng 3 người thật,
kiểm tra đủ `NO_FACE`, `MULTIPLE_FACES`, `NOT_RECOGNIZED`, CHECK_IN/CHECK_OUT và
không có luồng mở cửa.

## Giai đoạn 7 hiện tại — ESP32 Camera + HTTP

Firmware Giai đoạn 7 đã được triển khai và kiểm tra bằng ESP32 thật:

- `camera_handler.py` khởi tạo đúng OV5640, JPEG VGA và GPIO từ
  `hardware_config.py`; `uasyncio.Lock` bảo đảm chỉ có một frame tại một thời
  điểm.
- `wifi_manager.py` kết nối/reconnect với timeout hữu hạn và không in mật khẩu.
- `main.py` tạo UUID v4 cho `event_id` và `correlation_id`, gửi multipart trực
  tiếp đến `/api/v1/faces/recognize`, retry lỗi transport hữu hạn với cùng
  `event_id`, đọc JSON FastAPI và luôn giải phóng frame trong `finally`.
- Firmware không chạy AI, không lưu JPEG vào microSD và không gọi Apps Script
  trực tiếp.

`firmware/secrets.py` cần dùng URL của máy tính trong cùng mạng LAN:

```python
SERVER_URL = "http://YOUR_PC_IP:8000/api/v1/faces/recognize"
```

Giữ backend chính chạy:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

Để nhìn hướng camera trước khi chấm công, mở trang cục bộ sau (thay IP nếu bo
nhận địa chỉ mới):

```text
http://127.0.0.1:8000/camera-preview?device=xxx.xxx
```

Trang này lấy từng JPEG rời qua FastAPI proxy, không dùng video stream. Bấm
`Xem một ảnh` để kiểm tra ngay hoặc `Căn chỉnh trong 30 giây` để cập nhật gần
một ảnh mỗi giây. Xem trước và nhận diện đều dùng JPEG VGA `640×480`.
Nút `Chụp và chấm công` dùng một ảnh mới và giữ nguyên độ phân giải cảm biến.
FastAPI chỉ nhận frame trong RAM và không ghi ảnh preview
ra ổ đĩa, Google Drive hay Google Sheets. ESP32 phải đang chạy device server ở
cổng `8080`; trình duyệt không gọi chéo trực tiếp sang IP của bo.

Device server giới hạn `writer.drain()` bằng `DEVICE_WRITE_TIMEOUT_MS=5000` để
client ngắt kết nối không giữ khóa camera vô hạn. Proxy dùng timeout ngắn cho
snapshot và timeout riêng 45 giây cho nhận diện vì YuNet/ArcFace và Apps Script
có thể cần lâu hơn một lần chụp preview.

Snapshot proxy tái sử dụng một HTTP/1.1 keep-alive connection tối đa 64 request
và đóng khi idle 10 giây. Đây vẫn là các JPEG request/response độc lập, không
phải MJPEG/video stream, nên giữ đúng ràng buộc trong `PROJECT_CONTEXT.md`.

Để giảm nhiệt, trạng thái chờ dùng Wi-Fi `PM_PERFORMANCE`; camera native được
deinit và firmware giành lại GPIO15, ép XCLK xuống LOW. Việc kéo GPIO15 rõ ràng
là cần thiết vì chỉ kiểm tra `camera_active=false` không chứng minh xung XCLK của
ESP32-S3 đã dừng. Health trả thêm `camera_clock_stopped=true` khi GPIO15 đã được
đặt và đọc lại ở mức LOW. Chỉ phiên căn chỉnh/nhận diện ngắn mới dùng `PM_NONE`;
kết thúc phiên sẽ tự trở về trạng thái mát hơn. Watchdog 35 giây cũng thực hiện
cleanup nếu trình duyệt đóng mà không gửi lệnh dừng.

Bo hiện khai báo `PWDN=-1`, nên RESET phần mềm không cắt nguồn 3,3 V cấp cho
OV5640. Cảm biến có thể vẫn hơi ấm dù XCLK đã dừng; muốn tắt nguồn hoàn toàn cần
bo nối được chân PWDN thật hoặc thêm mạch công tắc nguồn phù hợp, không tự gán
một GPIO chưa được xác nhận vào `CAMERA_PWDN_PIN`.

Khi khởi động, FastAPI chạy thử YuNet và ArcFace rồi nạp các hồ sơ đang hoạt
động ở nền. Recognition không gọi riêng `attendance.find_by_event_id` và
`devices.get` nữa vì `attendance.process` đã kiểm tra replay + trạng thái thiết
bị dưới `ScriptLock`; replay gần nhất vẫn được cache bounded trong RAM. Nhờ đó
mỗi lần chấm công giảm hai round-trip tới Apps Script mà không bỏ kiểm tra tại
biên ghi dữ liệu.

Nạp firmware ứng dụng lên bo, thay `COM4` bằng cổng thật:

```powershell
.\.venv\Scripts\python.exe -m mpremote connect COM4 fs cp .\firmware\secrets.py :secrets.py
.\.venv\Scripts\python.exe -m mpremote connect COM4 fs cp .\firmware\hardware_config.py :hardware_config.py
.\.venv\Scripts\python.exe -m mpremote connect COM4 fs cp .\firmware\camera_handler.py :camera_handler.py
.\.venv\Scripts\python.exe -m mpremote connect COM4 fs cp .\firmware\wifi_manager.py :wifi_manager.py
.\.venv\Scripts\python.exe -m mpremote connect COM4 fs cp .\firmware\main.py :main.py
```

Đứng trước camera bằng khuôn mặt đã đăng ký, sau đó chạy đúng một lần và lưu
log:

```powershell
.\.venv\Scripts\python.exe -m mpremote connect COM4 exec "import main; main.run_once()" 2>&1 | Tee-Object -FilePath .\stage7_camera_http.log
```

`AUTO_RECOGNIZE_ON_BOOT` mặc định là `False`, vì reset bo không được tự tạo lượt
chấm công.

Kết quả phần cứng thật ngày 2026-11-14:

- `COM19` boot MicroPython v1.26.1, đúng variant Octal-SPIRAM; flash báo
  `16777216` byte và esptool nhận PSRAM 8 MB.
- Module gắn ngược trên bo nên `camera_handler.py` áp dụng đồng thời
  `vflip=True` và `hmirror=True`; frame kiểm tra sau đó đúng chiều và có khuôn
  mặt trọn vẹn.
- ESP32 kết nối Wi-Fi, OV5640 chụp JPEG VGA 14.533 byte hợp lệ và gửi multipart
  tới FastAPI thành công ngay lần đầu.
- FastAPI nhận diện đúng nhân viên thử nghiệm, tạo `CHECK_IN` với confidence
  `0.61294808` và trả `[RESULT] STAGE7_HTTP=PASS`.
- `event_id` `5a6bc65d-39ed-4a71-bed5-3d842c2ee163` được đọc lại trực tiếp từ
  Google Sheets qua Apps Script với đúng thiết bị `esp32-s3-cam-01`, nguồn
  `face`, thời gian `2026-11-14T09:06:09.318+07:00`.
- Frame được release trong `finally`, heap còn 8.302.512 byte, camera deinit;
  không có reset, treo hoặc retry.
- Device server và FastAPI proxy đã được kiểm tra thật với IP `xxx.xxx`:
  health nhận đúng `OV5640`; snapshot trả HTTP `200`, `image/jpeg`, 16.598 byte,
  header `FF D8` và footer `FF D9`.
- Preview tối ưu QVGA + `PM_NONE` đạt `15/15` JPEG, không timeout; request qua
  FastAPI trung bình 0,378 giây, chậm nhất 1,072 giây. Trang nghỉ 0,5 giây giữa
  hai request nên tốc độ thực tế gần một ảnh mỗi 0,9 giây.
- Cơ chế giảm nhiệt theo phiên đã được nạp/test trên `COM19`: preview start bật
  QVGA, preview stop và recognition đều trả `camera_active=false`; Wi-Fi sau
  recognition đo trực tiếp là `PM_PERFORMANCE` (`pm=1`), RSSI `-57 dBm`.
- Watchdog phần cứng PASS: bật preview nhưng không gửi snapshot/stop, sau 37
  giây health tự trở về `preview_active=false`, `camera_active=false`.
- Recognition sau prewarm trả đúng `ATTENDANCE_ALREADY_COMPLETED` trong 5,112
  giây và không tạo event mới. Replay Apps Script an toàn với event cũ mất
  2,506–3,004 giây/request, nên đây là phần lớn độ trễ còn lại của kiến trúc
  Google Sheets.
- Tối ưu HTTP/1.1 keep-alive đã được nạp và benchmark thật ngày 2026-11-15
  trên `COM19`, IP do router cấp lại là `xxx.xxx`: lượt xác nhận sạch đạt
  `20/20` JPEG, không timeout, trung bình 0,656 giây/ảnh, nhanh nhất 0,122 giây,
  P95 1,734 giây và chậm nhất 2,114 giây. Sau test, preview stop và health đều
  xác nhận `preview_active=false`, `camera_active=false`.
- Luồng nhận diện từ trạng thái camera nghỉ đã được sửa và kiểm tra thật ngày
  2026-11-15: firmware tự khởi tạo lại OV5640 ở VGA trước khi chụp; proxy dùng
  một socket mới cho lệnh nhận diện nhưng không retry lệnh này. `SERVER_URL`
  cũng phải trỏ tới IPv4 hiện tại của máy chạy FastAPI; IP cũ khiến ESP32 báo
  `ETIMEDOUT`. Lượt xác nhận sau sửa đi hết luồng trong 8,557 giây và trả
  `NO_FACE` hợp lệ thay vì `CAMERA_DEVICE_UNAVAILABLE`; frame được release và
  camera deinit sau phản hồi.

Giai đoạn 7 đã hoàn thành. Giai đoạn 8 (AS608) chưa được triển khai trong bước
này tại thời điểm log Stage 7 được ghi; trạng thái Stage 8 mới nằm ở phần kế
tiếp.

## Giai đoạn 8 đã hoàn thành — AS608 foundation (lịch sử)

Phần mềm, phần cứng, MQTT, FastAPI, Apps Script và Google Sheets đã PASS
end-to-end ngày 2026-11-19 theo thiết kế cũ. Các dòng dưới đây là bằng chứng lịch
sử; runtime hiện tại đã được Giai đoạn 9 đổi sang fingerprint access:

- `firmware/fingerprint.py` giao tiếp AS608 ở 57.600 baud bằng packet checksum,
  xác minh password, đọc system parameters/template count, tìm Finger ID 16-bit
  và hỗ trợ enrollment hai lần quét. Driver dùng search chuẩn `0x04` vì module
  thật trả `0x17` cho biến thể high-speed `0x1B`.
- `firmware/mqtt_client.py` publish QoS 1 tới
  `smart-attendance/{device_id}/events/attendance`, subscribe response và giữ
  cùng `event_id` khi chờ backend.
- FastAPI chỉ nhận Finger ID qua MQTT, resolve `(device_id, finger_id)` trong
  `FingerprintCredentials`, rồi gọi cùng `AttendanceService` với face.
- Apps Script có `fingerprints.bind` và `fingerprints.resolve`; slot đã thuộc
  nhân viên khác bị từ chối bằng `FINGERPRINT_SLOT_CONFLICT`.
- `POST /api/v1/fingerprints/credentials` dùng để bind một template đã enroll;
  endpoint không nhận hay lưu ảnh/template vân tay.
- Fingerprint chỉ chấm công và không tạo access event. Biến thể dự án hiện tại
  không có servo hoặc cơ cấu cửa.

Kết quả đóng Stage 8:

- Bind `(esp32-s3-cam-01, finger_id=1)` với nhân viên thử nghiệm.
- AS608 thật trả `finger_id=1`, confidence `196`.
- MQTT event `142b4ff5-7f49-4cd1-83ee-95bfb76804bc` nhận response `COMPLETED`.
- Google Sheets đọc lại đúng `source=fingerprint`, `CHECK_IN`, confidence rỗng,
  thời gian `2026-11-19T22:17:54.311+07:00`.
- Phát lại cùng `event_id` trả kết quả cũ và tổng attendance vẫn bằng `1`.
- Probe finger ID chưa đăng ký trả `FINGERPRINT_NOT_REGISTERED` và không tạo row.
- Tại thời điểm đóng Stage 8, full suite có 89 test PASS, 6 test opt-in skip;
  Apps Script mock Stage 4/5/6/8 PASS.
- Luồng fingerprint không có topic/access action hoặc door command.

Kết quả phần cứng thật ngày 2026-11-15:

- MicroPython 1.26.1 nhận AS608 trên COM19 ở 57.600 baud, capacity `300`, security
  level `3`; năm template test cũ đã được xóa theo yêu cầu người dùng.
- Slot `1` và `2` được enroll lại; luồng sản phẩm `scan_once()` nhận đúng
  `finger_id=1`, confidence `122`.
- Phép chẩn đoán search chuẩn nhận slot `1`, confidence `193`; so sánh 1:1 đạt
  `346`. Đây là bằng chứng thực tế dẫn đến việc thay high-speed search.
- ESP32 kết nối Wi-Fi với IP LAN hợp lệ và kết nối Mosquitto trên máy backend ở
  cổng `1883`; integration event-response Paho/Mosquitto cũng PASS.

### 1. Deploy Apps Script Stage 8

Cập nhật `google_apps_script/Code.gs` trong project Apps Script hiện tại, tạo
deployment version mới rồi giữ URL `/exec` trong `.env`. `Setup.gs` không đổi
header; worksheet `FingerprintCredentials` đã tồn tại từ schema version 1.

### 2. Bật MQTT backend

Mosquitto phải lắng nghe trên địa chỉ LAN và firewall chỉ cho phép mạng riêng.
Điền `.env` nhưng không commit credential:

```dotenv
MQTT_ENABLED=true
MQTT_HOST=127.0.0.1
MQTT_PORT=1883
MQTT_USERNAME=
MQTT_PASSWORD=
```

Khởi động lại FastAPI sau khi đổi `.env`:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

### 3. Nạp thư viện và firmware MicroPython

Thay `COM19` nếu cổng thay đổi. `umqtt.simple` là package MicroPython chính
thức cần được cài trên bo:

```powershell
.\.venv\Scripts\python.exe -m mpremote connect COM19 mip install umqtt.simple
.\.venv\Scripts\python.exe -m mpremote connect COM19 fs cp .\firmware\hardware_config.py :hardware_config.py
.\.venv\Scripts\python.exe -m mpremote connect COM19 fs cp .\firmware\fingerprint.py :fingerprint.py
.\.venv\Scripts\python.exe -m mpremote connect COM19 fs cp .\firmware\mqtt_client.py :mqtt_client.py
.\.venv\Scripts\python.exe -m mpremote connect COM19 fs cp .\firmware\door_lock.py :door_lock.py
.\.venv\Scripts\python.exe -m mpremote connect COM19 fs cp .\firmware\tft_display.py :tft_display.py
.\.venv\Scripts\python.exe -m mpremote connect COM19 fs cp .\firmware\main.py :main.py
```

Trong `firmware/secrets.py`, có thể thêm cấu hình MQTT cùng IP LAN của máy chạy
Mosquitto. Nếu `MQTT_HOST` chưa có, firmware hiện lấy host từ `SERVER_URL` Stage
7; không in nội dung file secret ra log. Giữ
Giữ `AUTO_START_FINGERPRINT_ACCESS=False` trong bản cấu hình mẫu cho tới khi
end-to-end test thành công. Trên bo COM19 đã kiểm chứng, cờ này hiện được bật để
AS608 tự quét khi người dùng đặt ngón tay.

### 4. Enroll và bind một template

Enroll trực tiếp trên AS608, ví dụ slot `7`:

```powershell
.\.venv\Scripts\python.exe -m mpremote connect COM19 exec "import main; main.enroll_fingerprint(7)"
```

Sau khi Apps Script Stage 8 đã deploy, bind slot đó với nhân viên hiện có:

```powershell
$body = @{ employee_id = 9; device_id = 'esp32-s3-cam-01'; finger_id = 7 } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/v1/fingerprints/credentials' -ContentType 'application/json' -Body $body
```

### 5. Chạy đúng một lượt kiểm tra phần cứng

```powershell
.\.venv\Scripts\python.exe -m mpremote connect COM19 exec "import main; main.run_fingerprint_once()" 2>&1 | Tee-Object -FilePath .\stage8_fingerprint_mqtt.log
```

Chỉ ghi Stage 8 PASS khi log thật có AS608 capacity/template count, đúng
`finger_id`, MQTT response `COMPLETED`, row `source=fingerprint` xuất hiện trong
Google Sheets và không có door/access event.

## Giai đoạn 9 — AS608 kiểm soát mở cửa, RFID tạm hoãn

Theo yêu cầu ngày 2026-11-21, camera chỉ tạo attendance còn AS608 gửi
`ACCESS_REQUEST` để backend quyết định `GRANTED`/`DENIED`. Apps Script ghi mọi
quyết định vào `AccessEvents`; quét vân tay không tạo thêm `AttendanceEvents`.
RC522 không nằm trong runtime và chỉ được xem xét lại sau khi hệ thống lõi ổn định.

Relay được thiết kế fail-secure: `DOOR_RELAY_ENABLED=False` và
`DOOR_RELAY_PIN=None` theo mặc định. Vì chưa xác nhận module relay, nguồn khóa và
chân GPIO nên chưa dùng khóa thật. Khi AS608 được cấp quyền, SG90 ở CH0
mở về 0° trong 3 giây rồi đóng về 90°. Quét mặt chỉ ghi điểm danh.

Nút quét mặt nối giữa GPIO39 và GND, dùng điện trở kéo lên nội bộ. Không nối nút
trực tiếp với 3.3V và không cần điện trở kéo ngoài. Khi bấm nút, TFT hiển thị
hình live trong vùng 224×168 và giữ phần chữ cố định. JPEG VGA đầu tiên sau
khi camera ổn định được dùng ngay cho lượt nhận diện đầu.
Test cục bộ không tạo attendance trên COM19 đã trả `TFT_LIVE_PREVIEW=PASS` ngày
2026-11-21; driver tương thích cả decoder `decode()` v0.5.0 trên bo và
`decode_into()` của phiên bản mới.

Nút CANCEL/RESET nối giữa GPIO2 và GND, cũng dùng pull-up nội bộ. Nút này buộc
camera/preview về nghỉ, tắt LED, xóa ảnh cuối và đưa TFT về `CAMERA READY`; nó
không xóa attendance mà backend đã ghi. Sau khi camera native deinit, firmware
ép XCLK GPIO15 xuống LOW; có thể xác nhận qua `camera_clock_stopped=true` ở
device health.

## Firmware được chọn

Không dùng firmware `ESP32_GENERIC_S3` chính thức như một giải pháp hoàn chỉnh:
biến thể đó hỗ trợ ESP32-S3 và PSRAM nhưng không mặc định chứa native camera
module.

Firmware thực sự vượt qua bài test phần cứng là bản phát hành `v0.5.0` của
`micropython-camera-API`:

```text
mpy_cam-v1.26.1-ESP32_GENERIC_S3-SPIRAM_OCT.zip
ZIP SHA-256: eadfcd514722bb7a6aeb2878b93ed4875c32f9d02e48d5069ba2dabcfc1ce9bf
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

Mở PowerShell tại thư mục `smart-attendance2.0`:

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

Firmware tiếp tục dùng binary camera đã được kiểm chứng, không yêu cầu Docker,
WSL hoặc custom build. Giai đoạn 7 đã thêm luồng camera → HTTP → FastAPI; Stage
8 đã thêm AS608/MQTT và Apps Script fingerprint. TFT ILI9341 đã được bật trên bo
thật và vượt cổng ổn định 10 phút. Stage 9 đổi AS608 sang access và tiếp tục hoãn
RC522. GPIO47/48 là bus I2C cho PCA9685, dùng CH0/1/2 cho servo và hai LED.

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

Log bo thật đã xác nhận toàn bộ chuỗi chính. Lần soak ban đầu được dừng thủ công
ở 6 phút 13 giây; lần xác nhận lại ngày 2026-11-19 đã chạy camera + Wi-Fi + TFT
đủ 602,4 giây với 112/112 JPEG hợp lệ. Không có reset, JPEG hỏng hoặc preview tự
tắt; lệnh dừng trả camera và preview về `false`.
