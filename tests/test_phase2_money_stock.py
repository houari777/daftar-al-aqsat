"""Phase 2: money/stock correctness, migration, numbering and local time."""
from datetime import date, timedelta
from pathlib import Path
import re
import sqlite3
import threading

import pytest
from openpyxl import load_workbook

from daftar_aqsat.core.local_time import local_today, parse_business_datetime
from daftar_aqsat.database.connection import connect, initialize_database
from daftar_aqsat.services.cashbox import CashboxError, CashboxService
from daftar_aqsat.services.contracts import ContractService, ContractValidationError
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.finance import FinanceService
from daftar_aqsat.services.payments import PaymentService, PaymentValidationError
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.purchases import (
    PurchaseService, PurchaseValidationError, SupplierService,
)
from daftar_aqsat.services.reports import ReportService
from daftar_aqsat.services.salaries import SalaryService
from daftar_aqsat.services.sales import SalesService, SalesValidationError

SCHEMA = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
TODAY = local_today()
PAST = (TODAY - timedelta(days=30)).isoformat()
FUTURE = (TODAY + timedelta(days=30)).isoformat()


def make_db(tmp_path, name="phase2.sqlite3"):
    db = tmp_path / name
    initialize_database(db, SCHEMA)
    return db


def make_store(tmp_path):
    db = make_db(tmp_path)
    customer = CustomerService(db).create("زبون المرحلة الثانية")
    product = ProductService(db).create(
        "جهاز", purchase_price_da=50000, cash_price_da=60000,
        installment_price_da=120000, opening_quantity=10)
    return db, customer, product


