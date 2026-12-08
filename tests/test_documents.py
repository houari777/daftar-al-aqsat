from pathlib import Path

import pytest

from daftar_aqsat.database.connection import initialize_database
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.documents import DocumentService, DocumentStorageError


def setup(tmp_path):
    db = tmp_path / "app.sqlite3"
    schema = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db, schema)
    customer = CustomerService(db).create("زبون تجريبي")
    return db, customer


def test_document_is_copied_into_local_customer_folder(tmp_path):
    db, customer = setup(tmp_path)
    source = tmp_path / "identity.pdf"
    source.write_bytes(b"%PDF-1.4 test fixture")
    service = DocumentService(db, tmp_path / "app-data")
    stored = service.add(customer.id, "national_id", source)
    saved = service.resolve(stored.relative_path)
    assert saved.is_file()
    assert saved.read_bytes() == source.read_bytes()
    assert service.list_for_customer(customer.id)[0]["id"] == stored.id


def test_reject_unsupported_document_extension(tmp_path):
    db, customer = setup(tmp_path)
    source = tmp_path / "notes.txt"
    source.write_text("not a scan", encoding="utf-8")
    service = DocumentService(db, tmp_path / "app-data")
    with pytest.raises(DocumentStorageError):
        service.add(customer.id, "national_id", source)


def test_prevent_path_traversal(tmp_path):
    db, _ = setup(tmp_path)
    service = DocumentService(db, tmp_path / "app-data")
    with pytest.raises(DocumentStorageError):
        service.resolve("../outside.pdf")
