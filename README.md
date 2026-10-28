# ESP32 + AS608 + RC522 + LCD 1602 + MQTT (MicroPython)

Phiên bản đơn giản của hệ thống kiểm soát truy cập:

- người dùng có thể đăng ký vân tay từ web hoặc đăng ký cả thẻ RFID + vân tay;
- đăng ký theo thứ tự quét thẻ trước, quét vân tay sau;
- thông tin người dùng được lưu trong `/users.json` trên ESP32;
- LCD 1602 hiển thị trạng thái kết nối và kết quả kiểm tra truy cập;
- LED xanh báo điểm danh thành công, LED đỏ báo bị từ chối;
- `main.py` trả về `granted` hoặc `denied` và gửi sự kiện qua MQTT.

## Đấu dây

### RC522

| RC522 | ESP32 |
|---|---:|
| 3.3V | 3V3 |
| GND | GND |
| SDA / SS | GPIO 5 |
| SCK | GPIO 18 |
| MOSI | GPIO 23 |
| MISO | GPIO 19 |
| RST | GPIO 4 |
| IRQ | Không nối |

RC522 chỉ dùng nguồn 3.3V.

### AS608

| AS608 | ESP32 |
|---|---:|
| GND | GND |
| TX | GPIO 16 (RX2) |
| RX | GPIO 17 (TX2) |
| VCC | Theo nhãn/datasheet của đúng module |

Tất cả thiết bị phải chung GND. Nếu TX của AS608 xuất mức 5V, cần chuyển mức/chia áp trước GPIO16.

### LCD 1602 I2C (PCF8574)

| LCD I2C | ESP32 |
|---|---:|
| GND | GND |
| SDA | GPIO 21 |
| SCL | GPIO 22 |
| VCC | Xem lưu ý bên dưới |

Địa chỉ mặc định trong dự án là `0x27`; một số backpack dùng `0x3F`.

LCD 1602 thường cần nguồn 5V, trong khi GPIO ESP32 chỉ chịu mức 3.3V. Cách
an toàn là dùng bộ chuyển mức I2C hai chiều giữa ESP32 và module LCD khi LCD
được cấp 5V. Không để điện trở kéo lên SDA/SCL kéo hai GPIO của ESP32 lên 5V.

### LED báo kết quả

| Thiết bị | ESP32 | Cách nối |
|---|---:|---|
| LED xanh | GPIO 25 | GPIO25 → điện trở 220–330Ω → chân dương LED |
| LED đỏ | GPIO 26 | GPIO26 → điện trở 220–330Ω → chân dương LED |
| Chân âm hai LED | GND | Nối chung GND |

Khi thẻ RC522 hoặc vân tay AS608 hợp lệ, LED xanh sáng 1,5 giây. Nếu thông
tin không tồn tại hoặc nhân viên bị khóa, LED đỏ sáng 1,5 giây.

## File cần nạp lên ESP32

```text
/
├── config.py
├── main.py
├── manage_users.py
├── users.json
└── lib/
    ├── as608.py
    ├── fingerprint_manager.py
    ├── lcd1602_i2c.py
    ├── mfrc522.py
    ├── mqtt_client.py
    └── user_store.py
```

Không cần nạp `README.md`, `.gitignore` hoặc `pyrefly.toml` lên ESP32.

`sync_users_pc.ps1` chỉ chạy trên máy tính Windows, không nạp lên ESP32.

Chỉ nạp `users.json` từ máy tính ở lần thiết lập đầu tiên. Sau đó dữ liệu thật nằm tại `/users.json` trên ESP32; không upload bản cũ từ máy tính để tránh ghi đè người dùng đã đăng ký.

## Cấu hình

GitHub chỉ lưu các file mẫu không chứa dữ liệu thật. Sau khi clone dự án, tạo file dùng riêng trên máy:

```powershell
Copy-Item config.example.py config.py
Copy-Item users.example.json users.json
```

Hai file `config.py` và `users.json` đã nằm trong `.gitignore`, vì vậy mật khẩu Wi-Fi và dữ liệu người dùng sẽ không được commit.

Sửa tối thiểu trong `config.py`:

