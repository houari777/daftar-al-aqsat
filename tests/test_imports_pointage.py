"""Legacy Excel import + postal (CCP) deduction pointage."""
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from daftar_aqsat.core.permissions import Actor, PermissionDenied
from daftar_aqsat.database.connection import connect, initialize_database
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.imports import (
    ImportService, normalize_name, parse_amount, parse_date_value,
)
from daftar_aqsat.services.finance import FinanceService
from daftar_aqsat.services.payments import PaymentService

SCHEMA = (Path(__file__).parents[1] / "src" / "daftar_aqsat"
          / "database" / "schema.sql")

LEGACY_HEADERS = ["اسم الزبون*", "رقم الهاتف", "رقم الحساب البريدي CCP",
                  "رقم العقد القديم", "تاريخ العقد", "وصف المنتج",
                  "المبلغ الإجمالي", "المقدم المدفوع", "مبلغ القسط الشهري*",
                  "عدد الأقساط المتبقية*", "تاريخ أول قسط متبقٍ*", "ملاحظات"]
DEDUCTION_HEADERS = ["رقم الحساب البريدي CCP", "اسم الزبون",
                     "المبلغ المقتطع*", "تاريخ الاقتطاع*",
                     "مرجع الاقتطاع", "ملاحظات"]


def setup_db(tmp_path):
    db = tmp_path / "store.sqlite3"
    initialize_database(db, SCHEMA)
    return db


def write_xlsx(path, sheet_title, headers, rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_title
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    return path


def legacy_file(tmp_path, rows=None):
    return write_xlsx(tmp_path / "legacy.xlsx", "القوائم القديمة",
                      LEGACY_HEADERS, rows if rows is not None else [
        ["أحمد بن يوسف", "0550123456", "111222333", "OLD-001",
         "01/06/2026", "ثلاجة", 120000, 20000, 10000, 10, "31/01/2027", ""],
        ["فاطمة الزهراء", "0660987654", "444555666", "OLD-002",
         "01/07/2026", "غسالة", "", 0, 5000, 4, "01/02/2027", ""],
    ])


def deduction_file(tmp_path, rows, name="ccp.xlsx"):
    return write_xlsx(tmp_path / name, "اقتطاعات البريد",
                      DEDUCTION_HEADERS, rows)


def test_template_has_instructions_and_both_sheets(tmp_path):
    db = setup_db(tmp_path)
    target = ImportService(db).create_template(tmp_path / "template.xlsx")
    workbook = load_workbook(target)
    assert workbook.sheetnames == ["تعليمات", "القوائم القديمة",
                                   "اقتطاعات البريد"]
    assert workbook["القوائم القديمة"].sheet_view.rightToLeft
    # Importing the untouched template creates nothing (example rows).
    result = ImportService(db).apply_legacy(target)
    assert result["created_contracts"] == 0


def test_legacy_import_creates_customer_contract_and_schedule(tmp_path):
    db = setup_db(tmp_path)
    path = legacy_file(tmp_path)
    service = ImportService(db)
    preview = service.preview_legacy(path)
    assert preview["summary"] == {
        "total": 2, "ready": 2, "duplicates": 0, "errors": 0,
        "new_customers": 2, "financed_da": 120000}
    result = service.apply_legacy(path)
    assert result["created_contracts"] == 2
    assert result["created_customers"] == 2
    with connect(db) as conn:
        contract = conn.execute(
            "SELECT * FROM contracts WHERE contract_number='OLD-001'"
        ).fetchone()
        assert contract["total_price_da"] == 120000
        assert contract["down_payment_da"] == 20000
        assert contract["financed_amount_da"] == 100000
        assert contract["status"] == "active"
        installments = conn.execute(
            "SELECT due_date, amount_due_da FROM installments "
            "WHERE contract_id=? ORDER BY installment_no",
            (contract["id"],)).fetchall()
        assert len(installments) == 10
        assert installments[0]["due_date"] == "2027-01-31"
        assert installments[1]["due_date"] == "2027-02-28"  # month-end
        assert installments[2]["due_date"] == "2027-03-31"
        assert all(i["amount_due_da"] == 10000 for i in installments)
        customer = conn.execute(
            "SELECT * FROM customers WHERE ccp_account='111222333'"
        ).fetchone()
        assert customer["full_name"] == "أحمد بن يوسف"
        item = conn.execute(
            "SELECT * FROM contract_items WHERE contract_id=?",
            (contract["id"],)).fetchone()
        assert item["description"] == "ثلاجة" and item["product_id"] is None
        # Down payment paid in the past is not a new receipt.
        assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 0
        audit = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE action='legacy_imported'"
        ).fetchone()[0]
        assert audit == 1


