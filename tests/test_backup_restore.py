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
    (docs/"id-scan.txt").write_text("private scan sample",encoding="utf-8")
    with connect(db) as conn: conn.execute("INSERT INTO suppliers(name) VALUES('Archived supplier')")
    backup_application(db,data,archive)
    (docs/"id-scan.txt").unlink()
    with connect(db) as conn: conn.execute("DELETE FROM suppliers")
    restore_application(archive,db,data)
    assert (docs/"id-scan.txt").read_text(encoding="utf-8")=="private scan sample"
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

    with connect(db) as conn:
        conn.execute("INSERT INTO suppliers(name) VALUES('Original supplier')")
    docs = data / "documents" / "customer_1"
    docs.mkdir(parents=True)
    (docs / "original.txt").write_text("original document", encoding="utf-8")

    backup_application(db, data, archive)

    # Make the archive contain a different DB and a document tree that will
    # fail while being copied after the DB has already been restored.
    replacement_db = tmp_path / "replacement.sqlite3"
    initialize_database(replacement_db, schema)
    with connect(replacement_db) as conn:
        conn.execute("INSERT INTO suppliers(name) VALUES('Replacement supplier')")
    replacement_data = tmp_path / "replacement_data"
    replacement_data.mkdir()
    replacement_docs = replacement_data / "documents" / "customer_2"
    replacement_docs.mkdir(parents=True)
    (replacement_docs / "replacement.txt").write_text("replacement document", encoding="utf-8")
    replacement_archive = tmp_path / "replacement.zip"
    backup_application(replacement_db, replacement_data, replacement_archive)

    original_copytree = shutil.copytree
    def failing_copytree(*args, **kwargs):
        raise OSError("simulated document copy failure")
    monkeypatch.setattr(shutil, "copytree", failing_copytree)

    with pytest.raises(OSError, match="simulated document copy failure"):
        restore_application(replacement_archive, db, data)

    monkeypatch.setattr(shutil, "copytree", original_copytree)
    with connect(db) as conn:
        names = [row[0] for row in conn.execute("SELECT name FROM suppliers")]
    assert names == ["Original supplier"]
    assert (docs / "original.txt").read_text(encoding="utf-8") == "original document"
    assert not (data / "documents" / "customer_2").exists()
