# Project structure

Repository được chia theo runtime. Quyết định chuyển persistence từ MySQL sang
Google Sheets + Apps Script đã được chốt ở Giai đoạn 1. Giai đoạn 2 đã tạo ranh
giới cấu hình; Giai đoạn 4–6 đã deploy và vượt integration test lưu trữ thật.
EmployeeService, AttendanceService và FaceService đều dùng Apps Script.

## Cấu trúc thực tế hiện tại

| Path | Vai trò | Trạng thái |
| --- | --- | --- |
| `firmware/` | MicroPython và tích hợp ngoại vi ESP32. | Camera, AS608 và TFT đã có log thật. RC522 đang tạm hoãn; không dùng servo. `hardware_config.py` là nguồn GPIO duy nhất. |
| `backend/` | FastAPI, YuNet/SFace, MQTT adapter, business service, camera preview và persistence hiện hành. | Employee/Attendance/Face/Fingerprint dùng `sheets_repository.py`; không có runtime RFID/access. |
| `backend/models/` | Model YuNet/SFace tải cục bộ. | ONNX bị Git bỏ qua; không chứa ảnh khuôn mặt. |
| `google_apps_script/` | Source Apps Script. | Version 5 đã deploy ngày 2026-11-19; health/setup và fingerprint resolve read-only đã PASS trên deployment thật. |
| `tests/` | Unit/integration tests. | 96 test PASS, 6 opt-in skip cho phạm vi lõi, hai LED và hai nút vật lý. |
| `docs/` | Contract kiến trúc, REST, MQTT, Sheets và phần cứng. | Giai đoạn 1 đã đổi target sang Apps Script. |
| `.venv/` | Python environment cục bộ. | Bị Git bỏ qua. |

## Cấu trúc target sau migration

```text
smart-attendance/
├── backend/
│   ├── main.py
│   ├── sheets_repository.py
│   ├── employee_service.py
│   ├── attendance_service.py
│   ├── fingerprint_service.py
│   ├── mqtt_service.py
│   └── face_service.py
├── google_apps_script/
│   ├── Code.gs
│   ├── Setup.gs
│   └── appsscript.json
├── firmware/
│   ├── main.py
│   ├── camera_handler.py
│   ├── tft_display.py
│   ├── status_led.py
│   ├── face_button.py
│   └── hardware_config.py
├── tests/
└── docs/
```

`google_apps_script/` và `sheets_repository.py` đã hoàn tất phần persistence
Giai đoạn 4–6 và vượt deployment/integration test thật. Giai đoạn 6 đã đóng;
Giai đoạn 7 cũng đã PASS với ảnh OV5640 thật gửi từ ESP32 tới FastAPI và event
được xác nhận lại từ Google Sheets. Giai đoạn 8 đã hoàn tất code/test host,
AS608 thật đã nhận đúng `finger_id=1` và Apps Script Version 5 đã deploy;
credential đã bind với Employee 9 và event MQTT thật đã tạo/đọc lại row
`source=fingerprint` trong Google Sheets ngày 2026-11-19. Replay không tạo row
thứ hai; Stage 8 đã đóng.

Stage 9/RC522 được người dùng tạm hoãn ngày 2026-11-21. Driver, runtime, MQTT
access flow và Apps Script action RFID không nằm trong source đang chạy. Chỉ xem
xét lại sau khi hệ thống lõi ổn định; GPIO47/48 dùng cho hai LED thường xanh/đỏ.

TFT code dùng `jpeg.Decoder` của camera firmware, framebuffer RGB565 big-endian
320x240 tái sử dụng trên giao diện landscape 320x240 và ILI9341 SPI. Cờ
`TFT_ENABLED` mặc định `False`; chỉ bật
sau khi xác nhận module thật. Driver fail-open để lỗi/thiếu TFT không chặn face
hoặc fingerprint access. Chi tiết tại `docs/TFT_DISPLAY.md`.

`backend/static/camera_preview.html` là trang căn chỉnh camera cục bộ. Trang gọi
ba endpoint proxy cố định trong FastAPI; proxy chỉ cho phép IPv4 private, giới
hạn kích thước response và không lưu JPEG.

## Secrets và artifact

- `.env` và `firmware/secrets.py` chứa secret thật, bị Git bỏ qua.
- `.env.example` và `firmware/config.example.py` chỉ chứa placeholder.
- `APPS_SCRIPT_URL` và `APPS_SCRIPT_TOKEN` sẽ nằm trong `.env`; token phía
  Google nằm trong Script Properties, không nằm trong `.gs`.
- Spreadsheet ID, Drive folder ID, deployment ID và token thật không commit.
- Firmware `.bin`/`.zip`, log, cache Python và ONNX model tải về bị Git bỏ qua.
- Ảnh enrollment mặc định không lưu; nếu bật Drive thì file phải private.

## Tài liệu thiết kế

- `SYSTEM_ARCHITECTURE.md`: ranh giới FastAPI/Apps Script/Sheets/ESP32.
- `GOOGLE_APPS_SCRIPT_CONTRACT.md`: transport, action, auth, lock và đánh giá
  script nhóm cung cấp.
- `DATA_MODEL.md`: worksheet/header và bất biến dữ liệu.
- `REST_API_CONTRACT.md`: REST API ổn định mà UI/firmware gọi.
- `MQTT_CONTRACT.md`: topic và message contract.
- `DEFERRED_HARDWARE_TESTS.md`: log/kết quả phần cứng thật, gồm soak chưa đủ 10
  phút; không bị thay đổi bởi migration persistence.
