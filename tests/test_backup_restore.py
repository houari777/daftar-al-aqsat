from pathlib import Path
import sqlite3
import pytest
from daftar_aqsat.database.connection import initialize_database, connect, backup_database, restore_database, backup_application, restore_application


def test_backup_and_restore_roundtrip(tmp_path):
    schema=Path(__file__).parents[1]/"src"/"daftar_aqsat"/"database"/"schema.sql"
    db=tmp_path/"main.sqlite3"; backup=tmp_path/"backup.sqlite3"
    initialize_database(db,schema)
    with connect(db) as conn:
        conn.execute("INSERT INTO suppliers(name) VALUES('Backup supplier')")
    backup_database(db,backup)
    with connect(db) as conn:
        conn.execute("DELETE FROM suppliers")
    restore_database(backup,db)
    with connect(db) as conn:
        assert conn.execute("SELECT name FROM suppliers").fetchone()[0]=="Backup supplier"


def test_restore_rejects_corrupt_file(tmp_path):
    db=tmp_path/"main.sqlite3"; bad=tmp_path/"bad.sqlite3"
    db.write_bytes(b"not a database"); bad.write_bytes(b"corrupt")
    with pytest.raises(sqlite3.DatabaseError):
        restore_database(bad,db)


def test_application_backup_restores_documents_and_database(tmp_path):
    data=tmp_path/"appdata"; data.mkdir()
    db=data/"store.sqlite3"; archive=tmp_path/"full-backup.zip"
    schema=Path(__file__).parents[1]/"src"/"daftar_aqsat"/"database"/"schema.sql"
    initialize_database(db,schema)
    docs=data/"documents"/"customer_00000001"; docs.mkdir(parents=True)
    (docs/"id-scan.pdf").write_bytes(b"%PDF-1.4 private scan sample")
    with connect(db) as conn:
        conn.execute("INSERT INTO suppliers(name) VALUES('Archived supplier')")
        conn.execute("INSERT INTO customers(id,customer_code,full_name) VALUES(1,'C-1','زبون')")
        conn.execute(
            "INSERT INTO customer_documents(customer_id,document_type,relative_path,original_name) "
            "VALUES(1,'national_id','documents/customer_00000001/id-scan.pdf','id-scan.pdf')")
    backup_application(db,data,archive,password="backup-password-1")
    (docs/"id-scan.pdf").unlink()
    with connect(db) as conn: conn.execute("DELETE FROM suppliers")
    restore_application(archive,db,data,password="backup-password-1")
    assert (docs/"id-scan.pdf").read_bytes()==b"%PDF-1.4 private scan sample"
    with connect(db) as conn:
        assert conn.execute("SELECT name FROM suppliers").fetchone()[0]=="Archived supplier"


def test_application_restore_rejects_unsafe_archive(tmp_path):
    import zipfile
    archive=tmp_path/"unsafe.zip"
    with zipfile.ZipFile(archive,"w") as z:
        z.writestr("database.sqlite3","not a database")
        z.writestr("../outside.txt","unsafe")
    with pytest.raises(ValueError):
        restore_application(archive,tmp_path/"app.sqlite3",tmp_path/"data")



def test_application_restore_rolls_back_database_when_document_copy_fails(tmp_path, monkeypatch):
    import shutil
    import daftar_aqsat.database.connection as connection_module

    data = tmp_path / "appdata"
    data.mkdir()
    db = data / "store.sqlite3"
    archive = tmp_path / "full-backup.zip"
    schema = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db, schema)

    docs = data / "documents" / "customer_1"
    docs.mkdir(parents=True)
    (docs / "original.pdf").write_bytes(b"%PDF-1.4 original document")
    with connect(db) as conn:
        conn.execute("INSERT INTO suppliers(name) VALUES('Original supplier')")
        conn.execute("INSERT INTO customers(id,customer_code,full_name) VALUES(1,'C-1','زبون')")
        conn.execute(
            "INSERT INTO customer_documents(customer_id,document_type,relative_path,original_name) "
            "VALUES(1,'national_id','documents/customer_1/original.pdf','original.pdf')")

    backup_application(db, data, archive, password="backup-password-1")

    # Make the archive contain a different DB and a document tree that will
    # fail while being copied after the DB has already been restored.
    replacement_db = tmp_path / "replacement.sqlite3"
    initialize_database(replacement_db, schema)
    replacement_data = tmp_path / "replacement_data"
    replacement_data.mkdir()
    replacement_docs = replacement_data / "documents" / "customer_2"
    replacement_docs.mkdir(parents=True)
    (replacement_docs / "replacement.pdf").write_bytes(b"%PDF-1.4 replacement document")
    with connect(replacement_db) as conn:
        conn.execute("INSERT INTO suppliers(name) VALUES('Replacement supplier')")
        conn.execute("INSERT INTO customers(id,customer_code,full_name) VALUES(1,'C-1','زبون')")
        conn.execute(
            "INSERT INTO customer_documents(customer_id,document_type,relative_path,original_name) "
            "VALUES(1,'national_id','documents/customer_2/replacement.pdf','replacement.pdf')")
    replacement_archive = tmp_path / "replacement.zip"
    backup_application(replacement_db, replacement_data, replacement_archive,
                       password="backup-password-1")

    original_copytree = shutil.copytree
    def failing_copytree(*args, **kwargs):
        raise OSError("simulated document copy failure")
    monkeypatch.setattr(shutil, "copytree", failing_copytree)

    with pytest.raises(OSError, match="simulated document copy failure"):
        restore_application(replacement_archive, db, data, password="backup-password-1")

    monkeypatch.setattr(shutil, "copytree", original_copytree)
    with connect(db) as conn:
        names = [row[0] for row in conn.execute("SELECT name FROM suppliers")]
    assert names == ["Original supplier"]
    assert (docs / "original.pdf").read_bytes() == b"%PDF-1.4 original document"
    assert not (data / "documents" / "customer_2").exists()
