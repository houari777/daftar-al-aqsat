import pytest

from daftar_aqsat.database.connection import initialize_database
from daftar_aqsat.services.customers import (
    CustomerService, CustomerValidationError, DuplicateNationalIdError,
)


def make_service(tmp_path):
    db_path = tmp_path / "test.sqlite3"
    schema = __import__("pathlib").Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db_path, schema)
    return CustomerService(db_path)


def test_create_and_search_customer(tmp_path):
    service = make_service(tmp_path)
    customer = service.create("محمد بن أحمد", "123456789", "0550123456", "بشار")
    assert customer.customer_code == "CUS-000001"
    assert service.get(customer.id).full_name == "محمد بن أحمد"
    assert [item.id for item in service.list("123456789")] == [customer.id]


def test_duplicate_national_id_is_rejected(tmp_path):
    service = make_service(tmp_path)
    service.create("محمد بن أحمد", "123456789")
    with pytest.raises(DuplicateNationalIdError):
        service.create("أحمد علي", "123456789")


def test_invalid_name_is_rejected(tmp_path):
    service = make_service(tmp_path)
    with pytest.raises(CustomerValidationError):
        service.create("أ")


def test_update_customer(tmp_path):
    service = make_service(tmp_path)
    customer = service.create("محمد بن أحمد")
    updated = service.update(customer.id, "محمد أحمد", phone="0550112233")
    assert updated.full_name == "محمد أحمد"
    assert updated.phone == "0550112233"


def test_delete_missing_customer(tmp_path):
    service = make_service(tmp_path)
    with pytest.raises(LookupError):
        service.delete(999)
