from pathlib import Path
import pytest

from daftar_aqsat.database.connection import initialize_database, connect
from daftar_aqsat.services.cashbox import CashboxService, CashboxError
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.contracts import ContractService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.payments import PaymentService


def make_db(tmp_path):
    db = tmp_path / "cash.sqlite3"
    schema = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db, schema)
    customer = CustomerService(db).create("زبون الصندوق")
    CashboxService(db).open_session(5000)
    product = ProductService(db).create("غسالة", installment_price_da=90000, opening_quantity=2)
    contract = ContractService(db).create(customer.id, product, 1, 10000, 2, "2026-02-01", "2026-01-01")
    installment = ContractService(db).installments(contract)[0]["id"]
    return db, installment


def test_cash_session_summary_and_close_difference(tmp_path):
    db, installment = make_db(tmp_path)
    cash = CashboxService(db)
    session_id = cash.current_session()["id"]
    PaymentService(db).collect(installment, 10000)
    cash.add_expense(1500, "نقل", "نقل سلعة")
    result = cash.close_session(23500)
    assert result["expected_balance_da"] == 23500
    assert result["difference_da"] == 0
    with connect(db) as conn:
        assert conn.execute("SELECT status FROM cash_sessions WHERE id=?", (session_id,)).fetchone()[0] == "closed"


def test_prevent_two_open_cash_sessions(tmp_path):
    db, _ = make_db(tmp_path)
    cash = CashboxService(db)
    with pytest.raises(CashboxError):
        cash.open_session(100)


def test_cash_expense_requires_open_session(tmp_path):
    db, _ = make_db(tmp_path)
    cash = CashboxService(db)
    cash.close_session(15000)
    with pytest.raises(CashboxError):
        cash.add_expense(500, "كهرباء")
