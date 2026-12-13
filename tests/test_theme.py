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
    # Bundled Noto Sans Arabic first (registered from assets/fonts at
    # startup), then system Arabic fonts as offline fallbacks.
    assert FONT_FAMILIES[0] == "Noto Sans Arabic"
    assert "Segoe UI" in FONT_FAMILIES
    assert "Tahoma" in FONT_FAMILIES


def test_bundled_arabic_font_files_and_licence_ship_with_package():
    from daftar_aqsat.services.pdf_text import find_arabic_font
    from daftar_aqsat.ui.theme import bundled_font_files

    names = {path.name for path in bundled_font_files()}
    assert {"NotoSansArabic-Regular.ttf", "NotoSansArabic-Bold.ttf"} <= names
    fonts_dir = bundled_font_files()[0].parent
    licence = (fonts_dir / "OFL.txt").read_text(encoding="utf-8")
    assert "SIL Open Font License" in licence
    # PDF generation prefers the bundled font over system fonts.
    assert find_arabic_font().name == "NotoSansArabic-Regular.ttf"
