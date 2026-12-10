from pathlib import Path
import pytest

from daftar_aqsat.database.connection import initialize_database, connect
from daftar_aqsat.services.cashbox import CashboxService
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.contracts import ContractService
from daftar_aqsat.services.finance import FinanceService, FinanceValidationError
from daftar_aqsat.services.payments import PaymentService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.purchases import PurchaseService, SupplierService
from daftar_aqsat.services.sales import SalesService


def setup_finance_db(tmp_path):
    db = tmp_path / "finance.sqlite3"
    schema = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db, schema)

    customer = CustomerService(db).create("زبون اختبار المالية")
    customer_id = customer.id
    cash = CashboxService(db)
    cash.open_session(10000)
    product_id = ProductService(db).create(
        "جهاز تجريبي", purchase_price_da=40000,
        cash_price_da=60000, installment_price_da=70000,
        opening_quantity=5,
    )

    contract_id = ContractService(db).create(
        customer_id, product_id, 1, 10000, 2,
        "2026-12-15", "2026-12-01",
    )
    with connect(db) as conn:
        conn.execute(
            "UPDATE payments SET payment_date='2026-12-02' WHERE contract_id=?",
            (contract_id,),
        )

    installment_id = ContractService(db).installments(contract_id)[0]["id"]
    payment_id = PaymentService(db).collect(installment_id, 5000)
    with connect(db) as conn:
        conn.execute(
            "UPDATE payments SET payment_date='2026-12-05' WHERE id=?",
            (payment_id,),
        )

    sale_id = SalesService(db).create_sale(
        customer_id, [{"product_id": product_id, "quantity": 1, "unit_price_da": 60000}]
    )
    with connect(db) as conn:
        conn.execute("UPDATE cash_sales SET sale_date='2026-12-03' WHERE id=?", (sale_id,))
        conn.execute(
            "UPDATE cash_sale_payments SET payment_date='2026-12-03' WHERE sale_id=?",
            (sale_id,),
        )
    item_id = SalesService(db).sale_items(sale_id)[0]["id"]
    return_id = SalesService(db).return_item(item_id, 1, "cash", "إرجاع للاختبار")
    with connect(db) as conn:
        conn.execute(
            "UPDATE cash_sale_returns SET return_date='2026-12-04' WHERE id=?",
            (return_id,),
        )

    supplier_id = SupplierService(db).create("مورد اختبار")
    purchase_id = PurchaseService(db).create(
        supplier_id, [{"product_id": product_id, "quantity": 1, "unit_cost_da": 40000}],
        paid_da=20000,
    )
    with connect(db) as conn:
        conn.execute(
            "UPDATE supplier_payments SET payment_date='2026-12-06' WHERE purchase_id=?",
            (purchase_id,),
        )

    expense_id = cash.add_expense(3000, "كهرباء", "فاتورة اختبار", "2026-12-07")
    return db, cash, expense_id


def test_finance_summary_separates_receivables_cashflow_and_profit(tmp_path):
    db, _, _ = setup_finance_db(tmp_path)
    report = FinanceService(db).summary("2026-12-01", "2026-12-10")

    assert report["installment_collections_da"] == 5000
    assert report["contract_down_payments_da"] == 10000
    assert report["pos_collections_da"] == 60000
    assert report["total_cash_receipts_da"] == 75000

    # All three cash receipts are counted once; supplier payments,
    # operating expenses and refunds are cash outflows.
    assert report["cash_in_da"] == 75000
    assert report["cash_out_da"] == 83000
    assert report["net_cash_movement_da"] == -8000

    # Supplier payment is not treated as an operating expense, and old
    # installment collections are not added to sales revenue a second time.
    assert report["sales_gross_da"] == 130000
    assert report["sales_returns_da"] == 60000
    assert report["sales_net_da"] == 70000
    assert report["cost_of_goods_da"] == 40000
    assert report["gross_profit_da"] == 30000
    assert report["net_profit_da"] == 27000


def test_finance_ledger_contains_distinct_movement_types(tmp_path):
    db, _, _ = setup_finance_db(tmp_path)
    rows = FinanceService(db).movements("2026-12-01", "2026-12-10")
    labels = {row["movement_type"] for row in rows}

    assert labels == {
        "مقدم عقد تقسيط", "تحصيل قسط سابق", "بيع نقدي",
        "مصروف", "تسديد مورد", "مرتجع بيع / استرداد",
    }
    old_installment = next(row for row in rows if row["movement_type"] == "تحصيل قسط سابق")
    assert old_installment["incoming_da"] == 5000
    assert old_installment["payment_method_label"] == "نقداً"


def test_finance_rejects_invalid_date_ranges(tmp_path):
    db, _, _ = setup_finance_db(tmp_path)
    service = FinanceService(db)
    with pytest.raises(FinanceValidationError):
        service.summary("2026-12-15", "2026-12-01")
    with pytest.raises(FinanceValidationError):
        service.movements("not-a-date", "2026-12-10")


def test_financial_excel_contains_summary_and_movements_sheets(tmp_path):
    from openpyxl import load_workbook

    db, _, _ = setup_finance_db(tmp_path)
    output = tmp_path / "financial-ledger.xlsx"
    FinanceService(db).export_excel(output, "2026-12-01", "2026-12-10")

    workbook = load_workbook(output, data_only=True)
    assert workbook.sheetnames == ["ملخص مالي", "الحركات المالية"]
    summary_values = [row[1].value for row in workbook["ملخص مالي"].iter_rows(min_row=2)]
    assert 75000 in summary_values
    assert 27000 in summary_values
    assert workbook["الحركات المالية"].max_row == 7