def test_legacy_reimport_is_idempotent(tmp_path):
    db = setup_db(tmp_path)
    path = legacy_file(tmp_path)
    service = ImportService(db)
    service.apply_legacy(path)
    again = service.apply_legacy(path)
    assert again["created_contracts"] == 0
    assert again["created_customers"] == 0
    assert again["duplicates"] == 2
    with connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM contracts").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 2


def test_legacy_invalid_rows_reported_not_imported(tmp_path):
    db = setup_db(tmp_path)
    path = legacy_file(tmp_path, rows=[
        ["زبون صحيح", "", "999888777", "OLD-100", "", "تلفاز", "", 0,
         8000, 5, "01/03/2027", ""],
        ["", "", "", "OLD-101", "", "", "", 0, 0, 0, "ليس تاريخًا", ""],
        ["زبون آخر", "", "", "OLD-102", "", "", 999999, 0,
         "7 500 دج", 2, "2027-03-01", ""],
    ])
    service = ImportService(db)
    preview = service.preview_legacy(path)
    assert preview["summary"]["ready"] == 2
    assert preview["summary"]["errors"] == 1
    assert preview["rows"][1]["errors"]
    # Conflicting given total: warning, computed total wins.
    assert preview["rows"][2]["warnings"]
    assert preview["rows"][2]["total_da"] == 15000
    result = service.apply_legacy(path)
    assert result["created_contracts"] == 2
    with connect(db) as conn:
        numbers = {r[0] for r in conn.execute(
            "SELECT contract_number FROM contracts")}
    assert numbers == {"OLD-100", "OLD-102"}


def test_legacy_matches_existing_customer_by_ccp(tmp_path):
    db = setup_db(tmp_path)
    existing = CustomerService(db).create(
        "أحمد بن يوسف", phone="0550000000", ccp_account="111222333")
    result = ImportService(db).apply_legacy(legacy_file(tmp_path))
    assert result["created_customers"] == 1  # only Fatima is new
    with connect(db) as conn:
        owner = conn.execute(
            "SELECT customer_id FROM contracts WHERE contract_number='OLD-001'"
        ).fetchone()[0]
    assert owner == existing.id


def test_legacy_csv_with_french_headers(tmp_path):
    db = setup_db(tmp_path)
    path = tmp_path / "legacy.csv"
    path.write_text(
        "Client;Compte CCP;Mensualité;Mensualités restantes;"
        "Première échéance\n"
        "Karim Boudiaf;777666555;12 000;6;01/04/2027\n",
        encoding="utf-8")
    result = ImportService(db).apply_legacy(path)
    assert result["created_contracts"] == 1
    with connect(db) as conn:
        row = conn.execute("SELECT financed_amount_da FROM contracts").fetchone()
    assert row[0] == 72000


def _imported_db(tmp_path):
    db = setup_db(tmp_path)
    ImportService(db).apply_legacy(legacy_file(tmp_path))
    return db


def test_pointage_preview_categories(tmp_path):
    db = _imported_db(tmp_path)
    path = deduction_file(tmp_path, [
        # Ahmed pays his January installment in full (by CCP).
        ["111222333", "", 10000, "05/02/2027", "REF-1", ""],
        # Unknown account/name.
        ["000111222", "شخص مجهول", 7000, "05/02/2027", "REF-2", ""],
        # Same reference twice in one file -> duplicate.
        ["111222333", "", 10000, "05/02/2027", "REF-1", ""],
        # Fatima pays only part of her 5000 installment (by name variant).
        ["", "فاطمه الزهراء", 3000, "06/02/2027", "REF-3", ""],
    ])
    preview = ImportService(db).preview_pointage(path)
    categories = [r["category"] for r in preview["rows"]]
    assert categories == ["paid", "unknown", "duplicate", "partial"]
    assert preview["rows"][0]["customer_name"] == "أحمد بن يوسف"
    assert preview["rows"][3]["allocated_da"] == 3000
    # Fatima matched (partial), Ahmed matched: nobody left unpaid here
    # because both customers appear in the deduction file.
    assert preview["unpaid"] == []
    assert preview["summary"]["allocated_da"] == 13000


def test_pointage_unpaid_list_and_excess(tmp_path):
    db = _imported_db(tmp_path)
    path = deduction_file(tmp_path, [
        # Ahmed overpays: 25000 covers Jan+Feb (20000) + 5000 of March.
        ["111222333", "", 25000, "05/02/2027", "REF-9", ""],
    ])
    preview = ImportService(db).preview_pointage(path)
    row = preview["rows"][0]
    assert row["category"] == "partial"  # March installment only partial
    assert row["allocated_da"] == 25000 and row["excess_da"] == 0
    assert len(row["allocations"]) == 3
    # Fatima's 01/02/2027 installment is due by 05/02 and she has no
    # deduction: she is on the unpaid list.
    assert [u["customer_name"] for u in preview["unpaid"]] == [
        "فاطمة الزهراء"]
    assert preview["unpaid"][0]["due_da"] == 5000

    excess = deduction_file(tmp_path, [
        ["444555666", "", 99999, "05/02/2027", "REF-10", ""],
    ], name="excess.xlsx")
    preview = ImportService(db).preview_pointage(excess)
    row = preview["rows"][0]
    assert row["category"] == "partial"
    assert row["allocated_da"] == 20000  # 4 x 5000, rest is excess
    assert row["excess_da"] == 79999