# ---------------------------------------------------------------- migration
def test_migration_upgrades_legacy_database(tmp_path):
    db = tmp_path / "legacy.sqlite3"
    legacy = SCHEMA.read_text(encoding="utf-8")
    # Recreate the pre-phase-2 shape: no new columns, no sequences table,
    # strict >0 return checks.
    legacy = "\n".join(
        line for line in legacy.splitlines()
        if "down_payment_method" not in line
        and "discount_approved" not in line
        and "discount_reason" not in line
        and "refund_override_reason" not in line)
    legacy = re.sub(
        r"-- Monotonic document numbering.*?;\n", "", legacy, flags=re.S)
    legacy = legacy.replace(
        "refund_amount_da INTEGER NOT NULL CHECK(refund_amount_da >= 0)",
        "refund_amount_da INTEGER NOT NULL CHECK(refund_amount_da > 0)")
    legacy = legacy.replace(
        "amount_da INTEGER NOT NULL CHECK(amount_da >= 0)\n);\nCREATE INDEX IF NOT EXISTS idx_cash_sales_date",
        "amount_da INTEGER NOT NULL CHECK(amount_da > 0)\n);\nCREATE INDEX IF NOT EXISTS idx_cash_sales_date")
    conn = sqlite3.connect(db)
    conn.executescript(legacy)
    conn.executescript(
        """
        INSERT INTO customers(id,customer_code,full_name) VALUES(1,'C-1','قديم');
        INSERT INTO products(id,name,purchase_price_da,cash_price_da,
          installment_price_da,quantity_on_hand) VALUES(1,'جهاز',50000,60000,120000,5);
        INSERT INTO suppliers(id,name) VALUES(1,'مورد قديم');
        INSERT INTO purchases(id,supplier_id,purchase_date,total_da,paid_da)
          VALUES(1,1,'2026-01-01',10000,10000);
        INSERT INTO supplier_payments(id,purchase_id,supplier_id,payment_date,
          amount_da,payment_method,receipt_number)
          VALUES(1,1,1,'2026-01-02',4000,'cash','SUP-20260102-000007');
        INSERT INTO contracts(id,contract_number,customer_id,contract_date,
          total_price_da,down_payment_da,financed_amount_da,installment_count,
          monthly_installment_da,status)
          VALUES(1,'CTR-202601-000003',1,'2026-01-01',120000,10000,110000,11,10000,'active');
        INSERT INTO payments(id,contract_id,customer_id,receipt_number,
          payment_date,amount_da,payment_method)
          VALUES(1,1,1,'REC-20260101-000005','2026-01-01',10000,'cash');
        INSERT INTO cash_sessions(id,opening_balance_da,status) VALUES(1,0,'open');
        INSERT INTO cash_sessions(id,opening_balance_da,status) VALUES(2,5000,'open');
        INSERT INTO cash_sales(id,sale_number,customer_id,total_da,status)
          VALUES(1,'POS-20260103-000004',1,5000,'paid');
        INSERT INTO cash_sale_items(id,sale_id,product_id,description,quantity,
          unit_price_da,unit_cost_da) VALUES(1,1,1,'جهاز',1,5000,4000);
        INSERT INTO cash_sale_payments(id,sale_id,customer_id,amount_da,
          payment_method,receipt_number)
          VALUES(1,1,1,5000,'cash','POSR-20260103-000002');
        INSERT INTO cash_sale_returns(id,sale_id,refund_amount_da,refund_method)
          VALUES(1,1,1000,'cash');
        INSERT INTO cash_sale_return_items(id,return_id,sale_item_id,quantity,amount_da)
          VALUES(1,1,1,1,1000);
        """)
    conn.commit()
    conn.close()

    initialize_database(db, SCHEMA)
    initialize_database(db, SCHEMA)  # idempotent

    with connect(db) as check:
        assert check.execute("PRAGMA user_version").fetchone()[0] == 5
        contract_cols = {r[1] for r in check.execute("PRAGMA table_info(contracts)")}
        sale_cols = {r[1] for r in check.execute("PRAGMA table_info(cash_sales)")}
        assert "down_payment_method" in contract_cols
        assert {"discount_approved", "discount_reason"} <= sale_cols
        # Duplicate open sessions repaired: newest stays open.
        open_ids = [r[0] for r in check.execute(
            "SELECT id FROM cash_sessions WHERE status='open'")]
        assert open_ids == [2]
        # paid_da cache repaired from the ledger (4000, not the stale 10000).
        assert check.execute(
            "SELECT paid_da FROM purchases WHERE id=1").fetchone()[0] == 4000
        # Sequences seeded beyond every issued number.
        seq = dict(check.execute(
            "SELECT name, next_value FROM document_sequences").fetchall())
        assert seq["contract"] > 3
        assert seq["payment_receipt"] > 5
        assert seq["supplier_payment_receipt"] > 7
        assert seq["cash_sale"] > 4
        assert seq["cash_sale_receipt"] > 2
        # Zero-amount return now allowed; audit triggers restored.
        check.execute(
            """INSERT INTO cash_sale_returns(sale_id,refund_amount_da,refund_method)
               VALUES(1,0,'cash')""")
        triggers = {r[0] for r in check.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'")}
        assert "audit_cash_sale_returns_insert" in triggers
        assert "sync_purchase_paid_insert" in triggers
        # The unique partial index now forbids a second open session.
        with pytest.raises(sqlite3.IntegrityError):
            check.execute(
                "INSERT INTO cash_sessions(opening_balance_da,status) VALUES(0,'open')")


# --------------------------------------------------------------- concurrency
def _run_concurrently(fn, count=2):
    results, errors = [], []

    def worker():
        try:
            results.append(fn())
        except Exception as exc:  # noqa: BLE001 - asserted by callers
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert all(not t.is_alive() for t in threads)
    return results, errors


def test_concurrent_cash_session_open_only_one_wins(tmp_path):
    db = make_db(tmp_path)
    results, errors = _run_concurrently(
        lambda: CashboxService(db).open_session(1000))
    assert len(results) == 1
    assert len(errors) == 1 and isinstance(errors[0], CashboxError)


def test_concurrent_collection_cannot_overpay_installment(tmp_path):
    db, customer, product = make_store(tmp_path)
    CashboxService(db).open_session(0)
    contract = ContractService(db).create(
        customer.id, product, 1, 0, 12, FUTURE, PAST)
    installment = ContractService(db).installments(contract)[0]
    results, errors = _run_concurrently(
        lambda: PaymentService(db).collect(installment["id"], 10000, "cash"))
    assert len(results) == 1
    assert len(errors) == 1 and isinstance(errors[0], PaymentValidationError)
    with connect(db) as check:
        total = check.execute(
            "SELECT COALESCE(SUM(amount_da),0) FROM payments WHERE installment_id=?",
            (installment["id"],)).fetchone()[0]
    assert total == 10000


def test_single_instance_lock(tmp_path):
    from daftar_aqsat.single_instance import SingleInstanceLock

    first = SingleInstanceLock(tmp_path)
    second = SingleInstanceLock(tmp_path)
    assert first.acquire()
    try:
        assert not second.acquire()
    finally:
        first.release()
    assert second.acquire()
    second.release()


# ----------------------------------------------------------------- numbering
def test_document_numbers_never_reused_after_deletion(tmp_path):
    db, customer, product = make_store(tmp_path)
    cash = CashboxService(db)
    cash.open_session(0)
    contract = ContractService(db).create(
        customer.id, product, 1, 10000, 11, FUTURE, PAST)
    payments = PaymentService(db)
    first_receipt = payments.list()[0]["receipt_number"]
    with connect(db) as conn:
        conn.execute("DELETE FROM payments WHERE receipt_number=?", (first_receipt,))
    installment = ContractService(db).installments(contract)[0]
    payments.collect(installment["id"], 5000, "cash")
    second_receipt = payments.list()[0]["receipt_number"]
    assert second_receipt != first_receipt
    assert int(second_receipt.rsplit("-", 1)[1]) > int(first_receipt.rsplit("-", 1)[1])


def test_supplier_receipts_unique_across_first_and_later_payments(tmp_path):
    db, _customer, product = make_store(tmp_path)
    supplier = SupplierService(db).create("مورد")
    CashboxService(db).open_session(100000)
    purchases = PurchaseService(db)
    purchase = purchases.create(
        supplier, [{"product_id": product, "quantity": 1, "unit_cost_da": 40000}],
        purchase_date=PAST, paid_da=10000)
    purchases.pay(purchase, 10000)
    purchases.pay(purchase, 10000)
    with connect(db) as check:
        receipts = [r[0] for r in check.execute(
            "SELECT receipt_number FROM supplier_payments ORDER BY id")]
    assert len(receipts) == len(set(receipts)) == 3
    suffixes = [int(r.rsplit("-", 1)[1]) for r in receipts]
    assert suffixes == sorted(suffixes)


# --------------------------------------------------------------- affordability
def test_assess_uses_latest_confirmed_and_active_contracts(tmp_path):
    db, customer, product = make_store(tmp_path)
    salaries = SalaryService(db)
    for month, net in [("2026-08", 90000), ("2026-09", 90000), ("2026-10", 90000)]:
        salaries.save_slip(customer.id, month, net, confirmed=True)
    # Newer but unconfirmed: must not displace a confirmed month.
    salaries.save_slip(customer.id, "2026-11", 300000, confirmed=False)
    ContractService(db).create(customer.id, product, 1, 0, 12, FUTURE, PAST)
    result = salaries.assess(customer.id, 5000)
    assert result.months_used == ("2026-10", "2026-09", "2026-08")
    assert result.average_net_salary_da == 90000
    # Active contract adds its 10,000 monthly installment.
    assert result.existing_commitments_da == 10000
    assert result.capacity_before_proposal_da == 20000
    # Remaining capacity is after the proposed installment.
    assert result.remaining_capacity_da == 15000


def test_salary_slip_and_commitment_saved_atomically(tmp_path):
    db, customer, _product = make_store(tmp_path)
    salaries = SalaryService(db)
    with pytest.raises(Exception):
        salaries.save_slip(customer.id, "2026-10", 90000, confirmed=True,
                           manual_commitment_da=-1)
    assert salaries.list_slips(customer.id) == []
    slip = salaries.save_slip(customer.id, "2026-10", 90000, confirmed=True,
                              manual_commitment_da=7000)
    with connect(db) as check:
        amount = check.execute(
            "SELECT amount_da FROM salary_deductions WHERE salary_slip_id=?",
            (slip,)).fetchone()[0]
    assert amount == 7000
    # Clearing the commitment in the same call removes it.
    salaries.save_slip(customer.id, "2026-10", 90000, confirmed=True,
                       manual_commitment_da=0)
    with connect(db) as check:
        count = check.execute(
            "SELECT COUNT(*) FROM salary_deductions WHERE salary_slip_id=?",
            (slip,)).fetchone()[0]
    assert count == 0


# --------------------------------------------------------------------- dates
def test_business_dates_are_bounded(tmp_path):
    db, customer, product = make_store(tmp_path)
    CashboxService(db).open_session(0)
    contracts = ContractService(db)
    with pytest.raises(ContractValidationError):
        contracts.create(customer.id, product, 1, 0, 12, FUTURE, FUTURE)
    with pytest.raises(ContractValidationError):
        contracts.create(customer.id, product, 1, 0, 12, "1999-01-01", "1998-12-01")
    contract = contracts.create(customer.id, product, 1, 0, 12, FUTURE, PAST)
    installment = contracts.installments(contract)[0]
    with pytest.raises(PaymentValidationError):
        PaymentService(db).collect(installment["id"], 1000, "cash", FUTURE)
    before_contract = (TODAY - timedelta(days=60)).isoformat()
    with pytest.raises(PaymentValidationError):
        PaymentService(db).collect(installment["id"], 1000, "cash", before_contract)
    supplier = SupplierService(db).create("مورد")
    with pytest.raises(PurchaseValidationError):
        PurchaseService(db).create(
            supplier, [{"product_id": product, "quantity": 1, "unit_cost_da": 1000}],
            purchase_date=FUTURE)
    with pytest.raises(CashboxError):
        CashboxService(db).add_expense(1000, "كهرباء", "", FUTURE)
    with pytest.raises(CashboxError):
        CashboxService(db).add_expense(1000, "كهرباء", "", "ليس-تاريخاً")


def test_local_time_is_africa_algiers():
    # 23:30 UTC is already the next day in Algiers (UTC+1).
    assert parse_business_datetime(
        "2026-01-01T23:30:00+00:00", "تاريخ") == "2026-01-02 00:30:00"


# ------------------------------------------------------------ down payment
def test_bank_down_payment_needs_no_drawer_and_skips_cashbox(tmp_path):
    db, customer, product = make_store(tmp_path)
    # No open cash session: a bank down payment still works.
    contract = ContractService(db).create(
        customer.id, product, 1, 20000, 10, FUTURE, PAST,
        down_payment_method="bank_transfer")
    with connect(db) as check:
        row = check.execute(
            "SELECT payment_method, cash_session_id FROM payments "
            "WHERE contract_id=?", (contract,)).fetchone()
        stored = check.execute(
            "SELECT down_payment_method FROM contracts WHERE id=?",
            (contract,)).fetchone()[0]
    assert row[0] == "bank_transfer" and row[1] is None
    assert stored == "bank_transfer"
    summary = FinanceService(db).summary(PAST, TODAY.isoformat())
    assert summary["contract_down_payments_da"] == 20000
    assert summary["cash_in_da"] == 0
    assert summary["noncash_in_da"] == 20000
    # Cash down payment without a drawer is still refused.
    with pytest.raises(ContractValidationError):
        ContractService(db).create(
            customer.id, product, 1, 10000, 11, FUTURE, PAST,
            down_payment_method="cash")


# ------------------------------------------------------------------ POS rules
def test_pos_discount_requires_documented_approval(tmp_path):
    db, customer, product = make_store(tmp_path)
    CashboxService(db).open_session(0)
    sales = SalesService(db)
    with pytest.raises(SalesValidationError):
        sales.create_sale(customer.id,
                          [{"product_id": product, "quantity": 1,
                            "unit_price_da": 0}])
    with pytest.raises(SalesValidationError):
        sales.create_sale(customer.id,
                          [{"product_id": product, "quantity": 1,
                            "unit_price_da": 40000}],
                          discount_approved=True, discount_reason="")
    sale = sales.create_sale(
        customer.id,
        [{"product_id": product, "quantity": 1, "unit_price_da": 0}],
        discount_approved=True, discount_reason="هدية مع عقد تقسيط")
    row = sales.list_sales()[0]
    assert row["id"] == sale and row["total_da"] == 0
    assert row["discount_approved"] == 1
    assert row["discount_reason"] == "هدية مع عقد تقسيط"
    assert ProductService(db).list()[0]["quantity_on_hand"] == 9
    # Returning the zero-price item restores stock with a zero refund.
    item = sales.sale_items(sale)[0]
    sales.return_item(item["id"], 1, "cash")
    assert ProductService(db).list()[0]["quantity_on_hand"] == 10


def test_return_method_must_match_original_or_be_documented(tmp_path):
    db, customer, product = make_store(tmp_path)
    sales = SalesService(db)
    sale = sales.create_sale(
        customer.id,
        [{"product_id": product, "quantity": 1, "unit_price_da": 60000}],
        payment_method="bank_transfer")
    item = sales.sale_items(sale)[0]
    cash = CashboxService(db)
    cash.open_session(100000)
    with pytest.raises(SalesValidationError):
        sales.return_item(item["id"], 1, "cash")
    with pytest.raises(SalesValidationError):
        sales.return_item(item["id"], 1, "cash",
                          refund_override_confirmed=True,
                          refund_override_reason="")
    return_id = sales.return_item(
        item["id"], 1, "cash", refund_override_confirmed=True,
        refund_override_reason="الزبون طلب نقداً ووافق المالك")
    with connect(db) as check:
        reason = check.execute(
            "SELECT refund_override_reason FROM cash_sale_returns WHERE id=?",
            (return_id,)).fetchone()[0]
    assert reason == "الزبون طلب نقداً ووافق المالك"
    assert cash.summary()["cash_refunds_da"] == 60000


# ------------------------------------------------------------ supplier ledger
def test_supplier_balance_comes_from_ledger_not_cache(tmp_path):
    db, _customer, product = make_store(tmp_path)
    supplier = SupplierService(db).create("مورد")
    CashboxService(db).open_session(100000)
    purchases = PurchaseService(db)
    purchase = purchases.create(
        supplier, [{"product_id": product, "quantity": 1, "unit_cost_da": 40000}],
        purchase_date=PAST, paid_da=15000)
    # Corrupt the cache directly; every reader must ignore it.
    with connect(db) as conn:
        conn.execute("UPDATE purchases SET paid_da=40000 WHERE id=?", (purchase,))
    assert purchases.list()[0]["balance_da"] == 25000
    assert SupplierService(db).list()[0]["balance_da"] == 25000
    output = tmp_path / "suppliers.xlsx"
    ReportService(db).supplier_balances(output)
    sheet = load_workbook(output, data_only=True).active
    assert sheet.cell(row=3, column=4).value == 15000  # paid from ledger
    assert sheet.cell(row=3, column=5).value == 25000  # balance
    # A direct ledger insert re-syncs the cache via trigger.
    with connect(db) as conn:
        conn.execute(
            """INSERT INTO supplier_payments(purchase_id,supplier_id,payment_date,
               amount_da,payment_method,receipt_number)
               VALUES(?,?,?,?,?,?)""",
            (purchase, supplier, PAST, 5000, "bank_transfer", "SUP-MANUAL-1"))
        cached = conn.execute(
            "SELECT paid_da FROM purchases WHERE id=?", (purchase,)).fetchone()[0]
    assert cached == 20000


# ------------------------------------------------------------- integrated flow
def test_contract_down_payment_collection_report_reconcile(tmp_path):
    db, customer, product = make_store(tmp_path)
    cash = CashboxService(db)
    cash.open_session(100000)
    contracts = ContractService(db)
    contract = contracts.create(
        customer.id, product, 1, 20000, 10, FUTURE, PAST,
        down_payment_method="bank_transfer")
    installment = contracts.installments(contract)[0]
    PaymentService(db).collect(installment["id"], 10000, "cash")
    summary = FinanceService(db).summary(PAST, TODAY.isoformat())
    assert summary["contract_down_payments_da"] == 20000
    assert summary["installment_collections_da"] == 10000
    assert summary["total_cash_receipts_da"] == 30000
    assert summary["cash_in_da"] == 10000
    assert summary["noncash_in_da"] == 20000
    assert cash.summary()["expected_balance_da"] == 110000
    assert contracts.list()[0]["paid_da"] == 30000
