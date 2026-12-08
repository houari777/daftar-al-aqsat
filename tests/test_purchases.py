from pathlib import Path
import pytest
from daftar_aqsat.database.connection import initialize_database
from daftar_aqsat.services.purchases import SupplierService, PurchaseService, PurchaseValidationError
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.cashbox import CashboxService


def setup(tmp_path):
    db=tmp_path/"suppliers.sqlite3"
    initialize_database(db,Path(__file__).parents[1]/"src"/"daftar_aqsat"/"database"/"schema.sql")
    supplier=SupplierService(db).create("مورد تجريبي")
    product=ProductService(db).create("تلفاز",purchase_price_da=50000,cash_price_da=60000,opening_quantity=1)
    return db,supplier,product


def test_purchase_updates_stock_and_creates_payable(tmp_path):
    db,supplier,product=setup(tmp_path)
    purchase=PurchaseService(db).create(supplier,[{"product_id":product,"quantity":2,"unit_cost_da":45000}])
    assert ProductService(db).list()[0]["quantity_on_hand"]==3
    invoice=PurchaseService(db).list()[0]
    assert invoice["id"]==purchase and invoice["total_da"]==90000 and invoice["balance_da"]==90000


def test_supplier_debt_partial_and_full_payment(tmp_path):
    db,supplier,product=setup(tmp_path)
    cash=CashboxService(db); cash.open_session(100000)
    service=PurchaseService(db)
    purchase=service.create(supplier,[{"product_id":product,"quantity":1,"unit_cost_da":40000}])
    service.pay(purchase,15000)
    assert service.list()[0]["balance_da"]==25000
    service.pay(purchase,25000)
    assert service.list()[0]["balance_da"]==0
    assert cash.summary()["supplier_payments_da"]==40000


def test_cash_supplier_payment_requires_open_drawer(tmp_path):
    db,supplier,product=setup(tmp_path)
    service=PurchaseService(db)
    purchase=service.create(supplier,[{"product_id":product,"quantity":1,"unit_cost_da":40000}])
    with pytest.raises(PurchaseValidationError):
        service.pay(purchase,1000,"cash")
