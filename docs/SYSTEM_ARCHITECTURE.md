# Kiến trúc Smart Attendance 2.0

## 1. Máy chủ và lưu trữ

Từ 24/12/2026, FastAPI chạy trên Windows và lưu dữ liệu chính vào SQLite.
Xem [vận hành, sao lưu và khôi phục](SQLITE.md). Google Sheets giữ bản dữ liệu
tại thời điểm chuyển. Mỗi tiến trình dùng một kho dữ liệu đã chọn.

Chạy `.\run-smart-attendance.cmd` trong thư mục `smart-attendance2.0`.
FastAPI tại `http://127.0.0.1:8000` phục vụ `/attendance-report`,
`/face-enrollment`, `/camera-preview` và `/face-test`. Giao diện Node-RED cũ
nằm trong `Backup/node-red-legacy/`. Hệ thống hoạt động độc lập với cổng 1880.

FastAPI chạy YuNet để phát hiện mặt và ArcFace để tạo vector nhận diện.
Hồ sơ SFace cũ thuộc model khác nên phải đăng ký lại để dùng với ArcFace.

## 2. Thành phần và trách nhiệm

| Thành phần | Trách nhiệm |
| --- | --- |
| ESP32-S3-CAM | GPIO39 mở phiên quét mặt, GPIO2 hủy phiên. Bo hiển thị ảnh trên TFT, gửi JPEG tới FastAPI, đọc AS608 và điều khiển SG90 cùng hai LED qua PCA9685. |
| FastAPI | Chạy YuNet và ArcFace, kiểm tra quyền vân tay và ghi giao dịch SQLite. |
| SQLite | Lưu nhân viên, hồ sơ, thiết bị, liên kết vân tay, lịch sử chấm công, ra vào và nhật ký yêu cầu. |
| Mosquitto MQTT | Truyền heartbeat, sự kiện, lệnh và phản hồi trên cổng 1883 giữa FastAPI và ESP32. |
| Trình duyệt | Tải trang và gọi API trên cùng máy chủ FastAPI. |

## 3. Sơ đồ kiến trúc

```mermaid
flowchart LR
    ESP[ESP32-S3-CAM\nOV5640 + buttons + AS608 + TFT + PCA9685]
    UI[Trình duyệt]
    API[FastAPI monolith\nREST + rules + YuNet/ArcFace]
    CACHE[Embedding cache\nin memory]
    DB[(SQLite)]
    MQTT[(Mosquitto MQTT)]

    ESP -->|JPEG multipart / REST| API
    ESP <-->|events, commands, responses| MQTT
    API <-->|events, commands, responses| MQTT
    UI <-->|HTML + REST, cổng 8000| API
    API <-->|SQL| DB
    API <--> CACHE
```

ESP32 và UI không mở tệp SQLite. FastAPI xử lý JPEG trong RAM. Mẫu vân tay
nằm trên AS608. Liên kết giữa nhân viên, cảm biến và vị trí mẫu ở SQLite.

## 4. Face enrollment và recognition

### Enrollment

1. UI gửi 3–5 JPEG multipart tới `POST /api/v1/faces/enroll`.
2. FastAPI yêu cầu đúng một khuôn mặt trong từng ảnh và tạo embedding ArcFace.
3. Mỗi vector 512 chiều được chuẩn hóa, lưu ở dạng float32 rồi mã hóa Base64.
4. Repository ghi cả bộ vector vào `face_profiles` với cùng `enrollment_id`.
5. Cập nhật `employees.active_face_enrollment_id` trong cùng giao dịch.
6. FastAPI xóa cache cũ và giải phóng ảnh trong bộ nhớ.

Việc dùng con trỏ `active_face_enrollment_id` giúp batch cũ vẫn còn để audit
nhưng chỉ một batch được nhận diện. Nếu append batch mới lỗi, con trỏ chưa đổi
và batch cũ vẫn hoạt động.

### Recognition

