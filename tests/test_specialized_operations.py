"""Headless logic behind the specialised dialogs and dashboard chart.

The dialogs are thin: previews, caps and series come from the service
layer, so these tests exercise exactly what the UI displays/confirms.
"""
from datetime import date
from pathlib import Path

import pytest

from daftar_aqsat.core.permissions import Actor, PermissionDenied
from daftar_aqsat.database.connection import connect, initialize_database
from daftar_aqsat.services.cashbox import CashboxService
from daftar_aqsat.services.contracts import ContractService
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.dashboard import DashboardService, month_window
from daftar_aqsat.services.operations import (
    OperationsService, OperationValidationError,
)
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.purchases import PurchaseService, SupplierService
from daftar_aqsat.services.sales import SalesService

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


def test_dashboard_series_zero_filled_collections_vs_sales(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    ContractService(db).create(customer.id, product_id, 1, 10000, 3,
                               "2026-02-01", "2026-01-10")
    sale_id = SalesService(db).create_sale(
        customer.id,
        [{"product_id": product_id, "quantity": 2, "unit_price_da": 90000}],
        "cash")
    item_id = SalesService(db).sale_items(sale_id)[0]["id"]
    SalesService(db).return_item(item_id, 1, "cash")
    with connect(db) as conn:
        conn.execute(
            "UPDATE payments SET payment_date='2026-01-10'"
            " WHERE installment_id IS NULL")
        conn.execute("UPDATE cash_sales SET sale_date='2026-02-05' WHERE id=?",
                     (sale_id,))
        conn.execute(
            "UPDATE cash_sale_payments SET payment_date='2026-02-05'"
            " WHERE sale_id=?", (sale_id,))
        conn.execute(
            "UPDATE cash_sale_returns SET return_date='2026-02-20'"
            " WHERE sale_id=?", (sale_id,))
        conn.commit()
    service = DashboardService(db)
    as_of = date(2026, 3, 15)
    collections = service.monthly_series("collections", 3, as_of=as_of)
    assert [row["key"] for row in collections] == [
        "2026-01", "2026-02", "2026-03"]
    # January: contract down payment. February: cash-sale receipt.
    # March: explicit zero, not a compressed axis.
    assert [row["value_da"] for row in collections] == [10000, 180000, 0]
    sales = service.monthly_series("sales", 3, as_of=as_of)
    # January: contract total. February: cash sale minus its refund.
    assert [row["value_da"] for row in sales] == [100000, 90000, 0]
    assert collections[0]["label_with_year"] == "جانفي 2026"
    with pytest.raises(ValueError):
        service.monthly_series("profit", 3, as_of=as_of)
    with pytest.raises(ValueError):
        month_window(0)
    viewer = Actor(3, "viewer", "viewer")
    assert DashboardService(db, actor=viewer).monthly_series(
        "collections", 1, as_of=as_of)[0]["value_da"] == 0


def test_stock_count_draft_edit_details_cancel_and_approve(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    other_id = ProductService(db).create("غسالة", opening_quantity=2)
    ops = OperationsService(db)
    count_id = ops.create_stock_count({product_id: 4}, "جرد شهري")
    # Correct the counted quantity and add a product before approval;
    # the original expected snapshot (5) must be preserved.
    ops.update_stock_count_draft(count_id, {product_id: 3, other_id: 2},
                                 "بعد إعادة العد")
    details = ops.stock_count_details(count_id)
    assert details["notes"] == "بعد إعادة العد"
    assert details["differing_items"] == 1
    assert details["net_difference"] == -2
    fridge = next(i for i in details["items"]
                  if i["product_id"] == product_id)
    assert (fridge["expected_quantity"], fridge["counted_quantity"],
            fridge["difference_quantity"]) == (5, 3, -2)
    drafts = ops.stock_counts(status="draft")
    assert drafts[0]["id"] == count_id and drafts[0]["item_count"] == 2
    ops.approve_stock_count(count_id)
    assert ProductService(db).get(product_id)["quantity_on_hand"] == 3
    with pytest.raises(OperationValidationError):
        ops.update_stock_count_draft(count_id, {product_id: 3})
    with pytest.raises(OperationValidationError):
        ops.cancel_stock_count(count_id)
    abandoned = ops.create_stock_count({product_id: 3})
    ops.cancel_stock_count(abandoned)
    assert ops.stock_count_details(abandoned)["status"] == "cancelled"
    with pytest.raises(OperationValidationError):
        ops.approve_stock_count(abandoned)
    cashier = Actor(2, "cashier", "cashier")
    with pytest.raises(PermissionDenied):
        OperationsService(db, actor=cashier).create_stock_count({product_id: 1})


def test_prepay_and_reschedule_previews_match_execution(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    contract_id = ContractService(db).create(
        customer.id, product_id, 1, 10000, 3, "2026-02-01", "2026-01-01")
    ops = OperationsService(db)
    preview = ops.prepay_preview(contract_id, 45000)
    assert preview["balance_da"] == 90000
    assert [row["applied_da"] for row in preview["allocation"]] == [
        30000, 15000, 0]
    assert [row["remaining_after_da"] for row in preview["allocation"]] == [
        0, 15000, 30000]
    with pytest.raises(OperationValidationError):
        ops.prepay_preview(contract_id, 90001)
    schedule = ops.reschedule_preview(contract_id, 2, "2026-05-01")
    assert schedule["balance_da"] == 90000
    assert [(row["due_date"], row["amount_due_da"])
            for row in schedule["schedule"]] == [
                ("2026-05-01", 45000), ("2026-06-01", 45000)]
    # A partially paid installment blocks rescheduling, in preview too.
    ops.prepay_contract(contract_id, 10000)
    with pytest.raises(OperationValidationError):
        ops.reschedule_preview(contract_id, 2, "2026-05-01")
    viewer = Actor(3, "viewer", "viewer")
    with pytest.raises(PermissionDenied):
        OperationsService(db, actor=viewer).prepay_preview(contract_id)
    with pytest.raises(PermissionDenied):
        OperationsService(db, actor=viewer).reschedule_preview(
            contract_id, 2, "2026-05-01")


def test_exchange_preview_stock_direction_and_unknown_customer(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    replacement_id = ProductService(db).create(
        "ثلاجة أكبر", cash_price_da=120000, opening_quantity=2)
    ops = OperationsService(db)
    preview = ops.exchange_preview(
        customer.id, product_id, 1, 90000, replacement_id, 1, 120000)
    assert preview["price_difference_da"] == 30000
    assert preview["settlement_direction"] == "customer_pays"
    assert preview["stock_sufficient"]
    short = ops.exchange_preview(
        customer.id, product_id, 1, 90000, replacement_id, 3, 120000)
    assert not short["stock_sufficient"]
    # Same product both ways: returned units are available again.
    same = ops.exchange_preview(
        customer.id, product_id, 1, 90000, product_id, 6, 90000)
    assert same["replacement_available"] == 6
    assert same["stock_sufficient"]
    refund = ops.exchange_preview(
        customer.id, replacement_id, 1, 120000, product_id, 1, 90000)
    assert refund["settlement_direction"] == "shop_refunds"
    with pytest.raises(LookupError):
        ops.exchange_product(99999, product_id, 1, 90000,
                             replacement_id, 1, 120000)


def test_purchase_return_items_caps_and_duplicate_lines(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    supplier_id = SupplierService(db).create("مورد تجريبي")
    purchase_id = PurchaseService(db).create(
        supplier_id,
        [{"product_id": product_id, "quantity": 2, "unit_cost_da": 60000}],
        invoice_number="F-1", purchase_date="2026-01-01")
    ops = OperationsService(db)
    details = ops.purchase_return_items(purchase_id)
    item = details["items"][0]
    assert details["supplier_name"] == "مورد تجريبي"
    assert (item["quantity"], item["returned_quantity"],
            item["returnable_quantity"], item["max_returnable"]) == (2, 0, 2, 2)
    # Duplicate lines must be capped on their sum, not per line.
    with pytest.raises(OperationValidationError):
        ops.return_purchase(purchase_id, [
            {"purchase_item_id": item["purchase_item_id"], "quantity": 1},
            {"purchase_item_id": item["purchase_item_id"], "quantity": 2},
        ])
    assert ProductService(db).get(product_id)["quantity_on_hand"] == 7
    ops.return_purchase(purchase_id,
                        [{"purchase_item_id": item["purchase_item_id"],
                          "quantity": 1}])
    item = ops.purchase_return_items(purchase_id)["items"][0]
    assert (item["returned_quantity"], item["max_returnable"]) == (1, 1)


def test_maintenance_order_details_include_parts_and_total(tmp_path):
    db, customer, product_id = make_store(tmp_path)
    ops = OperationsService(db)
    order_id = ops.create_maintenance(
        customer.id, "لا يبرد", product_id=product_id,
        serial_number="SN-9", promised_at="2026-01-20")
    part_id = ProductService(db).create("ضاغط", opening_quantity=2)
    ops.add_maintenance_part(order_id, "ضاغط", 1, 20000,
                             product_id=part_id, deduct_stock=True)
    ops.update_maintenance(order_id, status="repairing",
                           labor_cost_da=5000, charged_da=10000)
    order = ops.maintenance_order(order_id)
    assert order["full_name"] == "زبون تجريبي"
    assert order["product_name"] == "ثلاجة"
    assert order["parts"][0]["product_name"] == "ضاغط"
    assert order["total_cost_da"] == 25000
    assert order["promised_at"] == "2026-01-20"
    with pytest.raises(LookupError):
        ops.maintenance_order(99999)
