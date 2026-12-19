"""Create a browser preview of the DOCX when Word PDF export is unavailable."""

from __future__ import annotations

import re
from pathlib import Path

import mammoth


ROOT = Path(__file__).resolve().parent / "results" / "yunet_n_640"
INPUT = ROOT / "PHAN_TICH_BIEU_DO_YUNET_CHI_TIET.docx"
OUTPUT = ROOT / "analysis_doc_render" / "preview.html"


def main():
    with INPUT.open("rb") as handle:
        result = mammoth.convert_to_html(handle)
    body = re.sub(r"<h1([^>]*)>([1-7]\. )", r'<h1 class="figure"\1>\2', result.value)
    body = re.sub(
        r"<h1([^>]*)>(YuNet_n là mô hình gì\?|Cấu trúc thư mục training|Thông số huấn luyện đã dùng)",
        r'<h1 class="chapter"\1>\2',
        body,
    )
    css = """
    @page { size: letter; margin: 0.8in 0.9in; }
    body { font-family: 'Times New Roman', serif; font-size: 12pt; line-height: 1.1; }
    h1 { font-size: 15pt; margin: 10pt 0 6pt; }
    h2 { font-size: 13pt; margin: 10pt 0 6pt; }
    h1.figure, h1.chapter { break-before: page; page-break-before: always; }
    img { max-width: 6.25in; height: auto; }
    p { margin: 0 0 6pt; }
    table { width: 100%; border-collapse: collapse; font-size: 11pt; }
    th, td { border: 1px solid #d9d9d9; padding: 4pt; }
    tr { break-inside: avoid; }
    """
    html = f'<!doctype html><html lang="vi"><head><meta charset="utf-8"><style>{css}</style></head><body>{body}</body></html>'
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(html, encoding="utf-8")
    print(f"{OUTPUT} images={html.count('<img ')} warnings={len(result.messages)}")


if __name__ == "__main__":
    main()
