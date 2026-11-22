# Tests

`test_stage2_storage_config.py` kiểm tra lựa chọn storage, URL/token Apps Script,
ẩn secret khỏi `repr`, manifest V8, header worksheet và chính sách không công
khai dữ liệu Drive. Test này không cần network hoặc tài khoản Google.

`test_stage4_sheets_foundation.py` kiểm tra Python JSON transport hoàn toàn bằng
mock. `test_stage4_apps_script.js` dùng mock Spreadsheet/Properties/Lock trong
Node để kiểm tra setup, Employee CRUD, idempotent replay và token sai.

Sau khi deploy Apps Script thật và cấu hình `.env`, chạy integration test:

```powershell
$env:RUN_APPS_SCRIPT_INTEGRATION_TESTS='1'
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_stage4_apps_script_integration.py" -v
Remove-Item Env:\RUN_APPS_SCRIPT_INTEGRATION_TESTS
```

Test thật tạo một employee mã `GASTEST...`, kiểm tra list/get/update rồi đặt
employee đó `active=false`; không xóa vật lý dữ liệu audit.

Lần chạy thật ngày 2026-11-13 đã PASS: 1 test, `OK`, health/setup và toàn bộ
Employee CRUD đều thành công với Apps Script Web App đã deploy.

`test_stage4_foundation.py` kiểm tra health contract, route nền tảng và validate
request nhân viên mà không cần dịch vụ bên ngoài.

Run from the project root on Windows:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_*.py" -v
```

`test_stage5_attendance_service.py` kiểm tra contract và service mapping bằng
mock repository. `test_stage5_apps_script.js` mô phỏng Google Sheets, bao gồm
trường hợp cột ngày được trả về dưới dạng `Date`.

`test_stage5_apps_script_integration.py` gọi deployment thật để kiểm tra replay,
duplicate xuyên nguồn, CHECK_IN/CHECK_OUT, history và hai request cạnh tranh
dưới `ScriptLock`. Chạy riêng integration thật bằng:

```powershell
$env:RUN_STAGE5_APPS_SCRIPT_INTEGRATION_TESTS='1'
try {
    .\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_stage5_apps_script_integration.py" -v
} finally {
    Remove-Item Env:\RUN_STAGE5_APPS_SCRIPT_INTEGRATION_TESTS -ErrorAction SilentlyContinue
}
```

Lần chạy thật ngày 2026-11-13 trên Apps Script Version 3 đã PASS: 2 test trong
83.717 giây, kết quả `OK`.

`test_stage6_face_service.py` kiểm tra route, UUID, Base64 128 float32,
enrollment, cache active profile, recognition → AttendanceService, replay và
stranger rejection bằng mock Apps Script. Model thật là nhóm opt-in:

```powershell
$env:RUN_FACE_MODEL_TESTS='1'
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_*.py" -v
Remove-Item Env:\RUN_FACE_MODEL_TESTS
```

`test_stage6_apps_script_integration.py` kiểm tra deployment thật bằng 3
embedding 512 byte, list active và delete pointer:

```powershell
$env:RUN_STAGE6_APPS_SCRIPT_INTEGRATION_TESTS='1'
try {
    .\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_stage6_apps_script_integration.py" -v
} finally {
    Remove-Item Env:\RUN_STAGE6_APPS_SCRIPT_INTEGRATION_TESTS -ErrorAction SilentlyContinue
}
```

Ngày 2026-11-13, test thật trên Apps Script Version 4 PASS: 1 test trong
33.849 giây. Sau khi sửa search tương thích module AS608 thật và dọn test MySQL
legacy, full suite ngày 2026-11-15 có 82 test, `OK`; 6 test integration/model
opt-in được skip đúng thiết kế.

Automated tests alone do not claim recognition accuracy. Stage 6 was closed on
2026-11-14 only after real enrollment/recognition logs for three demo people and
real `NO_FACE`, `MULTIPLE_FACES`, and `NOT_RECOGNIZED` outcomes were observed.

Hardware results must continue to come from real ESP32 logs; automated tests do
not replace those results.

Stage 8 có `test_stage8_fingerprint.py` cho packet/checksum AS608, Finger ID
16-bit, credential mapping, MQTT schema/response và route bind; file
`test_stage8_apps_script.js` chạy bằng Node để kiểm tra bind/resolve/slot
conflict trên mock Sheets. Transport Mosquitto thật là opt-in:

```powershell
$env:RUN_STAGE8_MQTT_INTEGRATION_TESTS='1'
try {
    .\.venv\Scripts\python.exe -m unittest .\tests\test_stage8_mqtt_integration.py -v
} finally {
    Remove-Item Env:\RUN_STAGE8_MQTT_INTEGRATION_TESTS -ErrorAction SilentlyContinue
}
```

Test broker xác nhận Paho/Mosquitto event-response. AS608 thật đã PASS enrollment
và `scan_once()` với `finger_id=1`. Apps Script Stage 8 đã deploy Version 5 và
resolve read-only PASS. Ngày 2026-11-19, slot 1 đã bind Employee 9; scan thật
confidence `196` nhận MQTT `COMPLETED`, row Google Sheets `source=fingerprint`
được đọc lại và replay không tạo row thứ hai. Stage 8 đã đóng.

Stage 9/RC522 được tạm hoãn ngày 2026-11-21 và các test RFID đã được rút khỏi bộ
test đang chạy. Sau khi thêm test cho hai LED thường, nút quét mặt GPIO39 và nút
RESET GPIO2, full suite có 99 test PASS và 6 opt-in skip. Test camera mới xác
nhận shutdown giành lại XCLK GPIO15, kéo LOW và báo clock đã dừng.

`test_stage7_firmware_http.py` có 19 test kiểm tra UUID v4, URL recognition,
multipart đủ bốn trường, JSON HTTP phân mảnh, giải phóng frame, route trang căn
chỉnh và proxy snapshot. Proxy test xác nhận chỉ nhận IPv4 private và từ chối
JPEG thiếu footer; đồng thời kiểm tra timeout đọc response, timeout recognition
riêng, giới hạn `writer.drain()`, QVGA→VGA và Wi-Fi `PM_NONE` trên firmware. Test
host cũng xác nhận hai route điều khiển phiên và chuyển Wi-Fi balanced → nhanh →
balanced. Log bo thật sau đó xác nhận idle/stop có `camera_active=false` và Wi-Fi
trở về `PM_PERFORMANCE` (`pm=1`).
Test keep-alive xác nhận proxy tái sử dụng connection cho snapshot và tuyệt đối
không tự retry lệnh recognition ở tầng device.

`test_tft_display.py` kiểm tra pin TFT thay LCD1602, chuỗi khởi tạo ILI9341
RGB565 landscape không đảo đỏ/xanh, buffer JPEG
320x240 được tái sử dụng, transliteration tên tiếng Việt và cờ cấu hình mặc định
an toàn. Đây là test
host. Ngày 2026-11-19, module thật đã hiện màu đỏ, layout attendance tổng hợp
không exception và camera + Wi-Fi + TFT soak 602,4 giây với 112/112 JPEG hợp lệ.
Cổng ổn định đã PASS; xác nhận trực quan đủ màu/JPEG/overlay vẫn còn mở trong
HW-13.
