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
    source = sqlite3.connect(source_path)
    target = sqlite3.connect(target_path)
    try:
        source.backup(target)
        target.commit()
    finally:
        target.close()
        source.close()
    return target_path


def restore_database(backup_path: str | Path, database_path: str | Path) -> None:
    """Restore a validated SQLite backup atomically through SQLite's backup API."""
    source_path = Path(backup_path)
    target_path = Path(database_path)
    if not source_path.is_file():
        raise FileNotFoundError("ملف النسخة الاحتياطية غير موجود.")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(source_path)
    target = sqlite3.connect(target_path)
    try:
        integrity = source.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise sqlite3.DatabaseError("ملف النسخة الاحتياطية تالف ولا يمكن استرجاعه.")
        source.backup(target)
        target.commit()
    finally:
        target.close()
        source.close()


def backup_application(database_path: str | Path, data_directory: str | Path, backup_path: str | Path) -> Path:
    """Archive a consistent SQLite backup together with private document scans."""
    import tempfile
    import zipfile
    data_root = Path(data_directory)
    target = Path(backup_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        db_copy = Path(temp) / "database.sqlite3"
        backup_database(database_path, db_copy)
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(db_copy, "database.sqlite3")
            documents = data_root / "documents"
            if documents.is_dir():
                for file_path in documents.rglob("*"):
                    if file_path.is_file():
                        archive.write(file_path, file_path.relative_to(data_root).as_posix())
    return target


def restore_application(backup_path: str | Path, database_path: str | Path, data_directory: str | Path) -> None:
    """Safely restore a verified app archive, including local customer documents."""
    import shutil
    import tempfile
    import zipfile
    archive_path = Path(backup_path)
    data_root = Path(data_directory)
    target_db = Path(database_path)
    if not archive_path.is_file():
        raise FileNotFoundError("ملف النسخة الاحتياطية غير موجود.")
    with tempfile.TemporaryDirectory() as temp:
        staging = Path(temp)
        with zipfile.ZipFile(archive_path, "r") as archive:
            for member in archive.infolist():
                name = Path(member.filename)
                if name.is_absolute() or ".." in name.parts or not (
                    member.filename == "database.sqlite3" or member.filename.startswith("documents/")
                ):
                    raise ValueError("يحتوي ملف النسخة الاحتياطية على مسار غير آمن.")
            if "database.sqlite3" not in archive.namelist():
                raise ValueError("ملف النسخة لا يحتوي على قاعدة البيانات.")
            archive.extractall(staging)
        db_copy = staging / "database.sqlite3"
        check = sqlite3.connect(db_copy)
        try:
            if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("قاعدة البيانات داخل النسخة الاحتياطية تالفة.")
        finally:
            check.close()
        docs_staged = staging / "documents"
        data_root.mkdir(parents=True, exist_ok=True)
        current_docs = data_root / "documents"
        old_docs = staging / "documents_previous"
        had_database = target_db.is_file()
        previous_db = staging / "database_previous.sqlite3"
        if had_database:
            backup_database(target_db, previous_db)
        if current_docs.exists():
            shutil.move(str(current_docs), str(old_docs))
        try:
            restore_database(db_copy, target_db)
            if docs_staged.exists():
                shutil.copytree(docs_staged, current_docs)
        except Exception:
            # Roll back both resources: a successful DB restore followed by a
            # failed documents copy must never leave a mixed application state.
            if current_docs.exists():
                shutil.rmtree(current_docs)
            if old_docs.exists():
                shutil.move(str(old_docs), str(current_docs))
            if had_database:
                restore_database(previous_db, target_db)
            else:
                for suffix in ("", "-wal", "-shm"):
                    candidate = Path(str(target_db) + suffix)
                    if candidate.exists():
                        candidate.unlink()
            raise
