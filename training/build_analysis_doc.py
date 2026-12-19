"""Build the Vietnamese Word report with the saved YuNet training figures."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parent / "results"
RUN = ROOT / "yunet_n_640"
FIGURES = RUN / "evaluation_full"
OUTPUT = RUN / "PHAN_TICH_BIEU_DO_YUNET_CHI_TIET.docx"


def set_font(style, size, *, bold=False):
    style.font.name = "Times New Roman"
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.color.rgb = RGBColor(0, 0, 0)
    style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "Times New Roman")


def add_hyperlink(paragraph, label, url):
    part = paragraph.part
    relationship = part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), relationship)
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    run_font = OxmlElement("w:rFonts")
    run_font.set(qn("w:ascii"), "Times New Roman")
    run_font.set(qn("w:hAnsi"), "Times New Roman")
    props.append(run_font)
    run.append(props)
    text = OxmlElement("w:t")
    text.text = label
    run.append(text)
    link.append(run)
    paragraph._p.append(link)


def add_labeled_paragraph(document, label, content):
    paragraph = document.add_paragraph(style="Normal")
    paragraph.add_run(label).bold = True
    paragraph.add_run(content)
    return paragraph


def add_figure_page(document, number, heading, image, caption, read_text, interpretation):
    document.add_page_break()
    document.add_heading(f"{number}. {heading}", level=1)
    picture = document.add_paragraph()
    picture.alignment = WD_ALIGN_PARAGRAPH.CENTER
    picture.paragraph_format.space_after = Pt(2)
    picture.add_run().add_picture(str(image), width=Inches(6.25))
    figure_caption = document.add_paragraph(style="Caption")
    figure_caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
    figure_caption.paragraph_format.keep_with_next = True
    figure_caption.add_run(f"Hình {number}. {caption}")
    add_labeled_paragraph(document, "Cách đọc. ", read_text)
    add_labeled_paragraph(document, "Ý nghĩa. ", interpretation)


def add_header_footer(document):
    section = document.sections[0]
    header = section.header.paragraphs[0]
    header.text = "PHÂN TÍCH HUẤN LUYỆN YUNET"
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    header.runs[0].font.size = Pt(9)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run("Trang ")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)


def add_info_table(document, headings, rows, widths):
    table = document.add_table(rows=1, cols=len(headings))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    table.autofit = False
    for index, label in enumerate(headings):
        cell = table.rows[0].cells[index]
        cell.text = label
        cell.width = Inches(widths[index])
        for run in cell.paragraphs[0].runs:
            run.bold = True
    for values in rows:
        cells = table.add_row().cells
        for index, value in enumerate(values):
            cells[index].text = str(value)
            cells[index].width = Inches(widths[index])
            cells[index].vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
            for paragraph in cells[index].paragraphs:
                paragraph.paragraph_format.space_after = Pt(2)
                for run in paragraph.runs:
                    run.font.name = "Times New Roman"
                    run.font.size = Pt(10)
    for cell in table.rows[0].cells:
        for paragraph in cell.paragraphs:
            paragraph.paragraph_format.space_after = Pt(2)
            for run in paragraph.runs:
                run.font.name = "Times New Roman"
                run.font.size = Pt(10)
    return table


def main():
    for image in (
        FIGURES / "loss.png",
        FIGURES / "loss_components.png",
        FIGURES / "learning_rate.png",
        FIGURES / "precision_recall.png",
        FIGURES / "f1_by_threshold.png",
        RUN / "comparison_full.png",
        RUN / "wider_ap_comparison.png",
    ):
        if not image.is_file():
            raise FileNotFoundError(image)
    trained = json.loads((FIGURES / "summary.json").read_text(encoding="utf-8"))
    baseline = json.loads((ROOT / "baseline_evaluation_full" / "summary.json").read_text(encoding="utf-8"))
    with (RUN / "metrics.csv").open(newline="", encoding="utf-8") as handle:
        train_rows = list(csv.DictReader(handle))
    with (RUN / "val_metrics.csv").open(newline="", encoding="utf-8") as handle:
        val_rows = list(csv.DictReader(handle))
    assert len(train_rows) == len(val_rows) == 3
    assert trained["images"] == baseline["images"] == 3226

    document = Document()
    section = document.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = section.bottom_margin = Inches(0.8)
    section.left_margin = section.right_margin = Inches(0.9)
    section.header_distance = section.footer_distance = Inches(0.35)
    set_font(document.styles["Normal"], 12)
    set_font(document.styles["Title"], 18, bold=True)
    set_font(document.styles["Heading 1"], 15, bold=True)
    set_font(document.styles["Heading 2"], 13, bold=True)
    set_font(document.styles["Caption"], 10)
    for style_name in ("Normal", "Caption"):
        document.styles[style_name].paragraph_format.space_after = Pt(6)
        document.styles[style_name].paragraph_format.line_spacing = 1.1
    for style_name in ("Heading 1", "Heading 2"):
        document.styles[style_name].paragraph_format.space_before = Pt(10)
        document.styles[style_name].paragraph_format.space_after = Pt(6)
        document.styles[style_name].paragraph_format.keep_with_next = True
    for border in document.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
    add_header_footer(document)

    title = document.add_paragraph(style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.add_run("Phân tích các biểu đồ huấn luyện YuNet")
    subtitle = document.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle.add_run("Đợt fine-tune YuNet_n, tháng 12/2026").italic = True

    document.add_heading("Kết luận cần nhớ", level=1)
    document.add_paragraph(
        "Mô hình sau fine-tune nhận đúng hơn trong những lần nó báo có mặt, nhưng bỏ sót nhiều mặt hơn. "
        "F1 giảm từ 0,584 xuống 0,534 khi so sánh trên cùng 3.226 ảnh WIDER FACE validation. "
        "Vì vậy, checkpoint mới được lưu để nghiên cứu và chưa thay cho mô hình đang chạy trong hệ thống điểm danh."
    )
    document.add_paragraph(
        "Đợt chạy dùng checkpoint YuNet_n có sẵn, huấn luyện thêm 3 epoch với 300 ảnh mỗi epoch ở kích thước 640 × 640. "
        "Loss validation trong quá trình train được đo trên 200 ảnh. Các chỉ số AP, precision, recall và F1 ở bảng dưới "
        "được đo riêng trên toàn bộ 3.226 ảnh validation, gồm 39.697 khuôn mặt có nhãn."
    )
    document.add_heading("Bảng chỉ số cuối cùng", level=2)
    rows = [
        ("AP50", baseline["ap50"], trained["ap50"]),
        ("Precision tại ngưỡng 0,5", baseline["fixed_threshold_0_50"]["precision"], trained["fixed_threshold_0_50"]["precision"]),
        ("Recall tại ngưỡng 0,5", baseline["fixed_threshold_0_50"]["recall"], trained["fixed_threshold_0_50"]["recall"]),
        ("F1 tại ngưỡng 0,5", baseline["fixed_threshold_0_50"]["f1"], trained["fixed_threshold_0_50"]["f1"]),
        ("WIDER AP easy", baseline["wider_face_ap"]["easy"], trained["wider_face_ap"]["easy"]),
        ("WIDER AP medium", baseline["wider_face_ap"]["medium"], trained["wider_face_ap"]["medium"]),
        ("WIDER AP hard", baseline["wider_face_ap"]["hard"], trained["wider_face_ap"]["hard"]),
    ]
    table = document.add_table(rows=1, cols=3)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    table.autofit = False
    widths = (Inches(3.3), Inches(1.5), Inches(1.5))
    for index, heading in enumerate(("Chỉ số", "Mô hình gốc", "Sau fine-tune")):
        cell = table.rows[0].cells[index]
        cell.text = heading
        cell.width = widths[index]
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        for run in cell.paragraphs[0].runs:
            run.bold = True
    for label, original, current in rows:
        cells = table.add_row().cells
        for index, value in enumerate((label, f"{original:.3f}".replace(".", ","), f"{current:.3f}".replace(".", ","))):
            cells[index].text = value
            cells[index].width = widths[index]
            cells[index].vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            if index:
                cells[index].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    document.add_paragraph(
        "Precision: trong các mặt mô hình báo tìm thấy, bao nhiêu là đúng. "
        "Recall: trong các mặt có thật, mô hình tìm được bao nhiêu. "
        "F1 cân bằng hai chỉ số này. AP đo chất lượng phát hiện khi thay đổi ngưỡng tin cậy; IoU 0,5 "
        "nghĩa là hộp dự đoán phải chồng khớp đủ với hộp có nhãn."
    )

    document.add_page_break()
    document.add_heading("YuNet_n là mô hình gì?", level=1)
    document.add_paragraph(
        "YuNet_n là mô hình học sâu nhỏ gọn để tìm vị trí khuôn mặt trong ảnh. Nó trả về hộp bao, điểm tin cậy "
        "và 5 mốc khuôn mặt; nó không biết người đó tên gì. Trong dự án Smart Attendance, bước nhận diện danh tính "
        "thuộc mô hình SFace và phần đối chiếu nhân viên ở server."
    )
    document.add_paragraph(
        "Luồng xử lý: ảnh BGR → backbone YuNet → TFPN kết hợp đặc trưng → các nhánh dự đoán → lọc hộp trùng "
        "bằng NMS → danh sách mặt. Sau đó hệ thống mới có thể chuyển khuôn mặt đã căn chỉnh sang SFace."
    )
    document.add_heading("Cấu tạo của phiên bản đã train", level=2)
    add_info_table(document, ("Khối", "Chức năng trong mô hình"), (
        ("Backbone", "Các lớp tích chập lấy đặc trưng từ ảnh; 42.688 tham số."),
        ("TFPN (neck)", "Gộp đặc trưng ở ba độ phân giải để tìm mặt nhiều kích cỡ; 14.784 tham số."),
        ("Detection head", "Dự đoán lớp mặt, hộp bao, điểm có mặt và 5 mốc; 18.384 tham số."),
        ("Hậu xử lý", "Lọc dự đoán theo điểm tin cậy và NMS để bỏ các hộp chồng nhau."),
    ), (1.65, 4.65))
    document.add_paragraph(
        "Tổng cộng 75.856 tham số có thể học. Mô hình dự đoán 1 lớp “khuôn mặt” ở ba mức stride 8, 16 và 32. "
        "Với ảnh 640 × 640, ba bản đồ đặc trưng có kích thước 80 × 80, 40 × 40 và 20 × 20. "
        "ONNX đã xuất có 12 đầu ra: 4 loại dự đoán trên mỗi mức trong 3 mức."
    )
    document.add_heading("Nguồn gốc", level=2)
    source = document.add_paragraph("Mã huấn luyện và checkpoint gốc weights/yunet_n.pth lấy từ ")
    add_hyperlink(source, "ShiqiYu/libfacedetection.train", "https://github.com/ShiqiYu/libfacedetection.train")
    source.add_run(", commit dca340aa082c71081a68d17db8e58b33a58a914b. Mã nguồn có giấy phép BSD 3-Clause.")
    data = document.add_paragraph("Ảnh WIDER FACE train/validation được tải từ ")
    add_hyperlink(data, "CUHK-CSE trên Hugging Face", "https://huggingface.co/datasets/CUHK-CSE/wider_face")
    data.add_run("; bộ nhãn labelv2 do repo huấn luyện cung cấp và ghi rõ có nguồn từ SCRFD.")
    document.add_paragraph(
        "Checkpoint của lần chạy này được fine-tune từ checkpoint gốc, không khởi tạo ngẫu nhiên và không phải "
        "file YuNet ONNX mà backend hiện đang dùng. Dữ liệu WIDER FACE trên trang tải có giấy phép CC BY-NC-ND 4.0; "
        "cần xác nhận quyền sử dụng trước khi đưa mô hình đã train bằng bộ dữ liệu này vào sản phẩm thương mại."
    )

    document.add_page_break()
    document.add_heading("Cấu trúc thư mục training", level=1)
    document.add_paragraph("Các đường dẫn dưới đây đều tính từ thư mục training của dự án smart-attendance2.0.")
    add_info_table(document, ("Đường dẫn", "Dùng để làm gì"), (
        (".venv/", "Môi trường Python riêng cho việc train; không dùng chung với backend."),
        ("libfacedetection.train/", "Mã nguồn YuNet lấy từ GitHub; chứa model, lệnh train và eval."),
        ("libfacedetection.train/weights/yunet_n.pth", "Checkpoint gốc dùng làm điểm bắt đầu cho fine-tune."),
        ("libfacedetection.train/data/widerface/", "Ảnh WIDER FACE train/val và các tệp nhãn labelv2."),
        ("yunet_cli.patch", "Thay đổi cục bộ thêm khởi tạo từ checkpoint và chọn mẫu có seed."),
        ("evaluate_run.py", "Tính precision, recall, F1, AP50 và tạo các biểu đồ PNG."),
        ("results/yunet_n_640/", "Checkpoint, ONNX, log, CSV, biểu đồ và báo cáo của đợt 640 px."),
        ("results/yunet_n_640/evaluation_full/", "Chỉ số và biểu đồ trên toàn bộ 3.226 ảnh validation."),
        ("results/baseline_evaluation_full/", "Kết quả của checkpoint gốc, dùng để so sánh công bằng."),
    ), (2.6, 3.7))
    document.add_heading("Dữ liệu đi qua pipeline như thế nào?", level=2)
    document.add_paragraph(
        "Tập train có 12.880 file ảnh, trong đó 12.876 ảnh có bản ghi nhãn theo bộ labelv2. Đợt thử này chọn ngẫu nhiên "
        "một tập 300 ảnh với seed 42 và dùng lại chính tập đó qua cả 3 epoch. Mỗi ảnh có thể được cắt vuông ngẫu nhiên, "
        "đổi về 640 × 640, lọc mặt quá nhỏ rồi lật ngang với xác suất 50%."
    )
    document.add_paragraph(
        "Trong lúc train, loss validation được đo trên 200 ảnh khác (seed 43), sau khi giữ tỷ lệ và đệm ảnh thành "
        "640 × 640. Đánh giá cuối cùng chạy trên toàn bộ 3.226 ảnh validation với 39.697 khuôn mặt có nhãn. "
        "Các ảnh validation không được dùng để cập nhật trọng số."
    )

    document.add_page_break()
    document.add_heading("Thông số huấn luyện đã dùng", level=1)
    document.add_paragraph(
        "Bảng này lấy từ train.log của chính lần chạy, khác với cấu hình train đầy đủ 640 epoch được repo tham khảo."
    )
    add_info_table(document, ("Thông số", "Giá trị", "Giải thích ngắn"), (
        ("Mô hình / khởi tạo", "yunet_n; weights/yunet_n.pth", "Nạp trọng số có sẵn, tạo optimizer mới."),
        ("Thiết bị", "CPU; PyTorch 2.15.0+cpu", "Không chạy CUDA trong đợt này."),
        ("Ảnh train / validation khi train", "300 / 200", "Chọn một lần bằng seed 42/43; không dùng hết dữ liệu để train."),
        ("Epoch / batch / bước", "3 / 2 / 150 mỗi epoch", "Tổng 450 bước cập nhật trọng số."),
        ("Kích thước ảnh", "640 × 640", "Train cắt/resize; validation giữ tỷ lệ rồi đệm."),
        ("Optimizer", "SGD", "Cách cập nhật trọng số theo gradient."),
        ("Learning rate", "0,00001", "Không đổi trong 3 epoch."),
        ("Momentum / weight decay", "0,9 / 0,0005", "Các hệ số của SGD lấy từ CLI của repo."),
        ("Warmup / mốc giảm LR", "0 / epoch 400 và 544", "Các mốc 400/544 không tới trong 3 epoch."),
        ("Loss weights", "cls 1; bbox 5; obj 1; kps 0,1", "Trọng số bốn thành phần hàm mất mát."),
        ("Lưu / kiểm tra", "Mỗi epoch", "Có checkpoint và validation loss sau từng epoch."),
        ("Checkpoint được chọn", "Epoch 1", "Validation loss thấp nhất: 2,6503."),
    ), (1.55, 1.65, 3.1))
    document.add_heading("Cách tính các chỉ số cuối", level=2)
    document.add_paragraph(
        "Đánh giá trên đủ 3.226 ảnh validation, không chỉ 200 ảnh dùng xem loss. Một hộp dự đoán đúng nếu IoU với "
        "mặt có nhãn đạt ít nhất 0,5. Precision/recall/F1 trong bảng đầu dùng ngưỡng tin cậy 0,5; "
        "đường F1 thử các ngưỡng 0,05 đến 0,95. NMS dùng ngưỡng 0,45. AP easy/medium/hard là phép đo "
        "riêng của WIDER FACE."
    )

    add_figure_page(
        document, 1, "Loss: học trên train nhưng validation xấu dần", FIGURES / "loss.png",
        "Loss tổng theo epoch; xanh là train, cam là validation.",
        "Trục ngang là epoch (một lượt học); trục dọc là loss, càng thấp thường càng tốt khi so trên cùng tập dữ liệu. "
        "Train loss giảm từ 3,012 xuống 2,788, còn validation loss tăng từ 2,650 lên 2,820.",
        "Mô hình khớp tốt hơn với ảnh train nhưng chưa cải thiện trên 200 ảnh validation dùng trong lúc train. "
        "Epoch 1 có validation loss thấp nhất nên được lưu thành best_loss.pth. Ba epoch và 200 ảnh validation "
        "chỉ cho thấy xu hướng trong đợt thử này, chưa đủ để kết luận tổng quát về toàn bộ dữ liệu."
    )
    add_figure_page(
        document, 2, "Các thành phần loss: phần nào thay đổi?", FIGURES / "loss_components.png",
        "Loss phân loại (cls), vị trí hộp mặt (bbox), điểm có mặt (obj) và mốc khuôn mặt (kps).",
        "Mỗi màu ứng với một phần của loss; tên có tiền tố val_metrics là đo trên validation. "
        "Loss obj trên validation tăng từ 1,116 lên 1,277; bbox và cls gần như không đổi.",
        "Phần obj tăng là yếu tố chính khiến loss validation tổng tăng. Đường val kps nằm ở 0 vì nhãn validation "
        "trong đợt này không có mốc mắt, mũi, miệng; số 0 không có nghĩa dự đoán mốc khuôn mặt hoàn hảo. "
        "Không nên so trực tiếp độ cao của các thành phần như thể chúng cùng một loại sai số."
    )
    add_figure_page(
        document, 3, "Learning rate: tốc độ cập nhật trọng số", FIGURES / "learning_rate.png",
        "Learning rate giữ ở mức 0,00001 trong cả ba epoch.",
        "Trục ngang là epoch; trục dọc là learning rate, tức độ lớn bước cập nhật trọng số của mô hình. "
        "Đường nằm ngang vì cấu hình dùng cùng một mức 0,00001 trong ba epoch.",
        "Biểu đồ xác nhận cấu hình train đã dùng, không thể tự nó cho biết mô hình tốt hay xấu. "
        "Learning rate nhỏ giúp thay đổi checkpoint gốc thận trọng hơn, nhưng kết quả cuối vẫn phải dựa trên ảnh validation."
    )
    add_figure_page(
        document, 4, "Precision–Recall: bắt đúng và bỏ sót", FIGURES / "precision_recall.png",
        "Mỗi điểm là một ngưỡng tin cậy khác nhau trên 3.226 ảnh validation, IoU 0,5.",
        "Trục ngang recall là tỷ lệ mặt tìm được; trục dọc precision là tỷ lệ dự đoán đúng. "
        "Điểm càng gần góc trên bên phải càng tốt. Khi cố tìm thêm nhiều mặt, mô hình thường tạo thêm báo nhầm.",
        "Ở ngưỡng 0,5, precision đạt 0,964 nhưng recall chỉ 0,369: mô hình báo mặt khá chắc, song bỏ sót nhiều mặt. "
        "Hạ ngưỡng đến 0,05 nâng recall lên khoảng 0,570 nhưng precision giảm còn khoảng 0,505. "
        "Đường cong cho thấy cần chọn ngưỡng theo mục tiêu sử dụng, không chỉ nhìn một con số precision cao."
    )
    add_figure_page(
        document, 5, "F1 theo ngưỡng: chọn mức tin cậy nào?", FIGURES / "f1_by_threshold.png",
        "Đường xanh là F1, cam là precision, xanh lá là recall theo confidence threshold.",
        "Khi tăng ngưỡng, mô hình chỉ nhận các dự đoán chắc chắn hơn: precision tăng nhưng recall giảm. "
        "Tại 0,5, F1 là 0,534. Trong các ngưỡng đã thử, 0,2 cho F1 khoảng 0,612 trên chính tập validation này.",
        "Số 0,612 là mức tốt nhất được chọn sau khi nhìn cùng bộ ảnh, nên có thể lạc quan hơn kết quả trên ảnh mới. "
        "Muốn chốt ngưỡng cho hệ thống, cần thử trên một bộ ảnh độc lập chụp bằng camera thật. "
        "Đổi ngưỡng phát hiện mặt cũng không thay thế việc đánh giá độ đúng của nhận diện nhân viên bằng SFace."
    )
    add_figure_page(
        document, 6, "So sánh tổng thể với mô hình gốc", RUN / "comparison_full.png",
        "Cùng bộ validation, cùng ảnh 640 × 640 và cùng quy tắc IoU 0,5.",
        "Cột xanh là checkpoint gốc; cột cam là checkpoint sau fine-tune. AP50 giảm 0,561 xuống 0,546; "
        "precision tăng 0,931 lên 0,964 nhưng recall giảm 0,425 xuống 0,369.",
        "Mô hình mới ít báo nhầm hơn nhưng bỏ sót thêm mặt, nên F1 giảm từ 0,584 xuống 0,534. "
        "Precision cao hơn không đồng nghĩa hệ thống điểm danh tốt hơn nếu người cần quét lại bị bỏ sót. "
        "Vì vậy chưa nên thay mô hình gốc bằng checkpoint này."
    )
    add_figure_page(
        document, 7, "WIDER FACE AP: ảnh dễ, vừa và khó", RUN / "wider_ap_comparison.png",
        "AP theo ba nhóm độ khó của WIDER FACE trên toàn bộ validation.",
        "Easy tăng nhẹ từ 0,900 lên 0,904; medium gần như ngang nhau (0,870 và 0,869); "
        "hard giảm từ 0,699 xuống 0,678. Cột cao hơn nghĩa là kết quả phát hiện tốt hơn trong nhóm đó.",
        "Cải thiện rất nhỏ ở nhóm dễ không bù được mức giảm ở nhóm khó. Kết quả này phù hợp với nhận xét từ F1 và AP50: "
        "đợt fine-tune chưa cho một mô hình tốt hơn để đưa vào hệ thống thực tế."
    )

    document.add_heading("Kết luận sử dụng", level=2)
    document.add_paragraph(
        "Đây là một đợt fine-tune nhỏ để tạo log và kiểm chứng pipeline, chưa phải lịch train đầy đủ 640 epoch. "
        "Checkpoint mới chưa tốt hơn bản gốc trên các chỉ số quan trọng nên chưa dùng để thay mô hình hiện tại. "
        "ONNX đã xuất có đầu vào cố định 640 × 640, trong khi backend đang đặt kích thước theo ảnh chụp; "
        "muốn tích hợp cần xử lý kích thước và thử lại trên ảnh camera thực tế."
    )

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    document.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    main()
