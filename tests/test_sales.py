from pathlib import Path
import pytest
from daftar_aqsat.database.connection import initialize_database
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.cashbox import CashboxService
from daftar_aqsat.services.sales import SalesService,SalesValidationError


def setup(tmp_path):
    db=tmp_path/"pos.sqlite3"
    initialize_database(db,Path(__file__).parents[1]/"src"/"daftar_aqsat"/"database"/"schema.sql")
    customer=CustomerService(db).create("زبون نقدي")
    product=ProductService(db).create("مكيف",cash_price_da=80000,opening_quantity=5)
    cash=CashboxService(db); cash.open_session(10000)
    return db,customer,product,cash


def test_pos_sale_and_partial_return_update_stock_and_cash(tmp_path):
    db,customer,product,cash=setup(tmp_path)
    service=SalesService(db)
    sale=service.create_sale(customer.id,[{"product_id":product,"quantity":2,"unit_price_da":80000}])
    assert ProductService(db).list()[0]["quantity_on_hand"]==3
    item=service.sale_items(sale)[0]
    service.return_item(item["id"],1,"cash")
    assert ProductService(db).list()[0]["quantity_on_hand"]==4
    summary=cash.summary()
    assert summary["cash_in_da"]==160000
    assert summary["cash_refunds_da"]==80000
    assert summary["expected_balance_da"]==90000


def test_pos_cash_requires_open_drawer(tmp_path):
    db,customer,product,cash=setup(tmp_path)
    cash.close_session(10000)
    with pytest.raises(SalesValidationError):
        SalesService(db).create_sale(customer.id,[{"product_id":product,"quantity":1,"unit_price_da":80000}])
