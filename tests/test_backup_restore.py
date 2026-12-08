from pathlib import Path
import sqlite3
import pytest
from daftar_aqsat.database.connection import initialize_database, connect, backup_database, restore_database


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
