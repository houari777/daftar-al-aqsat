from pathlib import Path
import sqlite3

import pytest

from daftar_aqsat.core.affordability import Commitment, SalaryMonth, assess_affordability
from daftar_aqsat.core.permissions import Actor, PermissionDenied, can
from daftar_aqsat.database.connection import connect, initialize_database
from daftar_aqsat.services.cashbox import CashboxService
from daftar_aqsat.services.contracts import ContractService
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.operations import OperationsService, OperationValidationError
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.purchases import PurchaseService, SupplierService
from daftar_aqsat.services.reports import ReportService
from daftar_aqsat.services.scanner import ScannerService, ScannerUnavailableError
from daftar_aqsat.services.settings import SettingsService

SCHEMA = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"


def make_store(tmp_path):
    db = tmp_path / "store.sqlite3"
    initialize_database(db, SCHEMA)
    CashboxService(db).open_session(0)
    customer = CustomerService(db).create(
        "زبون تجريبي", national_id="1234567890", phone="0550000000")
    product_id = ProductService(db).create(
        "ثلاجة", category="كهرومنزلي", purchase_price_da=60000,
        cash_price_da=90000, installment_price_da=100000,
        opening_quantity=5, reorder_level=1)
    return db, customer, product_id


def test_affordability_one_third_ratio_and_three_way_assessment():
    months = [SalaryMonth(f"2026-0{i}", 90000) for i in (1, 2, 3)]
    ok = assess_affordability(months, [Commitment("قرض", 5000)], 10000)
    assert ok.one_third_limit_da == 30000
    assert ok.remaining_capacity_da == 15000
    assert ok.debt_ratio_percent == pytest.approx(16.67)
    assert ok.assessment == "suitable"
    review = assess_affordability(months, [Commitment("قرض", 20000)], 7000)
    assert review.assessment == "review"
    over = assess_affordability(months, [Commitment("قرض", 25000)], 10000)
    assert over.assessment == "exceeds_capacity"
    assert over.exceeds_one_third


