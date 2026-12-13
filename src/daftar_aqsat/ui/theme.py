"""Mizan design system tokens and the single application stylesheet.

The QSS is generated from the token table below so a future dark theme only
needs a second token table.  This module intentionally does not import Qt at
module level: ``build_stylesheet`` stays pure Python and unit-testable on
machines without Qt's graphical libraries, while ``apply_theme`` imports Qt
lazily when a real application/window exists.
"""
from string import Template


# Approved Mizan palette for Daftar Al-Aqsat (light theme).
TOKENS = {
    "bg": "#F6F4EF",            # warm ivory canvas
    "surface": "#FFFFFF",
    "surface_2": "#FBFAF6",
    "ink": "#17251F",
    "ink_2": "#5A6B62",
    "ink_3": "#66766C",         # darkened from the mockup for WCAG AA on ivory
    "line": "#E6E1D4",
    "line_strong": "#D8D0BC",
    "primary": "#0E7569",
    "primary_strong": "#0A5C53",
    "primary_soft": "#E2F1ED",
    "gold": "#C79A3B",
    "gold_strong": "#9A7422",   # gold text that keeps AA contrast on light
    "gold_soft": "#F6ECD4",
    "sidebar": "#0B2E2A",
    "sidebar_2": "#0E3A34",
    "sidebar_ink": "#D9E8E2",
    "sidebar_muted": "#9DB8AE",
    "success": "#1E8E5A",
    "success_bg": "#E3F4EA",
    "warning": "#8F5E0B",       # AA-safe amber text; fills use warning_bg
    "warning_bg": "#FBF0D9",
    "danger": "#C0392B",
    "danger_bg": "#FBE9E6",
    "info": "#2563A8",
    "info_bg": "#E5EEF8",
    "neutral_bg": "#ECEEEA",
}

# Dark Mizan: same hues, deep green-charcoal canvas.  Every token above
# is overridden so build_stylesheet(DARK_TOKENS) is complete.
DARK_TOKENS = {
    "bg": "#101815",
    "surface": "#1A2420",
    "surface_2": "#212E29",
    "ink": "#EDF3F0",
    "ink_2": "#B9C8C0",
    "ink_3": "#9DB0A5",
    "line": "#2E3D36",
    "line_strong": "#40544A",
    "primary": "#2FA391",
    "primary_strong": "#7FD1C0",
    "primary_soft": "#1E3A34",
    "gold": "#D9B45C",
    "gold_strong": "#E8C97E",
    "gold_soft": "#3A3120",
    "sidebar": "#0B2E2A",
    "sidebar_2": "#0E3A34",
    "sidebar_ink": "#D9E8E2",
    "sidebar_muted": "#9DB8AE",
    "success": "#5FC98E",
    "success_bg": "#1D3829",
    "warning": "#E5B95C",
    "warning_bg": "#3D321D",
    "danger": "#F08A7D",
    "danger_bg": "#40241F",
    "info": "#7FB3E0",
    "info_bg": "#1E3040",
    "neutral_bg": "#2A3630",
}

# 4-point spacing scale and shape tokens from the design document.
SPACING = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 20, "xxl": 24, "xxxl": 32}
RADII = {"card": 16, "control": 10, "nav": 12, "dialog": 20, "pill": 999}

# Arabic-first stack.  Noto Sans Arabic (Regular/SemiBold/Bold, SIL OFL
# 1.1 -- see assets/fonts/OFL.txt) is bundled and registered at startup
# by register_bundled_fonts(), so Arabic renders the same offline on
# every Windows machine; system fonts remain as fallbacks.
FONT_FAMILIES = [
    "Noto Sans Arabic",
    "IBM Plex Sans Arabic",
    "Tajawal",
    "Segoe UI",
    "Tahoma",
    "Arial",
    "DejaVu Sans",
    "sans-serif",
]
FONT_STACK = ", ".join(f"'{name}'" if " " in name else name for name in FONT_FAMILIES)