```python
WIFI_SSID = "Ten_WiFi"
WIFI_PASSWORD = "Mat_khau_WiFi"

# IP máy tính/Raspberry Pi chạy Mosquitto, không dùng localhost.
MQTT_HOST = "192.x.x.x"  # Thay bang IP may chay Mosquitto
MQTT_PORT = 1883

# LCD 1602 I2C
ENABLE_LCD = True
LCD_SDA_PIN = 21
LCD_SCL_PIN = 22
LCD_I2C_ADDRESS = 0x27

# LED bao ket qua diem danh
GREEN_LED_PIN = 25
RED_LED_PIN = 26
LED_RESULT_DURATION_MS = 1500
```

## Hiển thị LCD

Khi thêm vân tay từ web, LCD lần lượt hiển thị:

```text
DAT NGON TAY
LAN 1/2

DAT LAI NGON TAY
LAN 2/2
```

Khi quét đúng thẻ RC522 hoặc vân tay AS608, LCD hiển thị `DIEM DANH OK`
ở dòng đầu và tên nhân viên ở dòng thứ hai trong 3 giây. Tên tiếng Việt có
dấu được chuyển sang ký tự Latin gần tương ứng để LCD HD44780 hiển thị được.

## Web điểm danh Node-RED

Web Node-RED có ba nhóm chức năng:

1. xem danh sách, khóa/mở khóa và xóa nhân viên;
2. nhập mã nhân viên + họ tên để bắt đầu lấy vân tay hai lần trên ESP32;
3. nhấn `Thêm thẻ`/`Đổi thẻ` trên từng nhân viên và đặt thẻ lên RC522;
4. hiển thị lịch sử điểm danh khi RC522 hoặc AS608 nhận đúng thẻ/vân tay đã đăng ký.

Node-RED đã được đóng gói riêng trong thư mục `node_red`, không ghi đè flow
cá nhân ở thư mục người dùng. Chạy trên Windows bằng:

```powershell
powershell -ExecutionPolicy Bypass -File .\start_node_red.ps1 `
  -BrokerHost 192.x.x.x
```

Mở các địa chỉ:

- trang điểm danh: `http://localhost:1880/ui`;
- trình chỉnh sửa flow: `http://localhost:1880/red`;
- API trạng thái: `http://localhost:1880/api/state`.

Node-RED tự phát hiện `device_id` từ topic retained của ESP32. Vì vậy cần chạy
`main.py` mới trên ESP32 ít nhất một lần trước khi nhấn đăng ký. Nếu IP máy
chạy Mosquitto thay đổi, truyền IP mới qua tham số `-BrokerHost`.

Sau khi cập nhật mã nguồn, hãy nạp lại tối thiểu các file sau lên đúng vị trí
trên ESP32 rồi reset board:

```text
/main.py
/config.py
/lib/as608.py
/lib/mqtt_client.py
/lib/user_store.py
/lib/fingerprint_manager.py
/lib/lcd1602_i2c.py
```

Không nạp thư mục `node_red` hoặc `start_node_red.ps1` lên ESP32; các file đó
chỉ chạy trên máy tính Windows.

Luồng MQTT dùng các topic:

```text
esp32/access/<device_id>/users
esp32/access/<device_id>/events
esp32/access/<device_id>/status
esp32/access/<device_id>/commands/enroll
esp32/access/<device_id>/commands/enroll_rfid
esp32/access/<device_id>/commands/delete
esp32/access/<device_id>/commands/set_enabled
esp32/access/<device_id>/enroll/status
```

`users` và `enroll/status` được publish retained. `users.json` cùng bộ nhớ
AS608 vẫn là nguồn dữ liệu chính; MQTT giữ snapshot để Node-RED phục hồi giao
diện sau khi khởi động lại.

Điểm danh được quản lý riêng theo ngày tại múi giờ Việt Nam. Lần quét hợp lệ
đầu tiên của một nhân viên trong ngày được ghi là `VÀO`, lần thứ hai là `RA`;
các lần tiếp theo không tạo thêm bản ghi. Hệ thống bỏ qua lượt quét lặp trong
30 giây để tránh giữ thẻ RC522 hoặc đặt lại tay bị tính nhầm thành lượt `RA`.
Sang ngày mới, lịch sử trên web tự chuyển sang dữ liệu của ngày mới.

