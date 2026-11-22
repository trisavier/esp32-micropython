# Deferred Hardware Tests

```text
STAGE_0_STATUS = HARDWARE_VALIDATED
```

Tài liệu ban đầu được lập khi chưa có bo. Các trạng thái dưới đây đã được cập
nhật từ log ESP32-S3-CAM thật chạy firmware camera v0.5.0. Lần soak đầu dừng ở
6 phút 13 giây; lần xác nhận lại ngày 2026-11-19 đã chạy đủ hơn 10 phút.

## HW-01 — Flash camera firmware

- **Mục tiêu:** xác nhận binary camera có thể flash vào ESP32-S3 N16R8.
- **Cách thực hiện:** kết nối cáp USB data, xác định đúng COM, vào download mode,
  chạy lệnh `esptool` trong README với `firmware/firmware.bin`.
- **PASS:** erase/write/verify hoàn tất không lỗi và bo boot được sau reset.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** erase/write/verify thành công trong
  `docs/hardware_logs/stage3_flash_v050.log`.

## HW-02 — MicroPython REPL

- **Mục tiêu:** xác nhận firmware boot và cung cấp REPL ổn định.
- **Cách thực hiện:** reset bo, kết nối 115200 baud bằng Thonny hoặc `mpremote`,
  gửi biểu thức đơn giản và soft-reset một lần.
- **PASS:** xuất hiện prompt `>>>`, lệnh trả đúng và REPL hoạt động lại sau
  soft-reset.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** REPL MicroPython 1.26.1 hoạt động trong
  `docs/hardware_logs/stage3_repl_v050.log`.

## HW-03 — 16 MB Flash

- **Mục tiêu:** xác nhận phần cứng/firmware nhận đủ flash N16.
- **Cách thực hiện:** chạy `camera_smoke_test.py` và giữ dòng
  `flash_bytes` trong log.
- **PASS:** `flash_bytes=16777216`.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** `flash_bytes=16777216` trong
  `docs/hardware_logs/stage3_full_pass_v050.log`.

## HW-04 — 8 MB Octal PSRAM

- **Mục tiêu:** xác nhận variant Octal PSRAM được khởi tạo đúng.
- **Cách thực hiện:** thu boot log đầy đủ, kiểm tra dòng PSRAM và các số liệu
  Python/IDF heap do smoke test in.
- **PASS:** boot log xác nhận 8 MB Octal PSRAM và heap không rơi về mức RAM nội
  nhỏ; không có lỗi PSRAM init.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** Octal-SPIRAM boot và Python heap 8,321,536 byte.

## HW-05 — Native driver nhận OV5640

- **Mục tiêu:** xác nhận cảm biến thật là OV5640 và pinout hoạt động.
- **Cách thực hiện:** chạy smoke test từ lúc reset, giữ native camera driver log
  khi `Camera(...)` khởi tạo.
- **PASS:** native driver báo nhận OV5640 và camera init thành công; không chỉ dựa
  vào dòng mô tả do Python in.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** native API trả `camera_sensor=OV5640`, khởi tạo thành công.

## HW-06 — Chụp JPEG VGA 100/100

- **Mục tiêu:** chứng minh capture JPEG VGA ổn định.
- **Cách thực hiện:** chạy nguyên `camera_smoke_test.py`; không sửa GPIO, độ phân
  giải hoặc số lần chụp.
- **PASS:** đủ 100 frame không rỗng, mọi frame có `FF D8 ... FF D9`, log có
  `[RESULT] CAPTURE=100/100`, không traceback.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** `[RESULT] CAPTURE=100/100` trong
  `docs/hardware_logs/stage3_full_pass_v050.log`.

## HW-07 — Memory samples

- **Mục tiêu:** phát hiện leak/fragmentation rõ rệt khi capture liên tục.
- **Cách thực hiện:** giữ toàn bộ dòng `[MEM]` sau mỗi 10 ảnh và dòng cuối; không
  chạy tác vụ khác trên bo trong lúc đo.