_QSS = Template("""
* {
    font-family: $font_stack;
    color: $ink;
    selection-background-color: $primary_soft;
    selection-color: $ink;
}
QMainWindow, QDialog, QMessageBox { background: $bg; }
QWidget#content, QStackedWidget { background: $bg; }
QScrollArea { background: transparent; border: 0; }
QScrollArea > QWidget > QWidget { background: transparent; }
QToolTip {
    background: $sidebar; color: #FFFFFF; border: 0;
    border-radius: 8px; padding: 6px 10px; font-size: 12px;
}

/* ---------- Typography ---------- */
QLabel { background: transparent; font-size: 14px; }
QLabel#pageTitle { font-size: 24px; font-weight: 800; color: $ink; }
QLabel#sectionTitle, QLabel#panelTitle {
    font-size: 16px; font-weight: 700; color: $ink; padding-top: 6px;
}
QLabel#muted, QLabel#dashMuted { color: $ink_2; font-size: 13px; }
QLabel#hint, QLabel#dashHint { color: $ink_3; font-size: 12px; }
QLabel#financeSummary {
    background: $primary_soft; color: $primary_strong;
    border: 1px solid $line; border-radius: 12px;
    padding: 12px 16px; font-size: 14px; font-weight: 600;
}

/* ---------- Sidebar ---------- */
QFrame#sidebar { background: $sidebar; border: 0; }
QLabel#brandMark {
    background: $gold; color: $sidebar; border-radius: 12px;
    font-size: 20px; font-weight: 800;
    min-width: 42px; max-width: 42px; min-height: 42px; max-height: 42px;
    qproperty-alignment: AlignCenter;
}
QLabel#brand { color: #FFFFFF; font-size: 21px; font-weight: 800; }
QLabel#sideTagline { color: $gold; font-size: 12px; font-weight: 600; }
QFrame#brandDivider { background: $gold; max-height: 2px; border: 0; }
QLabel#navGroupLabel {
    color: $sidebar_muted; font-size: 11px; font-weight: 700;
    padding: 14px 10px 4px 10px;
}
QPushButton#navButton {
    color: $sidebar_ink; background: transparent;
    border: 0; border-right: 3px solid transparent;
    border-radius: 12px; padding: 11px 14px;
    text-align: right; font-size: 14px; font-weight: 600;
    min-height: 22px;
}
QPushButton#navButton:hover { background: rgba(255, 255, 255, 18); color: #FFFFFF; }
QPushButton#navButton:checked {
    background: rgba(255, 255, 255, 28); color: #FFFFFF;
    border-right: 3px solid $gold; font-weight: 700;
}
QPushButton#navButton:focus { border: 1px solid $gold; border-right: 3px solid $gold; }
QFrame#userCard {
    background: rgba(255, 255, 255, 16);
    border: 1px solid rgba(255, 255, 255, 28);
    border-radius: 14px;
}
QLabel#userAvatar {
    background: $primary; color: #FFFFFF; border-radius: 17px;
    font-size: 15px; font-weight: 800;
    min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px;
    qproperty-alignment: AlignCenter;
}
QLabel#sideUser { color: #FFFFFF; font-size: 13px; font-weight: 700; }
QLabel#sideRole, QLabel#sideVersion { color: $sidebar_muted; font-size: 11px; }

/* ---------- Topbar ---------- */
QFrame#topbar {
    background: $surface; border: 1px solid $line; border-radius: 16px;
}
QLabel#topbarTitle { font-size: 17px; font-weight: 800; color: $ink; }
QLabel#topbarSub { color: $ink_2; font-size: 12px; }
QLabel#statusChip {
    background: $success_bg; color: $success;
    border-radius: 999px; padding: 5px 12px;
    font-size: 12px; font-weight: 700;
}
QLabel#dateChip {
    background: $gold_soft; color: $gold_strong;
    border-radius: 999px; padding: 5px 12px;
    font-size: 12px; font-weight: 700;
}

/* ---------- Cards and panels ---------- */
QFrame#card, QFrame#panel, QFrame#dashCard, QFrame#dashPanel, QFrame#metricCard {
    background: $surface; border: 1px solid $line; border-radius: 16px;
}
QFrame#kpiCard {
    background: $surface; border: 1px solid $line; border-radius: 16px;
}
QFrame#heroCard {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 $primary, stop:1 $sidebar);
    border: 1px solid $primary_strong; border-radius: 16px;
}
QLabel#kpiLabel {
    color: $ink_2; font-size: 12px; font-weight: 700;
}
QLabel#kpiValue { color: $ink; font-size: 30px; font-weight: 800; }
QLabel#kpiValue[accent="primary"] { color: $primary_strong; }
QLabel#kpiValue[accent="success"] { color: $success; }
QLabel#kpiValue[accent="warning"] { color: $warning; }
QLabel#kpiValue[accent="danger"] { color: $danger; }
QLabel#kpiValue[accent="gold"] { color: $gold_strong; }
QLabel#kpiHint { color: $ink_3; font-size: 12px; }
QLabel#heroLabel { color: #CFE8E1; font-size: 12px; font-weight: 700; }
QLabel#heroValue { color: #FFFFFF; font-size: 34px; font-weight: 800; }
QLabel#heroHint { color: $gold_soft; font-size: 12px; font-weight: 600; }
QLabel#dashValue { color: $ink; font-size: 26px; font-weight: 800; }
QLabel#dashTitle { font-size: 24px; font-weight: 800; color: $ink; }

/* ---------- Buttons ---------- */
QPushButton {
    background: $surface; color: $ink;
    border: 1px solid $line_strong; border-radius: 10px;
    padding: 9px 16px; font-size: 14px; font-weight: 600;
    min-height: 22px;
}
QPushButton:hover { background: $surface_2; border-color: $primary; color: $primary_strong; }
QPushButton:pressed { background: $primary_soft; }
QPushButton:focus { border: 2px solid $primary; }
QPushButton:disabled { background: $neutral_bg; color: $ink_3; border-color: $line; }
QPushButton#primaryButton, QDialogButtonBox QPushButton {
    background: $primary; color: #FFFFFF; border: 1px solid $primary;
    font-weight: 700;
}
QPushButton#primaryButton:hover, QDialogButtonBox QPushButton:hover {
    background: $primary_strong; border-color: $primary_strong; color: #FFFFFF;
}
QPushButton#primaryButton:pressed { background: $sidebar; }
QPushButton#dangerButton {
    background: $surface; color: $danger; border: 1px solid $danger;
}
QPushButton#dangerButton:hover { background: $danger_bg; color: $danger; }
QPushButton#ghostButton {
    background: transparent; border: 1px solid transparent; color: $primary_strong;
}
QPushButton#ghostButton:hover { background: $primary_soft; }

/* ---------- Inputs ---------- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit,
QTextEdit, QPlainTextEdit {
    background: $surface; color: $ink;
    border: 1px solid $line_strong; border-radius: 10px;
    padding: 8px 12px; font-size: 14px; min-height: 24px;
    selection-background-color: $primary_soft;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QDateEdit:focus, QTimeEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {
    border: 2px solid $primary;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDateEdit:disabled {
    background: $neutral_bg; color: $ink_3;
}
QComboBox::drop-down { border: 0; width: 28px; }
QComboBox QAbstractItemView {
    background: $surface; color: $ink;
    border: 1px solid $line; border-radius: 10px; padding: 4px;
    selection-background-color: $primary_soft; selection-color: $ink;
    outline: 0;
}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button,
QDateEdit::up-button, QDateEdit::down-button {
    border: 0; background: transparent; width: 20px;
}
QCalendarWidget QWidget { background: $surface; color: $ink; }
QCalendarWidget QAbstractItemView {
    background: $surface; color: $ink;
    selection-background-color: $primary; selection-color: #FFFFFF;
}
QCheckBox, QRadioButton { spacing: 8px; font-size: 14px; }
QCheckBox::indicator, QRadioButton::indicator { width: 18px; height: 18px; }
QCheckBox::indicator {
    border: 1px solid $line_strong; border-radius: 5px; background: $surface;
}
QCheckBox::indicator:checked { background: $primary; border-color: $primary; }
QRadioButton::indicator {
    border: 1px solid $line_strong; border-radius: 9px; background: $surface;
}
QRadioButton::indicator:checked { background: $primary; border-color: $primary; }

/* ---------- Tables ---------- */
QTableWidget, QTableView {
    background: $surface; alternate-background-color: $surface_2;
    color: $ink; border: 1px solid $line; border-radius: 14px;
    gridline-color: $line; font-size: 14px; outline: 0;
}
QTableWidget::item, QTableView::item {
    padding: 8px 10px; border: 0;
    border-bottom: 1px solid $line;
}
QTableWidget::item:hover, QTableView::item:hover { background: $primary_soft; }
QTableWidget::item:selected, QTableView::item:selected {
    background: $primary_soft; color: $ink;
}
QHeaderView::section {
    background: $surface_2; color: $ink_2;
    border: 0; border-bottom: 1px solid $line;
    padding: 11px 10px; font-size: 12px; font-weight: 700;
}
QTableCornerButton::section { background: $surface_2; border: 0; }

/* ---------- Tabs, groups, dialogs ---------- */
QTabWidget::pane {
    background: $surface; border: 1px solid $line; border-radius: 14px;
    top: -1px;
}
QTabBar::tab {
    background: transparent; color: $ink_2;
    border: 0; border-bottom: 3px solid transparent;
    padding: 10px 18px; font-size: 14px; font-weight: 600;
}
QTabBar::tab:selected { color: $primary_strong; border-bottom: 3px solid $gold; }
QTabBar::tab:hover { color: $ink; }
QGroupBox {
    background: $surface; border: 1px solid $line; border-radius: 14px;
    margin-top: 14px; padding: 16px 12px 12px 12px;
    font-size: 14px; font-weight: 700;
}
QGroupBox::title {
    subcontrol-origin: margin; subcontrol-position: top right;
    right: 14px; padding: 0 6px; color: $primary_strong;
}
QDialog QLabel { font-size: 14px; }
QMessageBox QLabel { font-size: 14px; }
QMenu {
    background: $surface; color: $ink;
    border: 1px solid $line; border-radius: 12px; padding: 6px;
}
QMenu::item { padding: 8px 14px; border-radius: 8px; }
QMenu::item:selected { background: $primary_soft; }
QSplitter::handle { background: $line; }

/* ---------- Progress, scrollbars ---------- */
QProgressBar {
    background: $neutral_bg; border: 0; border-radius: 999px;
    min-height: 10px; max-height: 10px; text-align: center;
    color: transparent; font-size: 1px;
}
QProgressBar::chunk { background: $primary; border-radius: 999px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: $line_strong; border-radius: 5px; min-height: 36px; min-width: 36px;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background: $ink_3;
}
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---------- Status badges, alerts, empty states ---------- */
QLabel#statusBadge {
    border-radius: 999px; padding: 4px 12px;
    font-size: 12px; font-weight: 700;
    qproperty-alignment: AlignCenter;
}
QLabel#statusBadge[tone="success"] { background: $success_bg; color: $success; }
QLabel#statusBadge[tone="warning"] { background: $warning_bg; color: $warning; }
QLabel#statusBadge[tone="danger"] { background: $danger_bg; color: $danger; }
QLabel#statusBadge[tone="info"] { background: $info_bg; color: $info; }
QLabel#statusBadge[tone="neutral"] { background: $neutral_bg; color: $ink_2; }
QFrame#emptyState {
    background: $surface_2; border: 1px dashed $line_strong; border-radius: 16px;
}
QLabel#emptyTitle { font-size: 16px; font-weight: 700; color: $ink; }
QLabel#emptyHint { color: $ink_2; font-size: 13px; }
QLabel#alertSuccess {
    background: $success_bg; color: $success; border-radius: 12px;
    padding: 10px 14px; font-weight: 600;
}
QLabel#alertWarning {
    background: $warning_bg; color: $warning; border-radius: 12px;
    padding: 10px 14px; font-weight: 600;
}
QLabel#alertDanger {
    background: $danger_bg; color: $danger; border-radius: 12px;
    padding: 10px 14px; font-weight: 600;
}
QLabel#paginationInfo { color: $ink_2; font-size: 13px; font-weight: 600; }
QPushButton#iconButton {
    background: transparent; border: 1px solid transparent;
    border-radius: 10px; padding: 7px 10px; color: $ink_2;
}
QPushButton#iconButton:hover { background: $primary_soft; color: $primary_strong; }
QPushButton#sidebarToggle {
    color: $sidebar_ink; background: transparent; border: 0;
    border-radius: 10px; padding: 8px; font-size: 15px; font-weight: 700;
}
QPushButton#sidebarToggle:hover { background: rgba(255, 255, 255, 18); color: #FFFFFF; }
QLabel#previewSummary {
    background: $gold_soft; color: $ink; border: 1px solid $line;
    border-radius: 12px; padding: 12px 16px; font-size: 14px;
}
""")


