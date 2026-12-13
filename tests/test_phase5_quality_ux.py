"""Phase 5: pagination/search, contract preview, blind count, OCR bounds,
Arabic labels, dark theme, icons, CI gating and the legacy archive."""
from pathlib import Path
import threading
import xml.etree.ElementTree as ET

import pytest
from PIL import Image

from daftar_aqsat.core.labels import (
    audit_action_label, audit_entity_label, document_type_label,
    payment_method_label, status_label,
)
from daftar_aqsat.core.pagination import Page, normalize_page
from daftar_aqsat.database.connection import connect, initialize_database
from daftar_aqsat.services.cashbox import (
    CashboxService, blind_count_difference, blind_count_needs_confirmation,
)
from daftar_aqsat.services.contracts import ContractService
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.ocr import (
    LocalOCR, OCRCancelled, OCRError, check_tesseract_installation,
)
from daftar_aqsat.services.payments import PaymentService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.ui.icons import ICONS_DIR, PAGE_ICONS, icon_path
from daftar_aqsat.ui.theme import DARK_TOKENS, TOKENS, build_stylesheet

ROOT = Path(__file__).parents[1]
SCHEMA = ROOT / "src" / "daftar_aqsat" / "database" / "schema.sql"


def make_db(tmp_path):
    db = tmp_path / "store.sqlite3"
    initialize_database(db, SCHEMA)
    return db


def test_pagination_math_clamps_and_reports_range():
    assert normalize_page(99, 50, 505) == (11, 50, 500)
    assert normalize_page(0, 50, 0) == (1, 50, 0)
    page = Page(list(range(5)), total=505, page=11, page_size=50)
    assert (page.first_index, page.last_index, page.page_count) == (501, 505, 11)
    assert page.has_previous and not page.has_next


def test_search_and_pagination_beyond_old_500_cap(tmp_path):
    db = make_db(tmp_path)
    with connect(db) as conn:
        conn.executemany(
            "INSERT INTO customers(customer_code, full_name, phone) "
            "VALUES (?, ?, ?)",
            [(f"CUS-{i:06d}", f"زبون {i:04d}", f"0550{i:06d}")
             for i in range(1, 506)])
        conn.executemany(
            "INSERT INTO products(name, sku, installment_price_da, "
            "quantity_on_hand) VALUES (?, ?, 1000, 1)",
            [(f"منتج {i:04d}", f"SKU-{i:04d}") for i in range(1, 506)])
        conn.commit()

    customers = CustomerService(db)
    last = customers.list_page("", page=11, page_size=50)
    assert last.total == 505 and len(last.items) == 5
    assert customers.list_page("زبون 0505").total == 1
    assert customers.count("0550000505") == 1

    products = ProductService(db)
    assert products.list_page("", page=11).total == 505
    assert products.list_page("SKU-0505").items[0]["name"] == "منتج 0505"
    assert products.get(products.list_page("SKU-0505").items[0]["id"])


def test_contracts_and_payments_paginate_and_overdue_count(tmp_path):
    db = make_db(tmp_path)
    customer = CustomerService(db).create("زبون تجريبي")
    CashboxService(db).open_session(0)
    product_id = ProductService(db).create(
        "ثلاجة", installment_price_da=12000, opening_quantity=10)
    contracts = ContractService(db)
    for _ in range(3):
        contracts.create(customer.id, product_id, 1, 0, 2,
                         "2020-01-01", "2019-12-01")
    page = contracts.list_page("", page=2, page_size=2)
    assert page.total == 3 and len(page.items) == 1
    assert contracts.count("زبون") == 3

    installment_id = contracts.installments(page.items[0]["id"])[0]["id"]
    PaymentService(db).collect(installment_id, 1000)
    payments = PaymentService(db)
    assert payments.list_page("", page=1, page_size=1).total == 1
    # 6 installments due in 2020, one partially paid: all still overdue.
    assert payments.overdue_count() == 6


def test_contract_preview_figures_and_affordability_note(tmp_path):
    db = make_db(tmp_path)
    customer = CustomerService(db).create("زبون المعاينة")
    product_id = ProductService(db).create(
        "غسالة", installment_price_da=100001, opening_quantity=2)
    preview = ContractService(db).preview(
        customer.id, product_id, 1, 1, 3, "2027-01-31")
    assert preview["total_da"] == 100001
    assert preview["financed_da"] == 100000
    assert preview["first_installment_da"] == 33334
    assert preview["last_installment_da"] == 33333
    assert preview["last_due_date"] == "2027-03-31"
    assert preview["stock_sufficient"] is True
    # No confirmed salary slips: note instead of a fabricated verdict.
    assert preview["affordability"] is None
    assert "ثلاثة أشهر" in preview["affordability_note"]
    with connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM contracts").fetchone()[0] == 0


