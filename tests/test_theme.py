"""Mizan design-system tokens and stylesheet generation (no Qt needed)."""
from daftar_aqsat.ui.theme import FONT_FAMILIES, TOKENS, build_stylesheet


def test_approved_mizan_palette_is_used():
    assert TOKENS["primary"] == "#0E7569"
    assert TOKENS["gold"] == "#C79A3B"
    assert TOKENS["bg"] == "#F6F4EF"
    assert TOKENS["sidebar"] == "#0B2E2A"


def test_stylesheet_covers_every_page_surface():
    qss = build_stylesheet()
    for selector in (
        "QFrame#sidebar", "QPushButton#navButton:checked", "QFrame#topbar",
        "QFrame#kpiCard", "QFrame#heroCard", "QTableWidget",
        "QHeaderView::section", "QPushButton#primaryButton",
        "QPushButton#dangerButton", "QLineEdit:focus", "QComboBox",
        "QDateEdit", "QTabBar::tab:selected", "QDialog",
        "QProgressBar::chunk", "QScrollBar:vertical",
        'QLabel#statusBadge[tone="danger"]', "QFrame#emptyState",
    ):
        assert selector in qss, selector


def test_stylesheet_has_no_old_navy_theme_and_no_unresolved_tokens():
    qss = build_stylesheet()
    assert "#081426" not in qss
    assert "#12c8e8" not in qss
    assert "$" not in qss


def test_arabic_font_stack_has_offline_fallbacks():
    assert FONT_FAMILIES[0] == "IBM Plex Sans Arabic"
    assert "Segoe UI" in FONT_FAMILIES
    assert "Tahoma" in FONT_FAMILIES
