"""SQLite setup for the single-computer desktop application."""
from pathlib import Path
import sqlite3


def connect(database_path: str | Path) -> sqlite3.Connection:
    path = Path(database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def initialize_database(database_path: str | Path, schema_path: str | Path) -> None:
    schema = Path(schema_path).read_text(encoding="utf-8")
    with connect(database_path) as connection:
        connection.executescript(schema)


def backup_database(database_path: str | Path, backup_path: str | Path) -> Path:
    """Create a consistent SQLite backup using SQLite's online backup API."""
    source_path = Path(database_path)
    target_path = Path(backup_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(source_path) as source:
        with sqlite3.connect(target_path) as target:
            source.backup(target)
    return target_path


def restore_database(backup_path: str | Path, database_path: str | Path) -> None:
    """Restore a validated SQLite backup atomically through SQLite's backup API."""
    source_path = Path(backup_path)
    target_path = Path(database_path)
    if not source_path.is_file():
        raise FileNotFoundError("ملف النسخة الاحتياطية غير موجود.")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(source_path) as source:
        integrity = source.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise sqlite3.DatabaseError("ملف النسخة الاحتياطية تالف ولا يمكن استرجاعه.")
        with sqlite3.connect(target_path) as target:
            source.backup(target)