def test_references_duplicates_missing_docs_classification_statement(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    ops = OperationsService(db)
    ops.add_reference(customer.id, "أخ الزبون", "أخ", "0660000000")
    assert ops.references(customer.id)[0]["relationship"] == "أخ"
    assert ops.possible_duplicates(phone="0550000000")[0]["id"] == customer.id
    missing = {m["document_type"] for m in ops.missing_documents(customer.id)}
    assert missing == {"national_id", "residence_certificate",
                       "crossed_cheque", "salary_slip"}
    contract_id = ContractService(db).create(
        customer.id, product_id, 1, 10000, 3, "2026-02-01", "2026-01-01")
    assert ops.customer_classification(customer.id, as_of="2026-01-15")["classification"] == "regular"
    assert ops.customer_classification(customer.id, as_of="2026-03-01")["classification"] == "late"
    statement = ops.customer_statement(customer.id)
    assert statement["total_contracts_da"] == 100000
    assert statement["total_paid_da"] == 10000
    assert statement["balance_da"] == 90000
    assert statement["contracts"][0]["id"] == contract_id


def test_categories_serials_and_stock_count(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    ops = OperationsService(db)
    category_id = ops.ensure_category("كهرومنزلي")
    assert ops.categories()[0]["id"] == category_id
    ops.register_serial(product_id, "SN-001")
    with pytest.raises(OperationValidationError):
        ops.register_serial(product_id, "SN-001")
    assert ops.serials(product_id)[0]["serial_number"] == "SN-001"
    count_id = ops.create_stock_count({product_id: 4}, "جرد شهري")
    ops.approve_stock_count(count_id)
    assert ProductService(db).get(product_id)["quantity_on_hand"] == 4
    assert ProductService(db).movements(product_id)[0]["reference_type"] == "stock_count"
    with pytest.raises(OperationValidationError):
        ops.approve_stock_count(count_id)


def test_prepay_and_documented_reschedule(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    contract_id = ContractService(db).create(
        customer.id, product_id, 1, 10000, 3, "2026-02-01", "2026-01-01")
    ops = OperationsService(db)
    payment_ids = ops.prepay_contract(contract_id, 45000)
    assert len(payment_ids) == 2  # 30000 first + 15000 of second
    installments = ContractService(db).installments(contract_id)
    assert installments[0]["status"] == "paid"
    assert installments[1]["status"] == "partial"
    with pytest.raises(OperationValidationError):
        ops.reschedule_contract(contract_id, 2, "2026-05-01", "طلب الزبون")
    ops.prepay_contract(contract_id, 15000)
    ops.reschedule_contract(contract_id, 2, "2026-05-01", "تخفيف القسط الشهري")
    rows = [r for r in ContractService(db).installments(contract_id)
            if r["status"] == "pending"]
    assert [r["amount_due_da"] for r in rows] == [15000, 15000]
    with connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM contract_reschedules").fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE action='contract_rescheduled'"
        ).fetchone()[0] == 1


def test_exchange_settles_price_difference_and_stock(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    replacement_id = ProductService(db).create(
        "ثلاجة أكبر", cash_price_da=120000, opening_quantity=2)
    ops = OperationsService(db)
    exchange_id = ops.exchange_product(
        customer.id, product_id, 1, 90000, replacement_id, 1, 120000)
    assert ProductService(db).get(product_id)["quantity_on_hand"] == 6
    assert ProductService(db).get(replacement_id)["quantity_on_hand"] == 1
    with connect(db) as conn:
        row = conn.execute("SELECT price_difference_da FROM product_exchanges WHERE id=?",
                           (exchange_id,)).fetchone()
        payment = conn.execute(
            "SELECT amount_da FROM payments WHERE notes LIKE 'تسوية فرق سعر%'").fetchone()
    assert row[0] == 30000
    assert payment[0] == 30000


def test_purchase_return_and_supplier_statement(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    supplier_id = SupplierService(db).create("مورد تجريبي")
    purchase_id = PurchaseService(db).create(
        supplier_id, [{"product_id": product_id, "quantity": 2, "unit_cost_da": 60000}],
        invoice_number="F-1", purchase_date="2026-01-01")
    with connect(db) as conn:
        item_id = conn.execute(
            "SELECT id FROM purchase_items WHERE purchase_id=?", (purchase_id,)).fetchone()[0]
    ops = OperationsService(db)
    ops.return_purchase(purchase_id, [{"purchase_item_id": item_id, "quantity": 1}])
    statement = ops.supplier_statement(supplier_id)
    assert statement["total_purchases_da"] == 120000
    assert statement["total_returns_da"] == 60000
    assert statement["balance_da"] == 60000
    assert ProductService(db).get(product_id)["quantity_on_hand"] == 6
    with pytest.raises(OperationValidationError):
        ops.return_purchase(purchase_id, [{"purchase_item_id": item_id, "quantity": 2}])


def test_maintenance_parts_and_warranty_alert(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    contract_id = ContractService(db).create(
        customer.id, product_id, 1, 10000, 3, "2026-02-01", "2026-01-01")
    with connect(db) as conn:
        item_id = conn.execute(
            "SELECT id FROM contract_items WHERE contract_id=?", (contract_id,)).fetchone()[0]
    from daftar_aqsat.services.warranties import WarrantyService
    from daftar_aqsat.core.local_time import local_today
    from datetime import timedelta
    warranty_id = WarrantyService(db).create(
        item_id, local_today().isoformat(),
        (local_today() + timedelta(days=10)).isoformat(), "المحل")
    ops = OperationsService(db)
    assert ops.warranty_alerts(30)[0]["id"] == warranty_id
    order_id = ops.create_maintenance(
        customer.id, "لا يبرد", warranty_id=warranty_id, product_id=product_id,
        serial_number="SN-9", covered_by_warranty=True)
    part_product = ProductService(db).create("ضاغط", opening_quantity=2)
    ops.add_maintenance_part(order_id, "ضاغط", 1, 20000,
                             product_id=part_product, deduct_stock=True)
    ops.update_maintenance(order_id, status="ready", labor_cost_da=5000, charged_da=0)
    order = ops.maintenance_orders(status="ready")[0]
    assert order["parts_cost_da"] == 20000
    assert order["labor_cost_da"] == 5000
    assert ProductService(db).get(part_product)["quantity_on_hand"] == 1


def test_filtered_reports_excel_pdf_and_settings(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    ContractService(db).create(customer.id, product_id, 1, 10000, 3,
                               "2026-02-01", "2026-01-01")
    reports = ReportService(db)
    headers, rows = reports.dataset(
        "collections", start_date="2026-01-01", end_date="2026-12-31",
        customer_id=customer.id)
    assert headers[0] == "الوصل" and len(rows) == 1
    excel = reports.export_filtered_excel(tmp_path / "r.xlsx", "customer_debts",
                                          customer_id=customer.id)
    pdf = reports.export_filtered_pdf(tmp_path / "r.pdf", "stock", product_id=product_id)
    assert excel.stat().st_size > 0 and pdf.read_bytes()[:4] == b"%PDF"
    settings = SettingsService(db)
    settings.set_many({"shop_name": "محل النور", "receipt_paper": "80mm",
                       "warranty_alert_days": "45"})
    assert settings.all()["currency"] == "DZD"
    assert settings.all()["receipt_paper"] == "80mm"
    with pytest.raises(ValueError):
        settings.set_many({"unknown_key": "x"})
    with pytest.raises(ValueError):
        settings.set_many({"currency": "EUR"})


def test_granular_permissions_and_scanner_unavailable(tmp_path):
    cashier = Actor(2, "cashier", "cashier")
    viewer = Actor(3, "viewer", "viewer")
    assert can(cashier, "payments.print") and can(cashier, "exchanges.create")
    assert not can(cashier, "products.delete")
    assert can(viewer, "maintenance.view") and not can(viewer, "reports.print")
    db, customer, product_id = make_store(tmp_path)
    with pytest.raises(PermissionDenied):
        OperationsService(db, actor=viewer).add_reference(customer.id, "مرجع")
    status = ScannerService().discover()
    assert "available" in status and status["message"]
    if not status["available"]:
        with pytest.raises(ScannerUnavailableError):
            ScannerService().scan_to_file(tmp_path / "scan.png")
    folder = tmp_path / "scans"
    folder.mkdir()
    (folder / "bad.png").write_bytes(b"not an image")
    assert ScannerService().import_from_folder(folder) == []


def test_schema_v5_migration_from_v4_preserves_data(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    with connect(db) as conn:
        conn.execute("PRAGMA user_version = 4")
        conn.commit()
    initialize_database(db, SCHEMA)
    with connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 5
        assert conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 1
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"customer_references", "product_serials", "maintenance_orders"} <= tables
    assert CustomerService(db).get(customer.id).full_name == "زبون تجريبي"
