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
