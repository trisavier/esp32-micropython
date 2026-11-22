# TFT ILI9341 thay LCD1602

## 1. Phạm vi và trạng thái

Target mới là TFT SPI 2.8 inch 240x320 chạy landscape 320x240. Controller đang
được người dùng xác nhận là `ILI9341` ngày 2026-11-19. Controller touch chưa cần
xác định vì touch không dùng trong giai đoạn này. Khe microSD cũng không dùng.

Source đã hoàn thành:

- `firmware/tft_display.py`: khởi tạo ILI9341, màu/chữ, JPEG preview và overlay.
- `firmware/main.py`: đồng bộ face attendance/fingerprint access với UI TFT.
- `firmware/hardware_config.py`: pin SPI riêng cho TFT trong phạm vi hiện tại.
- `tests/test_tft_display.py`: contract test trên host.

Trạng thái phần cứng vẫn là `NOT_VALIDATED`. Controller đã được xác nhận, nhưng
không ghi PASS cho đến khi xác nhận điện áp và chạy đủ smoke/soak trên module
thật.

## 2. GPIO

| TFT | ESP32-S3-CAM | Ghi chú |
| --- | ---: | --- |
| `SCK` | GPIO42 | SPI1 ở 1 MHz theo test thật. |
| `MOSI/SDI` | GPIO41 | Dữ liệu TFT. |
| `MISO/SDO` | Không nối | Driver chỉ ghi; module không cần đường đọc. |
| `CS` | GPIO21 | CS riêng của TFT, thay chân SCL LCD cũ. |
| `DC` | GPIO1 | Thay chân SDA LCD cũ. |
| `RESET` | GPIO40 | Reset cứng trước init để khóa đúng landscape. |
| `LED` | Không cấp GPIO | Cấp theo đúng thông số module thật. |
| `T_CLK/T_CS/T_DIN/T_DO/T_IRQ` | Không nối | Touch chưa dùng. |
| Chân `SD_*` | Không nối | microSD bị loại khỏi dự án. |

Không được giả định VCC là 5V chỉ từ hình sản phẩm. Trước khi cắm nguồn phải xác
nhận datasheet/link bán hàng hoặc mã IC thật. Tín hiệu GPIO ESP32 luôn là logic
3.3V; không đưa mức 5V từ TFT vào GPIO.

## 3. Luồng hiển thị

1. Màn hình chờ yêu cầu nhìn camera hoặc dùng vân tay.
2. Khi bấm nút quét mặt GPIO39, camera hiển thị liên tiếp ba frame QVGA trên
   TFT với hướng dẫn `LOOK AT CAMERA`, sau đó chụp một frame VGA để nhận diện.
3. Native module `jpeg` giải mã VGA/QVGA thành RGB565 big-endian 320x240, đúng
   tỉ lệ 4:3 và phủ toàn màn landscape.
4. Với `mp_jpeg` mới, một framebuffer 153.600 byte được tái sử dụng. Firmware
   camera v0.5.0 trên bo dùng API cũ `decode()` và trả memoryview nội bộ của
   decoder; cả hai nhánh đều không lưu JPEG vào flash/SD.
5. JPEG gốc vẫn được gửi FastAPI để nhận diện.
6. TFT giữ ảnh vừa chụp và phủ tên cùng CHECK_IN/CHECK_OUT hoặc lỗi an toàn.

Nếu decoder/TFT lỗi, firmware ghi log rồi tắt riêng phần hiển thị; attendance vẫn
tiếp tục. Tên tiếng Việt được chuyển dấu về ASCII vì font nhúng là 5x7.

## 4. Cấu hình

Chỉ sau khi phần cứng đã được xác nhận, thêm vào `firmware/secrets.py`:

```python
TFT_ENABLED = True
TFT_SHOW_CAMERA_FRAME = True
TFT_ROTATION = 1
FACE_TFT_PREVIEW_FRAMES = 10
FACE_TFT_PREVIEW_INTERVAL_MS = 0
```

`TFT_ENABLED` mặc định là `False`. Rotation `1` là landscape 320x240 khi xoay
module ngược chiều kim đồng hồ để hàng chân header nằm bên phải như ảnh mẫu.

Nạp các file liên quan:

```powershell
.\.venv\Scripts\python.exe -m mpremote connect COM19 fs cp .\firmware\hardware_config.py :hardware_config.py
.\.venv\Scripts\python.exe -m mpremote connect COM19 fs cp .\firmware\tft_display.py :tft_display.py
.\.venv\Scripts\python.exe -m mpremote connect COM19 fs cp .\firmware\main.py :main.py
```

## 5. Cổng kiểm thử bắt buộc

Thực hiện lần lượt và dừng ngay khi một bước lỗi:

1. Không cấp nguồn: xác nhận VCC, logic và cách cấp backlight của module.
2. Chỉ TFT: chạy `import main; main.run_tft_smoke_test()`; đủ đỏ/lục/lam/trắng/
   đen và màn hình chờ, không reset hoặc nóng bất thường.
3. Camera + TFT: QVGA preview đúng chiều/màu, VGA recognition vẫn upload được.
   Có thể kiểm tra riêng, không tạo attendance, bằng
   `import main; main.run_tft_camera_preview_test()`.
4. Face end-to-end: ảnh, tên và action khớp response/Google Sheets.
5. Fingerprint end-to-end: tên/action khớp MQTT response, không mở cửa.
6. Regression toàn bộ test host.
7. Soak camera + Wi-Fi + TFT tối thiểu 10 phút; không watchdog, brownout,
   `MemoryError`, giảm heap liên tục hoặc lỗi JPEG/SPI.

TFT không làm thay đổi điều kiện đóng Stage 8. Stage 9/RC522 được tạm hoãn ngày
2026-11-21; GPIO47/48 dùng cho hai LED thường xanh/đỏ và servo không nằm trong
phạm vi.

## 6. Kết quả phần cứng ngày 2026-11-19

- Module ILI9341 thật đã nhận SPI và hiện màu đỏ ở landscape 320x240.
- Lệnh vẽ attendance tổng hợp hoàn tất không exception sau khi sửa footer.
- Stability soak camera + Wi-Fi + TFT đạt 602,4 giây, 112/112 snapshot JPEG hợp
  lệ; không reset, mất preview hoặc lỗi JPEG. Lệnh stop đưa camera và preview về
  trạng thái không hoạt động.
- Cổng ổn định trước Stage 9 đã PASS. Việc nhìn trực tiếp đủ chuỗi màu, JPEG và
  overlay face/fingerprint vẫn là phần xác nhận còn lại của HW-13.

## 7. Live preview ngày 2026-11-21

- API decoder thật của firmware camera v0.5.0 là `decode()`, không có
  `decode_into()`; driver đã có nhánh tương thích cho cả hai phiên bản.
- `run_tft_camera_preview_test()` trên COM19 hiển thị đủ ba frame QVGA thật với
  kích thước 9.744, 11.037 và 7.103 byte, trả `TFT_LIVE_PREVIEW=PASS`.
- Heap sau frame cuối là 8.047.424 byte; kết thúc test camera deinit và XCLK
  GPIO15 về LOW. Test này không gọi FastAPI và không tạo attendance.
