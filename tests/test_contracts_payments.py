from pathlib import Path

import pytest

from daftar_aqsat.database.connection import initialize_database, connect
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.contracts import ContractService, ContractValidationError
from daftar_aqsat.services.payments import PaymentService, PaymentValidationError
from daftar_aqsat.services.cashbox import CashboxService


def setup_store(tmp_path):
    db = tmp_path / "store.sqlite3"
    schema = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db, schema)
    customer = CustomerService(db).create("زبون تجريبي")
    CashboxService(db).open_session(0)
    product_id = ProductService(db).create(
        "ثلاجة", installment_price_da=100000, opening_quantity=3
    )
    return db, customer, product_id


def test_contract_creates_exact_schedule_and_reserves_stock(tmp_path):
    db, customer, product_id = setup_store(tmp_path)
    contract_id = ContractService(db).create(
        customer.id, product_id, 1, 10000, 3, "2026-01-31", "2026-01-01"
    )
    installments = ContractService(db).installments(contract_id)
    assert [x["amount_due_da"] for x in installments] == [30000, 30000, 30000]
    assert [x["due_date"] for x in installments] == ["2026-01-31", "2026-02-28", "2026-03-31"]
    assert sum(x["amount_due_da"] for x in installments) == 90000
    assert ProductService(db).list()[0]["quantity_on_hand"] == 2


def test_payment_partial_then_full_updates_installment(tmp_path):
    db, customer, product_id = setup_store(tmp_path)
    contract_id = ContractService(db).create(customer.id, product_id, 1, 10000, 3, "2026-02-01", "2026-01-01")
    installment_id = ContractService(db).installments(contract_id)[0]["id"]
    payments = PaymentService(db)
    payments.collect(installment_id, 10000)
    assert ContractService(db).installments(contract_id)[0]["status"] == "partial"
    payments.collect(installment_id, 20000)
    assert ContractService(db).installments(contract_id)[0]["status"] == "paid"


def test_overpayment_is_rejected(tmp_path):
    db, customer, product_id = setup_store(tmp_path)
    contract_id = ContractService(db).create(customer.id, product_id, 1, 10000, 3, "2026-02-01", "2026-01-01")
    installment_id = ContractService(db).installments(contract_id)[0]["id"]
    with pytest.raises(PaymentValidationError):
        PaymentService(db).collect(installment_id, 30001)


def test_insufficient_stock_rolls_back_contract(tmp_path):
    db, customer, product_id = setup_store(tmp_path)
    with pytest.raises(ValueError):
        ContractService(db).create(customer.id, product_id, 9, 0, 3, "2026-02-01", "2026-01-01")
    with connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM contracts").fetchone()[0] == 0

def test_down_payment_is_recorded_as_a_receipt(tmp_path):
    db, customer, product_id = setup_store(tmp_path)
    contract_id = ContractService(db).create(
        customer.id, product_id, 1, 15000, 2, "2026-02-01", "2026-01-01"
    )
    receipts = PaymentService(db).list()
    assert len(receipts) == 1
    assert receipts[0]["contract_id"] == contract_id
    assert receipts[0]["amount_da"] == 15000
    assert receipts[0]["receipt_number"].startswith("REC-")


def test_contract_rejects_financed_amount_smaller_than_installment_count(tmp_path):
    db, customer, product_id = setup_store(tmp_path)
    # Total is 100000; a 99998 down payment leaves 2 DA for 3 installments,
    # which would previously create a zero-value installment.
    with pytest.raises(ContractValidationError, match="أقساط بقيمة صفر"):
        ContractService(db).create(
            customer.id, product_id, 1, 99998, 3, "2026-02-01", "2026-01-01"
        )
    with connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM contracts").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM installments").fetchone()[0] == 0
    assert ProductService(db).list()[0]["quantity_on_hand"] == 3


def test_contract_allows_one_dinar_per_installment(tmp_path):
    db, customer, product_id = setup_store(tmp_path)
    contract_id = ContractService(db).create(
        customer.id, product_id, 1, 99997, 3, "2026-02-01", "2026-01-01"
    )
    installments = ContractService(db).installments(contract_id)
    assert [x["amount_due_da"] for x in installments] == [1, 1, 1]
