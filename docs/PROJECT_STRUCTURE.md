# Project structure

Chạy `.\run-smart-attendance.cmd` từ thư mục `smart-attendance2.0`. FastAPI
phục vụ cả giao diện và REST trên cổng 8000. ESP32 và FastAPI trao đổi MQTT
qua Mosquitto trên cổng 1883. Xem [hướng dẫn vận hành](SQLITE.md).

## Cấu trúc thực tế hiện tại

| Path | Vai trò | Trạng thái |
| --- | --- | --- |
| `firmware/` | MicroPython và các ngoại vi ESP32. | PCA9685 điều khiển SG90 ở CH0 và hai LED ở CH1, CH2. Xem `hardware_config.py`. |
| `backend/` | FastAPI, MQTT, AI và SQLite. | `main.py` phục vụ `/attendance-report`, `/face-enrollment`, `/camera-preview` và `/face-test`. |
| `backend/models/` | Model YuNet và ArcFace. | Tệp ONNX cần chép riêng khi chuyển máy. |
| `data/` | SQLite, tệp xác thực quản trị và bản sao lưu. | Dữ liệu riêng trên máy chủ. |
| `Backup/node-red-legacy/` | Bản lưu giao diện Node-RED trước đây. | Không cần khởi chạy. |
| `google_apps_script/` | Source Apps Script. | Version 5 đã deploy ngày 2026-11-19; health/setup và fingerprint resolve read-only đã PASS trên deployment thật. |
| `tests/` | Kiểm thử đơn vị và tích hợp. | Kiểm thử SQLite dùng dữ liệu tạm. |
| `docs/` | Tài liệu kiến trúc, REST, MQTT, SQLite và phần cứng. | Tài liệu Google Sheets dùng để đối chiếu bản cũ. |
| `.venv/` | Python environment cục bộ. | Bị Git bỏ qua. |

## Lịch sử cấu trúc bản dùng Google Sheets tháng 11/2026

Sơ đồ và ghi chú phần cứng bên dưới thuộc các giai đoạn trước khi chuyển
sang SQLite và PCA9685. Dùng bảng ở đầu trang để xác định các tệp hiện hành.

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

- `SYSTEM_ARCHITECTURE.md` mô tả FastAPI, SQLite, Mosquitto và ESP32.
- `SQLITE.md` hướng dẫn vận hành, sao lưu và đặt lại chấm công hôm nay.
- `GOOGLE_APPS_SCRIPT_CONTRACT.md`: transport, action, auth, lock và đánh giá
  script nhóm cung cấp.
- `DATA_MODEL.md`: worksheet/header và bất biến dữ liệu.
- `REST_API_CONTRACT.md`: REST API ổn định mà UI/firmware gọi.
- `MQTT_CONTRACT.md`: topic và message contract.
- `DEFERRED_HARDWARE_TESTS.md`: log/kết quả phần cứng thật, gồm soak chưa đủ 10
  phút; không bị thay đổi bởi migration persistence.