def test_pointage_apply_posts_without_cash_session_and_never_twice(tmp_path):
    db = _imported_db(tmp_path)
    path = deduction_file(tmp_path, [
        ["111222333", "", 10000, "05/02/2027", "REF-1", ""],
        ["444555666", "", 20000, "05/02/2027", "REF-2", ""],
    ])
    service = ImportService(db)
    # No cash session is open: postal money does not need the drawer.
    result = service.apply_pointage(path)
    assert result["posted_payments"] == 5  # Ahmed 1 + Fatima 4 allocations
    assert result["posted_da"] == 30000
    with connect(db) as conn:
        payments = conn.execute(
            "SELECT * FROM payments ORDER BY id").fetchall()
        assert all(p["payment_method"] == "postal_deduction"
                   for p in payments)
        assert all(p["cash_session_id"] is None for p in payments)
        refs = {p["external_reference"] for p in payments}
        assert "REF-1" in refs
        fatima_contract = conn.execute(
            "SELECT status FROM contracts WHERE contract_number='OLD-002'"
        ).fetchone()[0]
        assert fatima_contract == "completed"
        paid = conn.execute(
            "SELECT COUNT(*) FROM installments WHERE status='paid'"
        ).fetchone()[0]
        assert paid == 5  # Ahmed 1 + Fatima 4
    # Postal money counts as collection, never as drawer cash.
    summary = FinanceService(db).summary("2027-02-01", "2027-02-28")
    assert summary["installment_collections_da"] == 30000
    assert summary["net_cash_movement_da"] == 0
    # Re-importing the same file posts nothing again.
    again = service.apply_pointage(path)
    assert again["posted_payments"] == 0
    assert again["duplicates"] == 2
    with connect(db) as conn:
        assert conn.execute(
            "SELECT COALESCE(SUM(amount_da),0) FROM payments"
        ).fetchone()[0] == 30000


def test_pointage_report_export(tmp_path):
    db = _imported_db(tmp_path)
    path = deduction_file(tmp_path, [
        ["111222333", "", 10000, "05/02/2027", "REF-1", ""],
        ["000111222", "@شخص مجهول", 7000, "05/02/2027", "REF-2", ""],
    ])
    service = ImportService(db)
    preview = service.preview_pointage(path)
    target = service.export_pointage_report(preview, tmp_path / "report.xlsx")
    workbook = load_workbook(target)
    assert workbook.sheetnames == ["من سدد", "من لم يسدد", "غير معروف",
                                   "مكرر"]
    assert workbook["من سدد"].max_row == 2
    assert workbook["من لم يسدد"].max_row == 2  # Fatima
    # Formula-injection safety on the unknown name.
    assert workbook["غير معروف"]["B2"].value.startswith("'@")


def test_imports_permission_owner_manager_only(tmp_path):
    db = setup_db(tmp_path)
    path = legacy_file(tmp_path)
    for role in ("cashier", "viewer"):
        actor = Actor(id=1, username=role, role=role)
        with pytest.raises(PermissionDenied):
            ImportService(db, actor=actor).preview_legacy(path)
        with pytest.raises(PermissionDenied):
            ImportService(db, actor=actor).apply_pointage(path)
    manager = Actor(id=2, username="manager", role="manager")
    assert ImportService(db, actor=manager).preview_legacy(
        path)["summary"]["ready"] == 2


def test_parsing_helpers():
    assert parse_amount("10 000 دج") == 10000
    assert parse_amount("10.000,00") == 10000
    assert parse_amount("10,000") == 10000
    assert parse_amount(7500.0) == 7500
    assert parse_date_value("05/02/2027").isoformat() == "2027-02-05"
    assert parse_date_value("2027-02-05").isoformat() == "2027-02-05"
    assert normalize_name("فاطمة الزهراء") == normalize_name("فاطمه الزهراء")
    assert normalize_name("إبراهيم") == normalize_name("ابراهيم")