- **PASS:** `gc.collect()` chạy được, các sample không giảm liên tục và không có
  `MemoryError`/reset.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** các mẫu giữ quanh 8.31 MB và final free 8,310,176 byte.

## HW-08 — Wi-Fi reconnect

- **Mục tiêu:** xác nhận device phục hồi kết nối ít nhất một lần.
- **Cách thực hiện:** cấu hình `firmware/secrets.py` cục bộ, chạy forced
  disconnect/reconnect có sẵn trong smoke test.
- **PASS:** log có `[RESULT] WIFI_RECONNECT=1/1` với IP hợp lệ, không treo.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** `[RESULT] WIFI_RECONNECT=1/1` với IP LAN hợp lệ.

## HW-09 — Upload JPEG 20/20

- **Mục tiêu:** xác nhận camera, Wi-Fi, socket multipart và mock FastAPI phối hợp
  được.
- **Cách thực hiện:** chạy mock receiver trên PC cùng LAN, đặt `SERVER_URL`, chạy
  phase upload của smoke test và giữ cả log ESP32/server.
- **PASS:** ESP32 có `[RESULT] UPLOAD=20/20`; server nhận đúng 20 request `200`,
  mỗi file không rỗng và hợp lệ JPEG.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** `[RESULT] UPLOAD=20/20`; FastAPI ghi nhận đủ 20 HTTP 200.

## HW-10 — Reset, treo và exception

- **Mục tiêu:** bảo đảm toàn sequence không reset hoặc deadlock.
- **Cách thực hiện:** quan sát boot counter/serial xuyên suốt 100 capture, Wi-Fi
  reconnect và 20 upload.
- **PASS:** chỉ có lần boot chủ động ban đầu; không watchdog reset, panic,
  traceback hoặc mất REPL ngoài dự kiến.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** chuỗi chính hoàn tất, camera deinit, không watchdog/panic/reset.

## HW-11 — Camera và Wi-Fi đồng thời

- **Mục tiêu:** chứng minh cấp nguồn, PSRAM và driver ổn định khi camera hoạt
  động cùng radio Wi-Fi.
- **Cách thực hiện:** hoàn tất toàn sequence rồi tiếp tục quan sát ít nhất 10
  phút với server hoạt động.
- **PASS:** capture/upload tiếp tục thành công, không reset, camera init lỗi hoặc
  suy giảm memory liên tục.
- **Trạng thái:** `PASS`.
- **Quan sát thật:** lần đầu ổn định 6 phút 13 giây rồi được dừng thủ công. Lần
  xác nhận lại ngày 2026-11-19 chạy camera + Wi-Fi + TFT đủ 602,4 giây; 112/112
  snapshot có HTTP 200, `image/jpeg`, marker SOI/EOI hợp lệ. Không reset, JPEG
  hỏng hoặc preview tự tắt. Sau lệnh stop, cả camera và preview đều về `false`.

## Điều kiện đóng Giai đoạn 0

Chuỗi camera feasibility bắt buộc đã có log thật và HW-11 đã vượt lần chạy xác
nhận đủ 10 phút. Cổng ổn định camera + Wi-Fi + TFT trước Giai đoạn 9 đã đóng.

## HW-12 — AS608 fingerprint và MQTT Stage 8

- **Mục tiêu:** xác nhận UART AS608, enrollment/search thật và kết nối MQTT LAN từ
  ESP32-S3-CAM.
- **Trạng thái:** `PASS` — phần cứng cục bộ, MQTT, FastAPI, Apps Script Version 5
  và Google Sheets đã PASS end-to-end ngày 2026-11-19.
- **Bằng chứng ngày 2026-11-15:** AS608 ở 57.600 baud báo capacity `300`, security
  level `3`; `scan_once()` trả `finger_id=1`, confidence `122`. Search chuẩn
  `0x04` trả slot `1`, confidence `193`; compare 1:1 đạt `346`. ESP32 kết nối
  Wi-Fi và Mosquitto LAN cổng `1883` thành công.
