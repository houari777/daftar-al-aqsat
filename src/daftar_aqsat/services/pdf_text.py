"""Arabic table PDF writer shared by reports (ReportLab + reshaping)."""
from __future__ import annotations

from pathlib import Path

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

# The bundled Noto Sans Arabic (OFL 1.1, ui/assets/fonts/) wins over
# system fonts so PDFs render identically offline on any machine.
_BUNDLED_FONT = (Path(__file__).resolve().parent.parent
                 / "ui" / "assets" / "fonts"
                 / "NotoSansArabic-Regular.ttf")
_FONT_CANDIDATES = (
    str(_BUNDLED_FONT),
    "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/tahoma.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansArabic-Regular.ttf",
)


def find_arabic_font() -> Path | None:
    return next((Path(p) for p in _FONT_CANDIDATES if Path(p).exists()), None)


def _rtl(value) -> str:
    return get_display(arabic_reshaper.reshape(str(value if value is not None else "-")))


def write_table_pdf(path, title, headers, rows) -> Path:
    font_path = find_arabic_font()
    if font_path is None:
        raise RuntimeError("لم يتم العثور على خط عربي مضمّن أو في النظام (Noto/Arial/Tahoma).")
    if "DaftarArabic" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("DaftarArabic", str(font_path)))
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    page = landscape(A4)
    c = canvas.Canvas(str(target), pagesize=page)
    width, height = page
    cols = max(1, len(headers))
    col_w = (width - 60) / cols

    def header(y):
        c.setFont("DaftarArabic", 14)
        c.drawCentredString(width / 2, height - 35, _rtl(title))
        c.setFont("DaftarArabic", 9)
        for i, h in enumerate(headers):
            x = width - 30 - (i + 1) * col_w
            c.rect(x, y - 18, col_w, 18)
            c.drawCentredString(x + col_w / 2, y - 13, _rtl(h))
        return y - 18

    y = header(height - 60)
    c.setFont("DaftarArabic", 9)
    for row in rows:
        if y < 50:
            c.showPage()
            y = header(height - 60)
            c.setFont("DaftarArabic", 9)
        y -= 18
        for i, value in enumerate(row):
            x = width - 30 - (i + 1) * col_w
            c.rect(x, y, col_w, 18)
            text = f"{value:,}" if isinstance(value, int) else str(value if value is not None else "-")
            c.drawCentredString(x + col_w / 2, y + 5, _rtl(text[:60]))
    c.save()
    return target
