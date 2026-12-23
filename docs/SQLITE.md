# SQLite trên máy chủ Smart Attendance 2.0

## Vận hành

Máy chủ FastAPI chạy trên laptop và mở tệp `data/smart-attendance.sqlite3`.
Thư mục gốc là `smart-attendance2.0`. ESP32 cần kết nối tới laptop bằng mạng
nội bộ để gửi ảnh, nhận phản hồi và gửi sự kiện vân tay. Cần giữ FastAPI và
Mosquitto hoạt động. Nếu laptop tắt hoặc ESP32 mất Wi-Fi thì không thể ghi
điểm danh. Internet có thể ngắt khi mạng nội bộ còn hoạt động.

Cấu hình trong `.env` của bản đang chạy là

```ini
STORAGE_BACKEND=sqlite
SQLITE_PATH=data/smart-attendance.sqlite3
```

Chạy hệ thống bằng `.\run-smart-attendance.cmd`. Sau khi đổi cấu hình máy chủ,
dùng `.\run-smart-attendance.cmd -RestartBackend -NoResetDevice`. FastAPI phục vụ
[báo cáo](http://127.0.0.1:8000/attendance-report) và
[đăng ký](http://127.0.0.1:8000/face-enrollment) trực tiếp trên cổng `8000`.
Mosquitto dùng cổng `1883`. Không cần Node-RED hoặc cổng `1880`.

```powershell
(Invoke-RestMethod http://127.0.0.1:8000/api/v1/storage/health).data
(Invoke-RestMethod http://127.0.0.1:8000/api/v1/devices/esp32-s3-cam-01/mqtt-status).data
.\.venv\Scripts\python.exe -m backend.sqlite_admin verify
```

Kết quả mong đợi gồm `storage_backend=sqlite`, `status=ok` cho kho dữ liệu,
thiết bị ONLINE và không có lỗi khi kiểm tra tệp. API sức khỏe chung vẫn giữ
định dạng cũ. Dùng URL có `storage/health` để kiểm tra chính xác kho đang dùng.

## Đối chiếu lần chuyển ngày 24/12/2026

| Bảng nguồn | Bảng SQLite | Số dòng đã nhập |
| --- | --- | ---: |
| Employees | employees | 4 |
| Devices | devices | 1 |
| FaceProfiles | face_profiles | 14 |
| FingerprintCredentials | fingerprint_credentials | 4 |
| AttendanceEvents | attendance_events | 27 |
| AccessEvents | access_events | 86 |
| RequestLog | request_log | 112 |
| Tổng | | 248 |

Đây là số liệu tại thời điểm chuyển. Sau lượt thử thật, bảng chấm công đã tăng
lên 28 dòng. Ba người có tổng cộng 14 vector ArcFace. Các liên kết vân tay vẫn
giữ nguyên ID trên AS608. Việc sao lưu SQLite chỉ sao lưu liên kết, không sao
lưu mẫu vân tay nằm trong bộ nhớ cảm biến.

Mỗi lần ghi, FastAPI kiểm tra mã sự kiện và các điều kiện trong một giao dịch.
Gửi lại cùng sự kiện không sinh thêm lượt. Hai lượt cùng nhân viên cách nhau
dưới 30 giây bị chặn. Mỗi ngày có tối đa một CHECK_IN và một CHECK_OUT,
tính theo đồng hồ máy chủ UTC+7. AS608 chỉ phục vụ kiểm soát cửa.

## Đặt lại chấm công hôm nay

1. Trên chính máy chạy FastAPI, mở [Báo cáo theo ngày](http://127.0.0.1:8000/attendance-report?view=summary).
   Bấm **Xóa** tại dòng nhân viên cần sửa trong ngày hôm nay (UTC+7).
   Chức năng này chỉ dùng cho SQLite trên máy chủ cục bộ.
2. Nếu chưa cấu hình, đặt mật khẩu quản trị dài 10–128 ký tự. Lần đặt mật
   khẩu đầu tiên chưa xóa lượt nào. Máy lưu muối và giá trị băm PBKDF2-SHA256
   trong `data/.attendance-admin-v1`, tách khỏi tệp SQLite.
3. Kiểm tra tên nhân viên, ngày và phạm vi. Chọn **Chỉ xóa giờ ra, giữ giờ vào**
   (`CHECK_OUT`) hoặc **Xóa cả giờ vào và giờ ra** (`ALL`). Nếu mới có lượt vào,
   **Xóa giờ vào** (`ALL`) xóa đúng lượt `CHECK_IN` đó.
4. Nhập mật khẩu và xác nhận xóa riêng. Nếu vừa có lượt quét mới hoặc ngày
   đã đổi, máy chủ từ chối thao tác. Tải lại bảng và kiểm tra lại dữ liệu.

Máy chủ khóa ghi, đối chiếu toàn bộ mã sự kiện của nhân viên trong ngày rồi
tạo và kiểm tra một bản sao SQLite riêng trong `data/backups/before-attendance-reset/`.
Nếu sao lưu thất bại, dữ liệu được giữ nguyên. Việc xóa và ghi nhật ký
`attendance.reset_today` trong `request_log` phải cùng thành công. Nhật ký lưu
mã lượt đã xóa để yêu cầu cũ gửi lại không tạo lại lượt đó.

Khi quét mới, hệ thống áp dụng khoảng chống trùng 30 giây kể từ lượt gần
nhất còn lưu. Xóa lượt ra cho phép chấm ra lại. Xóa hết lượt hôm nay cho
phép chấm vào lại. Lịch sử mở cửa bằng vân tay được giữ nguyên.

## Sao lưu

FastAPI kiểm tra lúc khởi động và mỗi giờ. Trong ngày có chạy dịch vụ, nó tạo
một bản sao đã kiểm tra tại `data/backups/daily/`. Có bảy vị trí luân phiên
theo thứ trong tuần. Bản sao thủ công nằm riêng ở `data/backups/`.
Sao lưu ngay sau khi nhập dữ liệu quan trọng và trước khi di chuyển máy.

```powershell
.\.venv\Scripts\python.exe -m backend.sqlite_admin backup
```

Lệnh in ra đường dẫn tệp vừa tạo. Lệnh dùng API sao lưu của SQLite để bao gồm
cả phần dữ liệu đã ghi trong WAL. Không sao chép riêng tệp chính khi đang chạy.
Bản sao trên cùng ổ đĩa không bảo vệ được khi mất laptop hoặc hỏng ổ. Nên giữ
thêm một bản ở nơi riêng có kiểm soát truy cập. SQLite và bản sao chứa thông
tin nhân viên, mẫu nhận diện và lịch sử ra vào. Tệp không được mã hóa riêng
bởi ứng dụng. Thư mục `data/` đã bị loại khỏi Git.

## Khôi phục hoặc chuyển máy

1. Kiểm tra bản sao trước khi dùng. Ví dụ với bản sao vừa chép vào thư mục dự án.

   ```powershell
   .\.venv\Scripts\python.exe -m backend.sqlite_admin --db data/restored.sqlite3 verify
   ```

2. Tạm ngừng quét, giữ lại tệp cũ. Đặt `SQLITE_PATH=data/restored.sqlite3`
   trong `.env`, chạy lại máy chủ bằng lệnh có `-RestartBackend` và kiểm tra
   các API trên. Khi chuyển máy, chép cả hai model ONNX vào `backend/models/`
   và cấu hình đúng địa chỉ máy chủ cho ESP32. Để giữ mật khẩu quản trị khi
   chuyển máy, chép riêng tệp `.attendance-admin-v1` vào thư mục chứa cơ sở
   dữ liệu đích. Bản sao SQLite không bao gồm tệp này.
3. Đối chiếu số nhân viên và các lượt mới nhất. Một bản sao cũ không chứa
   những thay đổi phát sinh sau thời điểm sao lưu.

Nếu là cài đặt hoàn toàn mới và chưa có dữ liệu, lệnh
`python -m backend.sqlite_admin init` trong môi trường ảo tạo cơ sở dữ liệu
trống và đăng ký thiết bị `esp32-s3-cam-01`. Lệnh từ chối ghi đè tệp cũ.
FastAPI sẽ báo lỗi nếu thiếu cơ sở dữ liệu đã cấu hình.

## Nguồn Google cũ

Bảy bảng gốc được giữ nguyên. Hệ thống không tự đồng bộ hai chiều, không tự
chuyển về Google khi SQLite lỗi. Nếu chủ động chuyển lại `google_sheets`,
phải đối chiếu các sự kiện mới bên SQLite trước khi cho phép ghi. Bản ghi
CHECK_OUT thử nghiệm sau khi chuyển chỉ có ở SQLite.

Công cụ `python -m backend.sqlite_admin --db data/imported.sqlite3 import-json <file>`
nhận JSON có khóa là tên bảy bảng nguồn, mỗi giá trị là danh sách các dòng,
dòng đầu chứa tên cột như trong `google_apps_script/Setup.gs`. Giá trị ngày
dùng số ngày của Sheets hoặc chuỗi ISO. Công cụ đối chiếu từng hàng và kiểm tra
khóa ngoại trước khi tạo tệp đích mới. Không chạy lệnh nhập vào kho đang dùng.
