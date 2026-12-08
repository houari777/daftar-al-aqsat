from pathlib import Path

import pytest

from daftar_aqsat.database.connection import initialize_database
from daftar_aqsat.services.products import ProductService, ProductValidationError


def service_for(tmp_path):
    db = tmp_path / "products.sqlite3"
    schema = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db, schema)
    return ProductService(db)


def test_create_product_and_opening_stock_ledger(tmp_path):
    service = service_for(tmp_path)
    product_id = service.create("ثلاجة", "FR-01", "أجهزة كهرومنزلية", 70000, 85000, 95000, 4, 1)
    product = service.list("ثلاجة")[0]
    assert product["id"] == product_id
    assert product["quantity_on_hand"] == 4
    assert service.movements(product_id)[0]["quantity_change"] == 4


def test_stock_cannot_become_negative(tmp_path):
    service = service_for(tmp_path)
    product_id = service.create("تلفاز", opening_quantity=2)
    with pytest.raises(ProductValidationError):
        service.adjust_stock(product_id, -3, "sale")
    assert service.list()[0]["quantity_on_hand"] == 2


def test_stock_adjustment_updates_quantity_and_history(tmp_path):
    service = service_for(tmp_path)
    product_id = service.create("هاتف", opening_quantity=2)
    service.adjust_stock(product_id, 3, "purchase", notes="شراء جديد")
    service.adjust_stock(product_id, -1, "sale", notes="بيع نقدي")
    product = service.list()[0]
    assert product["quantity_on_hand"] == 4
    assert len(service.movements(product_id)) == 3


def test_duplicate_sku_is_rejected(tmp_path):
    service = service_for(tmp_path)
    service.create("منتج أول", sku="SKU-1")
    with pytest.raises(ProductValidationError):
        service.create("منتج ثان", sku="SKU-1")