def test_migration_v5_to_v6_preserves_data(tmp_path):
    db = tmp_path / "old.sqlite3"
    initialize_database(db, SCHEMA)
    customer = CustomerService(db).create("زبون قديم")
    with connect(db) as conn:
        conn.execute(
            """INSERT INTO contracts
               (contract_number, customer_id, contract_date, total_price_da,
                down_payment_da, financed_amount_da, installment_count,
                monthly_installment_da, status)
               VALUES ('OLD-9', ?, '2026-01-01', 20000, 0, 20000, 2,
                       10000, 'active')""", (customer.id,))
        contract_id = conn.execute(
            "SELECT id FROM contracts").fetchone()[0]
        conn.execute(
            """INSERT INTO installments
               (contract_id, installment_no, due_date, amount_due_da, status)
               VALUES (?, 1, '2026-02-01', 10000, 'pending')""",
            (contract_id,))
        installment_id = conn.execute(
            "SELECT id FROM installments").fetchone()[0]
        conn.commit()
    # Simulate a v5 database: drop v6 columns/indexes is hard, so instead
    # rebuild payments/contracts with the old CHECK and set user_version=5.
    import sqlite3
    raw = sqlite3.connect(db)
    raw.execute("PRAGMA foreign_keys=OFF")
    for table, body in (
        ("payments", """(id INTEGER PRIMARY KEY,
          contract_id INTEGER REFERENCES contracts(id),
          installment_id INTEGER REFERENCES installments(id),
          customer_id INTEGER NOT NULL REFERENCES customers(id),
          cash_session_id INTEGER REFERENCES cash_sessions(id),
          receipt_number TEXT NOT NULL UNIQUE,
          payment_date TEXT NOT NULL,
          amount_da INTEGER NOT NULL CHECK(amount_da <> 0),
          payment_method TEXT NOT NULL
            CHECK(payment_method IN ('cash','bank_transfer','cheque','other')),
          notes TEXT,
          reversal_of_id INTEGER REFERENCES payments(id),
          is_reversal INTEGER NOT NULL DEFAULT 0)"""),
        ("contracts", """(id INTEGER PRIMARY KEY,
          contract_number TEXT NOT NULL UNIQUE,
          customer_id INTEGER NOT NULL REFERENCES customers(id),
          contract_date TEXT NOT NULL,
          total_price_da INTEGER NOT NULL,
          down_payment_da INTEGER NOT NULL DEFAULT 0,
          down_payment_method TEXT NOT NULL DEFAULT 'cash'
            CHECK(down_payment_method IN
              ('cash','bank_transfer','cheque','other')),
          financed_amount_da INTEGER NOT NULL,
          installment_count INTEGER NOT NULL,
          monthly_installment_da INTEGER NOT NULL,
          status TEXT NOT NULL DEFAULT 'active', notes TEXT)"""),
    ):
        cols = [r[1] for r in raw.execute(f"PRAGMA table_info({table})")]
        raw.execute(f"CREATE TABLE {table}_old {body}")
        new_cols = [r[1] for r in raw.execute(
            f"PRAGMA table_info({table}_old)")]
        shared = ", ".join(c for c in new_cols if c in cols)
        raw.execute(f"INSERT INTO {table}_old ({shared}) "
                    f"SELECT {shared} FROM {table}")
        raw.execute(f"DROP TABLE {table}")
        raw.execute(f"ALTER TABLE {table}_old RENAME TO {table}")
    raw.execute("DROP INDEX IF EXISTS idx_customers_ccp_account")
    raw.execute("DROP INDEX IF EXISTS idx_payments_external_reference_unique")
    raw.execute("ALTER TABLE customers DROP COLUMN ccp_account")
    raw.execute("PRAGMA user_version=5")
    raw.commit()
    raw.close()

    initialize_database(db, SCHEMA)
    with connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
        assert conn.execute(
            "SELECT full_name FROM customers WHERE id=?",
            (customer.id,)).fetchone()[0] == "زبون قديم"
        assert conn.execute(
            "SELECT COUNT(*) FROM contracts").fetchone()[0] == 1
    # Postal deduction now accepted, without an open cash session.
    payment_id = PaymentService(db).collect(
        installment_id, 10000, payment_method="postal_deduction",
        payment_date="2026-02-03", external_reference="REF-OLD-1")
    assert payment_id > 0
    # Same external reference cannot be posted twice.
    with connect(db) as conn:
        conn.execute(
            """INSERT INTO installments
               (contract_id, installment_no, due_date, amount_due_da, status)
               VALUES (?, 2, '2026-03-01', 10000, 'pending')""",
            (contract_id,))
        second = conn.execute(
            "SELECT MAX(id) FROM installments").fetchone()[0]
        conn.commit()
    with pytest.raises(Exception):
        PaymentService(db).collect(
            second, 10000, payment_method="postal_deduction",
            payment_date="2026-03-03", external_reference="REF-OLD-1")