- **Lưu ý tương thích:** module thật trả status `0x17` cho high-speed search
  `0x1B`, nên production driver dùng search chuẩn `0x04`.
- **Bằng chứng đóng Stage 8:** slot 1 bind Employee 9; scan thật confidence `196`;
  MQTT event `142b4ff5-7f49-4cd1-83ee-95bfb76804bc` trả `COMPLETED`; Google
  Sheets chứa đúng một row `source=fingerprint`, action `CHECK_IN`, confidence
  rỗng. Replay cùng event ID vẫn giữ tổng row bằng một. Probe slot lạ bị từ chối.
  Firmware/backend fingerprint không publish door hoặc tạo access event.

## HW-13 — TFT ILI9341 thay LCD1602

- **Mục tiêu:** xác nhận TFT SPI hiển thị đúng màu/chữ, JPEG camera, tên và kết
  quả attendance mà không làm mất ổn định camera, Wi-Fi, MQTT hoặc AS608.
- **Trạng thái:** `PARTIALLY_VALIDATED` — module thật nhận SPI và hiện màu đỏ;
  layout attendance tổng hợp chạy không exception. Camera + Wi-Fi + TFT đã chạy
  ổn định 602,4 giây với 112/112 JPEG hợp lệ. Chưa xác nhận trực quan đủ chuỗi
  màu, ảnh JPEG và face/fingerprint overlay nên chưa ghi PASS toàn bộ HW-13.
- **GPIO target:** SCK42, MOSI41, MISO40, CS21, DC1; touch/microSD không dùng.
- **Điều kiện PASS:** color/text smoke test; QVGA/VGA đúng chiều và màu; face và
  fingerprint overlay khớp backend; không brownout/watchdog/`MemoryError`; soak
  camera + Wi-Fi + TFT đủ ít nhất 10 phút.
- **Fail-safe:** lỗi TFT không được ngăn attendance và không tạo access giả.
- **Bổ sung ngày 2026-11-21:** sửa tương thích decoder v0.5.0 từ
  `decode_into()` sang fallback `decode()`. Test riêng không gửi attendance đã
  hiển thị thành công ba frame QVGA thật 9.744/11.037/7.103 byte, trả
  `TFT_LIVE_PREVIEW=PASS`; heap cuối 8.047.424 byte và XCLK về LOW. Còn chờ người
  dùng xác nhận trực quan chiều/màu của khuôn mặt trong luồng bấm GPIO39.

## HW-14 — RC522/RFID Stage 9

- **Trạng thái:** `DEFERRED_BY_USER` từ ngày 2026-11-21.
- Driver, runtime, MQTT access flow và Apps Script action RFID đã được gỡ khỏi
  phạm vi hiện tại; không cần kiểm thử RC522 để đóng các bước lõi.
- Chỉ thiết kế và kiểm thử lại hạng mục này sau khi Face + AS608 + camera/TFT đã
  ổn định hoàn toàn. GPIO47/48 hiện dùng cho hai LED thường xanh/đỏ độc lập.

## HW-15 — RESET camera và XCLK khi nghỉ

- **Trạng thái:** `CLOCK_CONTROL_PASS`, còn chờ người dùng quan sát nhiệt độ thực
  tế sau vài phút nghỉ.
- **Bằng chứng ngày 2026-11-21 trên COM19:** preview start trả
  `camera_active=true`, `camera_clock_stopped=false`; preview stop và sau một
  snapshot đều trả `camera_active=false`, `camera_clock_stopped=true`. Snapshot
  có 8.226 byte, marker JPEG `FFD8...FFD9`; đọc trực tiếp GPIO15 khi nghỉ trả `0`.
- **Giới hạn phần cứng:** `CAMERA_PWDN_PIN=-1`, vì vậy RESET/deinit/ép XCLK LOW
  không cắt nguồn 3,3 V của OV5640. Nếu cần tắt nguồn hoàn toàn phải xác định chân
  PWDN thật của bo hoặc dùng mạch công tắc nguồn; không tự gán một GPIO bất kỳ.