def build_stylesheet(tokens=None):
    """Return the complete Mizan QSS for the given token table."""
    values = dict(TOKENS)
    if tokens:
        values.update(tokens)
    values["font_stack"] = FONT_STACK
    return _QSS.substitute(values)


_bundled_fonts_registered = False


def bundled_font_files():
    """Bundled Arabic font files shipped inside the package."""
    from pathlib import Path

    fonts_dir = Path(__file__).resolve().parent / "assets" / "fonts"
    return sorted(fonts_dir.glob("*.ttf")) if fonts_dir.is_dir() else []


def register_bundled_fonts():
    """Register the bundled Noto Sans Arabic with Qt (idempotent).

    Returns the family names Qt accepted; an empty list means the UI
    falls back to system Arabic fonts (Segoe UI / Tahoma on Windows).
    """
    global _bundled_fonts_registered
    from PySide6.QtGui import QFontDatabase

    families = []
    for font_file in bundled_font_files():
        font_id = QFontDatabase.addApplicationFont(str(font_file))
        if font_id >= 0:
            families += QFontDatabase.applicationFontFamilies(font_id)
    _bundled_fonts_registered = True
    return families


def preferred_font_family():
    """First available family from the Arabic-first stack (Qt required)."""
    from PySide6.QtGui import QFontDatabase

    if not _bundled_fonts_registered:
        register_bundled_fonts()

    available = set(QFontDatabase.families())
    for family in FONT_FAMILIES:
        if family in available:
            return family
    return "sans-serif"


def apply_theme(target, dark=False):
    """Apply font + stylesheet to a QApplication or any QWidget."""
    from PySide6.QtGui import QFont

    if not _bundled_fonts_registered:
        register_bundled_fonts()
    font = QFont()
    # setFamilies keeps the fallback chain; Latin digits stay Latin in the
    # data itself, and Segoe UI/Tahoma render them tabularly in tables.
    font.setFamilies(FONT_FAMILIES)
    font.setPointSize(11)
    target.setFont(font)
    target.setStyleSheet(build_stylesheet(DARK_TOKENS if dark else None))
