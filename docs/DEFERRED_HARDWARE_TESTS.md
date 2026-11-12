# Deferred Hardware Tests

```text
STAGE_0_STATUS = HARDWARE_VALIDATED
```

Tài liệu ban đầu được lập khi chưa có bo. Các trạng thái dưới đây đã được cập
nhật từ log ESP32-S3-CAM thật chạy firmware camera v0.5.0. HW-11 được người dùng
chấp nhận với thời gian soak ngắn hơn tiêu chí; không được ghi sai thành PASS.

## HW-01 — Flash camera firmware

- **Mục tiêu:** xác nhận binary camera có thể flash vào ESP32-S3 N16R8.
- **Cách thực hiện:** kết nối cáp USB data, xác định đúng COM, vào download mode,
  chạy lệnh `esptool` trong README với `firmware/firmware.bin`.
- **PASS:** erase/write/verify hoàn tất không lỗi và bo boot được sau reset.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** erase/write/verify thành công trong `stage3_flash_v050.log`.

## HW-02 — MicroPython REPL

- **Mục tiêu:** xác nhận firmware boot và cung cấp REPL ổn định.
- **Cách thực hiện:** reset bo, kết nối 115200 baud bằng Thonny hoặc `mpremote`,
  gửi biểu thức đơn giản và soft-reset một lần.
- **PASS:** xuất hiện prompt `>>>`, lệnh trả đúng và REPL hoạt động lại sau
  soft-reset.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** REPL MicroPython 1.26.1 hoạt động trong `stage3_repl_v050.log`.

## HW-03 — 16 MB Flash

- **Mục tiêu:** xác nhận phần cứng/firmware nhận đủ flash N16.
- **Cách thực hiện:** chạy `camera_smoke_test.py` và giữ dòng
  `flash_bytes` trong log.
- **PASS:** `flash_bytes=16777216`.
- **Trạng thái:** `PASS`.
- **Bằng chứng:** `flash_bytes=16777216` trong `stage3_full_pass_v050.log`.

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
- **Bằng chứng:** `[RESULT] CAPTURE=100/100` trong `stage3_full_pass_v050.log`.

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
- **Trạng thái:** `ACCEPTED_WITH_PARTIAL_SOAK`.
- **Quan sát thật:** ổn định 6 phút 13 giây; mọi chu kỳ quan sát được đều JPEG
  hợp lệ, HTTP 200, Wi-Fi connected và heap chỉ dao động rất nhỏ.
- **Lý do không PASS:** người dùng dừng thủ công trước mốc 10 phút và chấp nhận
  kết quả này để chuyển sang Giai đoạn 4.

## Điều kiện đóng Giai đoạn 0

Chuỗi camera feasibility bắt buộc đã có log thật. HW-11 vẫn giữ nhãn partial để
báo cáo trung thực; có thể chạy lại đủ 10 phút sau nếu cần nghiệm thu nghiêm ngặt.
