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

Ngày 24/12/2026 đã thử camera và TFT trên bo thật. Người vận hành xác nhận
TFT hiện đúng tên trong một lượt nhận diện. Bản này chưa chạy thử liên tục
trong một ca làm việc. Các kết quả theo giai đoạn ở cuối tài liệu là số liệu cũ.

## 2. GPIO

| TFT | ESP32-S3-CAM | Ghi chú |
| --- | ---: | --- |
| `SCK` | GPIO42 | SPI1 cấu hình 20 MHz. |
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

1. Nút GPIO39 mở màn hình `FACE IN BOX`. GPIO2 hủy phiên và đưa TFT về trạng thái chờ.
2. Cảm biến chụp JPEG 640 × 480. Mức chất lượng JPEG của chế độ live là 82,
   của chế độ chụp qua web là 92. Bo sao chép ảnh và trả bộ đệm cho camera để
   chụp khung tiếp theo trong khi TFT đang vẽ. Bộ giải mã thu nhỏ ảnh, xoay 90°
   theo cấu hình hiện tại rồi lấy phần giữa 224 × 168 để hiển thị.
3. Mỗi khung chỉ cập nhật vùng ảnh. Dòng hướng dẫn và kết nối được vẽ riêng.
4. Khi đã sẵn sàng gửi, firmware dùng cùng JPEG gốc cho FastAPI. Trong lúc chờ,
   TFT tiếp tục cập nhật ảnh. Không lưu video hay ghi JPEG lên thẻ.
5. Nếu chưa nhận được mặt, TFT hiện `NO FACE` hoặc `UNKNOWN FACE` và tiếp tục.
   Khi một ảnh chưa có kết quả sau 1,5 giây, TFT hiện `WAITING SERVER`. Mỗi
   lần gửi HTTP chờ tối đa 5 giây. Phiên live mặc định kéo dài tối đa 30 giây.
   `SCAN TIMEOUT` báo hết giờ tìm khuôn mặt. Khi thấy `SERVER TIMEOUT` và
   `CHECK WEB`, hãy kiểm tra lịch sử vì máy chủ có thể đã ghi nhận lượt quét.
6. Nhận diện thành công hiện tên và kết quả. Chấm công trùng hoặc đủ hai lượt
   trong ngày hiện `ALREADY SCANNED` hoặc `DONE TODAY` khi có thông tin nhân viên.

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

`FACE_TFT_PREVIEW_FRAMES` điều chỉnh bài thử xem trước riêng. Khi bấm GPIO39,
mỗi vòng lấy một khung và có thể gửi ngay khung đầu tiên.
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
3. Camera và TFT hiển thị đúng chiều, đúng màu và gửi được JPEG VGA.
   Có thể kiểm tra riêng, không tạo attendance, bằng
   `import main; main.run_tft_camera_preview_test()`.
4. Face end-to-end: ảnh, tên và action khớp response/Google Sheets.
5. Khi vân tay được cấp quyền, TFT hiện tên và SG90 mở ở 0° rồi đóng ở 90°
   sau 3 giây. Từ chối hoặc hết thời gian chờ thì giữ đóng.
6. Regression toàn bộ test host.
7. Soak camera + Wi-Fi + TFT tối thiểu 10 phút; không watchdog, brownout,
   `MemoryError`, giảm heap liên tục hoặc lỗi JPEG/SPI.

GPIO47 và GPIO48 là SDA và SCL của PCA9685. SG90 cắm thẳng vào CH0 của module,
LED xanh nối CH1, LED đỏ nối CH2. Chấm công khuôn mặt không kích hoạt SG90.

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