def test_blind_count_difference_and_confirmation_rule():
    assert blind_count_difference(1000, 1000) == 0
    assert not blind_count_needs_confirmation(1000, 1000)
    assert blind_count_difference(950, 1000) == -50
    assert blind_count_needs_confirmation(1050, 1000)


def test_arabic_labels_cover_stored_codes():
    for code in ("active", "completed", "cancelled", "defaulted", "pending",
                 "partial", "paid", "late", "waived", "partially_returned",
                 "returned", "expired", "claimed", "resolved", "reviewed"):
        label = status_label(code)
        assert label != code and any("\u0600" <= ch <= "\u06ff" for ch in label)
    assert document_type_label("national_id") == "بطاقة التعريف"
    assert payment_method_label("bank_transfer") == "تحويل بنكي"
    assert audit_action_label("backup_restored") == "استرجاع نسخة"
    assert audit_entity_label("contracts") == "عقد"


def test_ocr_rejects_oversized_image_before_tesseract(tmp_path, monkeypatch):
    path = tmp_path / "huge.png"
    Image.new("RGB", (6001, 10), "white").save(path)
    called = []
    monkeypatch.setattr(
        "daftar_aqsat.services.ocr.pytesseract.image_to_string",
        lambda *a, **k: called.append(1) or "x")
    with pytest.raises(OCRError, match="كبيرة جدًا"):
        LocalOCR().extract(path)
    assert called == []


def test_ocr_progress_and_cancellation(tmp_path, monkeypatch):
    path = tmp_path / "scan.png"
    Image.new("RGB", (40, 20), "white").save(path)
    monkeypatch.setattr(
        "daftar_aqsat.services.ocr.pytesseract.image_to_string",
        lambda *a, **k: "نص مستخرج")
    seen = []
    assert LocalOCR().extract(
        path, progress=lambda d, t: seen.append((d, t))) == "نص مستخرج"
    assert seen == [(0, 1), (1, 1)]

    cancel = threading.Event()
    cancel.set()
    with pytest.raises(OCRCancelled):
        LocalOCR().extract(path, cancel_event=cancel)


def test_tesseract_installation_check_reports_missing_languages(tmp_path):
    (tmp_path / "tesseract.exe").write_bytes(b"MZ")
    problems = check_tesseract_installation(tmp_path)
    assert len(problems) == 3
    assert all("traineddata" in problem for problem in problems)
    (tmp_path / "tessdata").mkdir()
    for lang in ("ara", "fra", "eng"):
        (tmp_path / "tessdata" / f"{lang}.traineddata").write_bytes(b"x")
    assert check_tesseract_installation(tmp_path) == []


def test_dark_theme_is_complete_and_distinct():
    assert set(DARK_TOKENS) == set(TOKENS)
    qss = build_stylesheet(DARK_TOKENS)
    assert "$" not in qss
    assert DARK_TOKENS["bg"] in qss and TOKENS["bg"] not in qss


def test_sidebar_icons_are_valid_svg_assets():
    assert len(PAGE_ICONS) == 12
    for name in PAGE_ICONS + ["search", "collapse", "moon", "sun"]:
        path = icon_path(name)
        assert path.is_file(), name
        ET.parse(path)  # well-formed XML, no binary icon fonts
    assert ICONS_DIR.name == "icons"


def test_ci_gates_build_on_tests_and_deps_are_split():
    build = (ROOT / ".github/workflows/windows-build.yml").read_text()
    assert "needs: tests" in build
    assert "ruff check" in build
    runtime = (ROOT / "requirements.txt").read_text()
    assert "pytest" not in runtime and "pyinstaller" not in runtime.lower()
    dev = (ROOT / "requirements-dev.txt").read_text()
    assert "pytest" in dev and "pyinstaller" in dev and "ruff" in dev
    script = (ROOT / "scripts/build_windows.ps1").read_text()
    assert "RequireTesseract" in script and "ara" in script
    assert "unsigned" in script.lower()


def test_legacy_html_is_archived_out_of_product_path():
    assert not (ROOT / "دفتر_الأقساط_الاحترافي.html").exists()
    archived = ROOT / "archive/legacy-html/دفتر_الأقساط_الاحترافي.html"
    assert archived.is_file()
    warning = (ROOT / "archive/legacy-html/README.md").read_text()
    assert "غير معتمدة لبيانات حقيقية" in warning
    for source in (ROOT / "src").rglob("*.py"):
        assert "دفتر_الأقساط_الاحترافي" not in source.read_text()


def test_windows_manual_test_document_covers_release_checks():
    doc = (ROOT / "docs/WINDOWS_MANUAL_TEST.md").read_text()
    for needle in ("دون إنترنت", "عدّ أعمى", "OCR", "نسخة `.daftar-backup`",
                   "التحديث من إصدار سابق", "الوضع الداكن", "SmartScreen",
                   "Ctrl+K"):
        assert needle in doc, needle