Nút `Xóa lịch sử` ở góc phải bảng điểm danh xóa toàn bộ bản ghi trong ngày và
đặt lại trạng thái, vì vậy lượt quét tiếp theo của mọi nhân viên sẽ là `VÀO`.

### 2. Quản lý người dùng

Chạy `manage_users.py` và chọn:

```text
1. Dang ky mot nguoi (quet the -> quet van tay)
2. Xem danh sach
3. Xoa tat ca
4. Dong bo users.json ve may tinh qua MQTT
```

Khi chọn `1`, chương trình sẽ:

1. yêu cầu đặt thẻ lên RC522;
2. đọc UID và kiểm tra trùng;
3. yêu cầu nhập tên;
4. tự chọn fingerprint ID còn trống;
5. yêu cầu quét cùng một ngón tay hai lần;
6. lưu mẫu vào AS608 và lưu một bản ghi người dùng vào `/users.json`.

Ví dụ dữ liệu:

```json
{
  "schema_version": 2,
  "users": {
    "1": {
      "enabled": true,
      "finger_id": 1,
      "name": "phuong",
      "rfid_uid": "89:CD:9C:16"
    }
  }
}
```

Chọn `3` và nhập chính xác `XOA TAT CA` để xóa toàn bộ mẫu trong AS608 và toàn bộ người dùng trong JSON. UID vật lý trên thẻ không bị thay đổi.

### 3. Chạy hệ thống

Chạy `main.py`. Vì file nằm ở `/main.py`, MicroPython sẽ tự chạy nó khi ESP32 được cấp nguồn hoặc reset.

Người dùng hợp lệ quét thẻ:

```json
{"source":"rfid","result":"granted","uid":"89:CD:9C:16","user_id":"1","name":"phuong"}
```

Người dùng hợp lệ quét vân tay:

```json
{"source":"fingerprint","result":"granted","finger_id":1,"score":431,"user_id":"1","name":"phuong"}
```

Thẻ chưa đăng ký, vân tay không có trong JSON hoặc người dùng bị vô hiệu hóa sẽ trả về `denied`.

## Tự động đồng bộ users.json về Windows

Mở PowerShell tại thư mục dự án và chạy trước khi đăng ký:

```powershell
powershell -ExecutionPolicy Bypass -File .\sync_users_pc.ps1
```

Script dùng địa chỉ mẫu `192.x.x.x:1883`. Hãy thay bằng IP máy chạy broker:

```powershell
powershell -ExecutionPolicy Bypass -File .\sync_users_pc.ps1 -BrokerHost 192.x.x.x
```

Sau khi đăng ký hoặc xóa, ESP32 tự publish snapshot retained lên topic `esp32/access/<device_id>/users`; PowerShell nhận snapshot và ghi đè an toàn vào `users.json` nằm cùng thư mục với script. Vì message được retained, mở script sau khi đăng ký vẫn nhận được bản mới nhất. Có thể chạy `manage_users.py` và chọn `4` để gửi lại thủ công.

## MQTT local

Cấu hình Mosquitto thử nghiệm:

```conf
listener 1883
allow_anonymous true
```

Theo dõi sự kiện:

```powershell
mosquitto_sub -h 192.x.x.x -p 1883 -t "esp32/access/#" -v
```

Các topic:

- `esp32/access/<device_id>/status`: trạng thái online/offline;
- `esp32/access/<device_id>/events`: sự kiện thẻ và vân tay.

## Lỗi thường gặp

- `AS608: het thoi gian`: kiểm tra TX/RX nối chéo, baudrate 57600, nguồn và GND chung.
- `RC522 version=0x00/0xFF`: kiểm tra nguồn 3.3V và dây SPI.
- Không thấy JSON trên máy tính thay đổi: dữ liệu được ghi vào `/users.json` trên ESP32; dùng Thonny tải file đó về máy nếu cần.
- Không kết nối MQTT: kiểm tra ESP32 và broker cùng mạng, IP broker, port 1883 và Windows Firewall.

