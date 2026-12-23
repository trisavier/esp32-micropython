# Tài liệu huấn luyện YuNet và bộ YuNet–ArcFace

## Vị trí file

- [Báo cáo tổng quan](YuNet-ArcFace-Tai-lieu/Mo-dau.html) và [báo cáo kiểm tra chi tiết](YuNet-ArcFace-Tai-lieu/Bao-cao-YuNet.html) mở trực tiếp bằng trình duyệt.
- [Biểu đồ](YuNet-ArcFace-Tai-lieu/02-Bieu-do), [CSV và JSON](YuNet-ArcFace-Tai-lieu/03-So-lieu), [checkpoint theo epoch](YuNet-ArcFace-Tai-lieu/04-Checkpoint), [trọng số cuối](YuNet-ArcFace-Tai-lieu/01-Trong-so) và [đối chiếu model tác giả](YuNet-ArcFace-Tai-lieu/05-Doi-chieu).
- [SHA256SUMS.txt](YuNet-ArcFace-Tai-lieu/SHA256SUMS.txt) lưu mã kiểm tra của 50 tệp trong bộ tài liệu.
- `YuNet-ArcFace/` là ứng dụng Windows tham khảo, chỉ lưu cục bộ. Máy chủ điểm danh chạy trực tiếp các model ONNX.

## Kết quả chính trong bộ tài liệu

YuNet_n được huấn luyện đến **epoch 640** trên WIDER FACE. Báo cáo ghi 12.876 ảnh huấn luyện, batch 16, ảnh 640 × 640 và 805 bước mỗi epoch. Bảng `metrics.csv` chứa lịch sử 640 epoch; `AP-9-moc.csv` và `val_metrics.csv` chứa các lần đánh giá. Checkpoint được chọn theo AP trung bình ở epoch 640; loss kiểm định thấp nhất ở epoch 560.

| YuNet trên WIDER FACE validation, 3.226 ảnh, IoU 0,50 | Easy AP | Medium AP | Hard AP | AP trung bình |
| --- | ---: | ---: | ---: | ---: |
| Model trong hệ thống, xuất ONNX epoch 640 | 92,01% | 89,11% | 54,71% | **78,61%** |
| Model tác giả dùng để đối chiếu | 90,03% | 87,00% | 69,95% | **82,33%** |

Model hiện dùng cao hơn ở nhóm Easy và Medium, thấp hơn ở nhóm Hard; AP trung bình thấp hơn **3,72 điểm phần trăm**. Báo cáo chỉ ra mặt rất nhỏ là điểm yếu rõ nhất. Thử trên ba video mẫu ghi nhận 2.330/2.428 khung có hộp khớp mục tiêu, tương đương 95,96% theo tiêu chí của báo cáo. Đây là **chỉ số phát hiện khuôn mặt**, không phải độ chính xác nhận diện nhân viên.

ArcFace `w600k_r50.onnx` trong gói được tài liệu nguồn mô tả là trọng số có sẵn từ InsightFace `buffalo_l`. Bộ số liệu 640 epoch và biểu đồ ở đây **chỉ thuộc YuNet**; không có log huấn luyện lại ArcFace hoặc phép đo F1, tỷ lệ nhận đúng danh tính trên nhân viên thực tế. Ngưỡng ArcFace trên server cần đánh giá riêng bằng ảnh của người đã đăng ký và người lạ.

![Đường loss của YuNet](YuNet-ArcFace-Tai-lieu/02-Bieu-do/01-Loss.png)

![AP theo epoch](YuNet-ArcFace-Tai-lieu/02-Bieu-do/02-AP.png)

## Quan hệ với hệ thống điểm danh

Hai ONNX trong `YuNet-ArcFace-Tai-lieu/01-Trong-so/` có SHA-256 trùng với hai file đang chạy trong `backend/models/`:

| Model | SHA-256 |
| --- | --- |
| `yunet_n_640.onnx` | `fe9c230cc726d23bb8ce579d59c5bf1dbed8473e328f9370b45d5b839db9dea6` |
| `w600k_r50.onnx` | `4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43` |

Backend lấy model theo cấu hình `.env` trong thư mục `backend/models/`. Các checkpoint, CSV và biểu đồ trong `training/` phục vụ việc đánh giá. Kho Git lưu các tệp ONNX và PTH bằng Git LFS. Sau khi clone, chạy `git lfs pull` rồi `git lfs fsck` tại thư mục gốc để tải và kiểm tra các tệp này.
