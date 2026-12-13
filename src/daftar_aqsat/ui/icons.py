"""Inline SVG line icons shipped as package assets (no binary icon fonts)."""
from pathlib import Path

ICONS_DIR = Path(__file__).resolve().parent / "assets" / "icons"

# Sidebar icon per page index, matching main.SECTIONS order.
PAGE_ICONS = [
    "dashboard", "customers", "products", "contracts", "payments",
    "suppliers", "cashbox", "reports", "settings", "warranty",
    "users", "sales",
]


def icon_path(name: str) -> Path:
    return ICONS_DIR / f"{name}.svg"


def make_icon(name: str, color: str = "#D9E8E2", size: int = 20):
    """Render an SVG asset in ``color``; fall back to the raw file icon."""
    from PySide6.QtCore import QByteArray, Qt
    from PySide6.QtGui import QIcon, QPainter, QPixmap

    path = icon_path(name)
    if not path.is_file():
        return QIcon()
    try:
        from PySide6.QtSvg import QSvgRenderer

        svg = path.read_text(encoding="utf-8").replace("#D9E8E2", color)
        renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        pixmap = QPixmap(size * 2, size * 2)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        return QIcon(pixmap)
    except Exception:
        return QIcon(str(path))