1. Khi khởi động, FastAPI chạy thử hai model với dữ liệu giả và tải hồ sơ ở nền.
2. ESP32 hoặc UI gửi JPEG tới `POST /api/v1/faces/recognize`. Khi bấm GPIO39,
   thiết bị chỉ gửi một yêu cầu tại một thời điểm và tiếp tục hiển thị hình live.
   Mỗi lần gửi HTTP ở chế độ live được chờ tối đa 5 giây. Nếu mạng lỗi, bo thử
   lại với cùng mã sự kiện. Khi hết phiên 30 giây, bo ưu tiên kết quả đã nhận,
   hủy yêu cầu còn chờ và nhắc kiểm tra web nếu chưa biết kết quả.
3. FastAPI phát hiện đúng một mặt, tạo embedding và so sánh với cache active.
4. Khi điểm so khớp đạt ngưỡng, FastAPI gọi `attendance.process`. Giao dịch
   xác minh thiết bị, nhân viên, mã sự kiện và các lượt đã ghi.
5. FastAPI trả kết quả cho bo sau khi giao dịch thành công. Khuôn mặt chỉ
   dùng cho chấm công.

## 5. Tính nhất quán khi ghi SQLite

Mỗi yêu cầu mở một kết nối ngắn, bật khóa ngoại và dùng chế độ WAL.
`BEGIN IMMEDIATE` đặt các bước kiểm tra, quyết định và ghi trong cùng một
giao dịch. `event_id` là khóa chính. Gửi lặp với thông tin mâu thuẫn bị từ
chối. Khóa duy nhất theo nhân viên, ngày và hành động ngăn ghi trùng. Giới hạn
30 giây được kiểm tra cả khi hai lượt nằm hai bên mốc nửa đêm.
Thời gian theo máy chủ UTC+7. Lỗi trong giao dịch làm hủy thay đổi.

## 6. Vân tay và MQTT

- FastAPI kiểm tra liên kết cũ trước khi gửi lệnh đăng ký. AS608 kiểm tra
  lại vị trí trên cảm biến trước khi lưu mẫu.
- ESP32 gửi `ACCESS_REQUEST` qua MQTT. FastAPI kiểm tra quyền và ghi quyết
  định vào `access_events`. Cảm biến phải báo đã nhấc ngón tay mới nhận lượt mới.
- Khi có `GRANTED`, TFT hiện tên và SG90 ở CH0 mở về 0° trong 3 giây rồi
  đóng về 90°. LED xanh ở CH1, LED đỏ ở CH2. Relay và buzzer đều tắt.
- FastAPI theo dõi heartbeat MQTT trong RAM và tính trạng thái theo tuổi bản tin.
- RC522/RFID được tạm hoãn ngày 2026-11-21 và không có trong runtime hiện tại.

TFT thay LCD1602 và dùng landscape 320x240. JPEG vẫn được gửi nguyên bản tới
FastAPI; song song, firmware giải mã vào framebuffer RGB565 dùng lại để hiển thị
cục bộ, không lưu ảnh. Touch và microSD không tham gia MVP. Lỗi TFT không được
làm hỏng attendance.

## 7. Bảo mật và vận hành

- Giữ riêng `.env`, `firmware/secrets.py`, cơ sở dữ liệu và bản sao lưu.
- Chỉ máy chủ cục bộ được phép đặt lại chấm công hôm nay. Xem [quy trình](SQLITE.md).
- Kiểm tra `/api/v1/storage/health` để xác nhận FastAPI đang mở được SQLite.
- Nếu tệp bị mất, máy chủ dừng khởi động để tránh chuyển sang kho rỗng.

## 8. Lịch sử chuyển từ MySQL sang Sheets tháng 11/2026

1. Chốt contract này và data model.
2. Thêm source Apps Script và setup worksheet, chưa đổi runtime FastAPI.
3. Viết `sheets_repository.py` cùng test mock/contract.
4. Chuyển EmployeeService và AttendanceService, chạy test cạnh tranh thật — đã
   hoàn thành ngày 2026-11-13 trên Apps Script Version 3.
5. Chuyển FaceProfiles — hoàn thành storage round-trip ngày 2026-11-13 trên
   Apps Script Version 4 và hoàn thành kiểm thử recognition thật với 3 người,
   `NO_FACE`, `MULTIPLE_FACES`, `NOT_RECOGNIZED` ngày 2026-11-14.
6. Dependency/config MySQL đã được gỡ sau khi integration Apps Script đạt;
   lịch sử Git vẫn giữ bản cũ.

Không triển khai tất cả bước migration trong một commit khó rollback.
