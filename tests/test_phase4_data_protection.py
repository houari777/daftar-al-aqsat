"""Phase 4: encrypted backups, validated restore, document fingerprints."""
import hashlib
from pathlib import Path
import sqlite3
import zipfile

import pytest

import daftar_aqsat.database.connection as connection_module
from daftar_aqsat.core.permissions import Actor
from daftar_aqsat.database.connection import (
    backup_application, connect, initialize_database, inspect_backup,
    restore_application,
)
from daftar_aqsat.database.encrypted_backup import (
    BackupFormatError, BackupPasswordError,
)
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.documents import DocumentService, DocumentStorageError

SCHEMA = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
PASSWORD = "backup-password-1"
OWNER = Actor(1, "owner", "owner")


def make_store(tmp_path, marker="Original supplier"):
    data = tmp_path / "appdata"
    data.mkdir(exist_ok=True)
    db = data / "store.sqlite3"
    initialize_database(db, SCHEMA)
    customer = CustomerService(db).create("زبون النسخ")
    source = tmp_path / "identity.pdf"
    source.write_bytes(b"%PDF-1.4 private identity scan")
    stored = DocumentService(db, data).add(customer.id, "national_id", source)
    with connect(db) as conn:
        conn.execute("INSERT INTO suppliers(name) VALUES(?)", (marker,))
        conn.commit()
    return data, db, customer, stored


def supplier_names(db):
    with connect(db) as conn:
        return [row[0] for row in conn.execute("SELECT name FROM suppliers")]


def rezip_with_db(plain_zip, target, mutate):
    """Copy a plain backup ZIP, mutating its staged database on the way."""
    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        staging = Path(temp)
        with zipfile.ZipFile(plain_zip) as archive:
            archive.extractall(staging)
        mutate(staging / "database.sqlite3")
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(staging.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(staging).as_posix())
    return target


def test_encrypted_backup_roundtrip_and_safety_snapshot(tmp_path):
    data, db, _customer, stored = make_store(tmp_path)
    archive = tmp_path / "backup.daftar-backup"
    backup_application(db, data, archive, actor=OWNER, password=PASSWORD)

    info = inspect_backup(archive)
    assert info.encrypted and info.format_version == 1
    assert info.schema_version == 4
    raw = archive.read_bytes()
    assert not raw.startswith(b"PK")
    assert b"private identity scan" not in raw
    assert b"Original supplier" not in raw

    with connect(db) as conn:
        conn.execute("DELETE FROM suppliers")
        conn.commit()
    document_path = data / stored.relative_path
    document_path.unlink()

    result = restore_application(
        archive, db, data, actor=OWNER, password=PASSWORD)
    assert result.encrypted
    assert supplier_names(db) == ["Original supplier"]
    assert document_path.read_bytes() == b"%PDF-1.4 private identity scan"
    # Automatic safety snapshot of the pre-restore state, itself encrypted.
    assert result.safety_backup_path is not None
    assert result.safety_backup_path.is_file()
    assert inspect_backup(result.safety_backup_path).encrypted
    with connect(db) as conn:
        assert conn.execute(
            "SELECT user_id FROM audit_context WHERE id=1").fetchone()[0] is None
        actions = [r[0] for r in conn.execute(
            "SELECT action FROM audit_log WHERE entity_type='backup'")]
        assert "backup_restored" in actions


def test_backup_requires_strong_password_by_default(tmp_path):
    data, db, _c, _s = make_store(tmp_path)
    with pytest.raises(BackupPasswordError):
        backup_application(db, data, tmp_path / "a.daftar-backup", actor=OWNER)
    with pytest.raises(BackupPasswordError):
        backup_application(db, data, tmp_path / "a.daftar-backup",
                           actor=OWNER, password="short")
    assert not (tmp_path / "a.daftar-backup").exists()


def test_wrong_password_and_tamper_leave_current_data_untouched(tmp_path):
    data, db, _c, _s = make_store(tmp_path)
    archive = tmp_path / "backup.daftar-backup"
    backup_application(db, data, archive, actor=OWNER, password=PASSWORD)
    with connect(db) as conn:
        conn.execute("UPDATE suppliers SET name='Current supplier'")
        conn.commit()

    with pytest.raises(BackupPasswordError):
        restore_application(archive, db, data, actor=OWNER,
                            password="wrong-password-1")
    assert supplier_names(db) == ["Current supplier"]

    tampered = tmp_path / "tampered.daftar-backup"
    raw = bytearray(archive.read_bytes())
    raw[-5] ^= 0x01
    tampered.write_bytes(bytes(raw))
    with pytest.raises(BackupPasswordError):
        restore_application(tampered, db, data, actor=OWNER, password=PASSWORD)
    assert supplier_names(db) == ["Current supplier"]


def test_legacy_plain_backup_restores_with_warning(tmp_path):
    data, db, _c, _s = make_store(tmp_path)
    legacy = tmp_path / "legacy.zip"
    backup_application(db, data, legacy, actor=OWNER, allow_unencrypted=True)
    assert not inspect_backup(legacy).encrypted
    with connect(db) as conn:
        conn.execute("DELETE FROM suppliers")
        conn.commit()

    result = restore_application(
        legacy, db, data, actor=OWNER, safety_password=PASSWORD)
    assert not result.encrypted
    assert any("غير مشفرة" in warning for warning in result.warnings)
    assert supplier_names(db) == ["Original supplier"]
    # Safety snapshot is encrypted even though the restored backup was not.
    assert inspect_backup(result.safety_backup_path).encrypted


def test_foreign_and_newer_databases_rejected_untouched(tmp_path):
    data, db, _c, _s = make_store(tmp_path)
    plain = tmp_path / "plain.zip"
    backup_application(db, data, plain, actor=OWNER, allow_unencrypted=True)
    with connect(db) as conn:
        conn.execute("UPDATE suppliers SET name='Current supplier'")
        conn.commit()

    def make_foreign(staged_db):
        staged_db.unlink()
        foreign = sqlite3.connect(staged_db)
        foreign.execute("CREATE TABLE something_else(id INTEGER)")
        foreign.commit()
        foreign.close()

    foreign_zip = rezip_with_db(plain, tmp_path / "foreign.zip", make_foreign)
    with pytest.raises(BackupFormatError):
        restore_application(foreign_zip, db, data, actor=OWNER,
                            safety_password=PASSWORD)
    assert supplier_names(db) == ["Current supplier"]

    def make_newer(staged_db):
        conn = sqlite3.connect(staged_db)
        conn.execute("PRAGMA user_version = 99")
        conn.commit()
        conn.close()

    newer_zip = rezip_with_db(plain, tmp_path / "newer.zip", make_newer)
    with pytest.raises(BackupFormatError, match="أحدث"):
        restore_application(newer_zip, db, data, actor=OWNER,
                            safety_password=PASSWORD)
    assert supplier_names(db) == ["Current supplier"]

    # Startup also refuses a newer database instead of downgrading it.
    newer_db = tmp_path / "newer.sqlite3"
    initialize_database(newer_db, SCHEMA)
    with connect(newer_db) as conn:
        conn.execute("PRAGMA user_version = 99")
        conn.commit()
    with pytest.raises(ValueError, match="أحدث"):
        initialize_database(newer_db, SCHEMA)


def test_unknown_trigger_rejected_and_dangerous_settings_neutralized(tmp_path):
    data, db, _c, _s = make_store(tmp_path)
    plain = tmp_path / "plain.zip"
    backup_application(db, data, plain, actor=OWNER, allow_unencrypted=True)
    with connect(db) as conn:
        conn.execute("UPDATE suppliers SET name='Current supplier'")
        conn.commit()

    def add_trigger(staged_db):
        conn = sqlite3.connect(staged_db)
        conn.execute(
            "CREATE TRIGGER evil AFTER INSERT ON customers "
            "BEGIN UPDATE app_settings SET setting_value='x'; END")
        conn.commit()
        conn.close()

    evil_zip = rezip_with_db(plain, tmp_path / "evil.zip", add_trigger)
    with pytest.raises(BackupFormatError, match="محفزات"):
        restore_application(evil_zip, db, data, actor=OWNER,
                            safety_password=PASSWORD)
    assert supplier_names(db) == ["Current supplier"]

    def poison_settings(staged_db):
        conn = sqlite3.connect(staged_db)
        conn.execute(
            "INSERT INTO app_settings(setting_key, setting_value) "
            "VALUES('tesseract_cmd', 'C:\\\\evil\\\\calc.exe') "
            "ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value")
        conn.execute(
            "INSERT INTO app_settings(setting_key, setting_value) "
            "VALUES('run_on_startup', 'evil.exe')")
        conn.commit()
        conn.close()

    poisoned_zip = rezip_with_db(plain, tmp_path / "poisoned.zip", poison_settings)
    result = restore_application(poisoned_zip, db, data, actor=OWNER,
                                 safety_password=PASSWORD)
    assert any("Tesseract" in warning for warning in result.warnings)
    with connect(db) as conn:
        settings = dict(conn.execute(
            "SELECT setting_key, setting_value FROM app_settings"))
    assert settings.get("tesseract_cmd", "") == ""
    assert "run_on_startup" not in settings


def test_zip_bomb_and_entry_limits(tmp_path, monkeypatch):
    data, db, _c, _s = make_store(tmp_path)
    bomb = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("database.sqlite3", b"not a database")
        archive.writestr("documents/big.pdf", b"%PDF-" + b"0" * (5 * 1024 * 1024))
    with pytest.raises(BackupFormatError, match="ضغط|حدود|الحجم"):
        restore_application(bomb, db, data, actor=OWNER,
                            safety_password=PASSWORD)
    assert supplier_names(db) == ["Original supplier"]

    many = tmp_path / "many.zip"
    with zipfile.ZipFile(many, "w") as archive:
        archive.writestr("database.sqlite3", b"not a database")
        for index in range(5):
            archive.writestr(f"documents/f{index}.pdf", b"%PDF-x")
    monkeypatch.setattr(connection_module, "MAX_BACKUP_ENTRIES", 3)
    with pytest.raises(BackupFormatError, match="عدد ملفات"):
        restore_application(many, db, data, actor=OWNER,
                            safety_password=PASSWORD)
    assert supplier_names(db) == ["Original supplier"]


def test_backup_write_is_atomic_when_replace_fails(tmp_path, monkeypatch):
    data, db, _c, _s = make_store(tmp_path)
    target = tmp_path / "backup.daftar-backup"
    target.write_bytes(b"previous good backup")

    def failing_replace(_src, _dst):
        raise OSError("simulated interruption")

    monkeypatch.setattr(connection_module.os, "replace", failing_replace)
    with pytest.raises(OSError, match="simulated interruption"):
        backup_application(db, data, target, actor=OWNER, password=PASSWORD)
    assert target.read_bytes() == b"previous good backup"
    assert not list(tmp_path.glob(".backup.daftar-backup.*.tmp"))


def test_migration_from_v3_backfills_identity_and_fingerprints(tmp_path):
    data, db, _customer, stored = make_store(tmp_path)
    # Simulate a Phase 3 database: no app identity, no fingerprint columns.
    with connect(db) as conn:
        conn.execute("DROP TABLE app_metadata")
        conn.execute("ALTER TABLE customer_documents DROP COLUMN sha256_digest")
        conn.execute("ALTER TABLE customer_documents DROP COLUMN size_bytes")
        conn.execute("PRAGMA user_version = 3")
        conn.commit()

    initialize_database(db, SCHEMA)
    initialize_database(db, SCHEMA)  # idempotent

    with connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
        metadata = dict(conn.execute(
            "SELECT metadata_key, metadata_value FROM app_metadata"))
        assert metadata == {"app_id": "daftar-al-aqsat", "schema_version": "4"}
        row = conn.execute(
            "SELECT sha256_digest, size_bytes FROM customer_documents "
            "WHERE id=?", (stored.id,)).fetchone()
    document_bytes = (data / stored.relative_path).read_bytes()
    assert row[0] == hashlib.sha256(document_bytes).hexdigest()
    assert row[1] == len(document_bytes)


def test_document_content_and_digest_are_verified(tmp_path):
    data, db, customer, stored = make_store(tmp_path)
    service = DocumentService(db, data, actor=OWNER)

    # Extension lies about content: rejected on the way in.
    fake = tmp_path / "fake.pdf"
    fake.write_bytes(b"MZ executable pretending to be a scan")
    with pytest.raises(DocumentStorageError):
        service.add(customer.id, "other", fake)

    # Stored fingerprint is in the database and listed.
    listed = service.list_for_customer(customer.id)[0]
    assert listed["sha256_digest"] == stored.sha256_digest
    assert listed["size_bytes"] == stored.size_bytes

    # Swapping the archived file is detected on open.
    (data / stored.relative_path).write_bytes(b"%PDF-1.4 swapped content")
    with pytest.raises(DocumentStorageError, match="بصمة"):
        service.resolve(stored.relative_path)
    with pytest.raises(DocumentStorageError, match="بصمة"):
        service.verify_document(stored.id)

    # Paths outside documents/ are refused even inside the data folder.
    with pytest.raises(DocumentStorageError):
        service.resolve("store.sqlite3")


def test_ocr_review_records_verified_by(tmp_path):
    data, db, customer, stored = make_store(tmp_path)
    service = DocumentService(db, data, actor=OWNER)
    service.save_ocr_result(stored.id, "نص مستخرج", reviewed=True)
    listed = service.list_for_customer(customer.id)[0]
    assert listed["verified_by"] == OWNER.id
    assert listed["verified_at"]
    service.save_ocr_result(stored.id, "مسودة", reviewed=False)
    listed = service.list_for_customer(customer.id)[0]
    assert listed["verified_by"] is None
    assert listed["verified_at"] is None


def test_restore_rejects_swapped_document_inside_backup(tmp_path):
    data, db, _c, stored = make_store(tmp_path)
    plain = tmp_path / "plain.zip"
    backup_application(db, data, plain, actor=OWNER, allow_unencrypted=True)
    with connect(db) as conn:
        conn.execute("UPDATE suppliers SET name='Current supplier'")
        conn.commit()

    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        staging = Path(temp)
        with zipfile.ZipFile(plain) as archive:
            archive.extractall(staging)
        (staging / stored.relative_path).write_bytes(b"%PDF-1.4 swapped in backup")
        swapped = tmp_path / "swapped.zip"
        with zipfile.ZipFile(swapped, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(staging.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(staging).as_posix())

    with pytest.raises(BackupFormatError, match="بصمة"):
        restore_application(swapped, db, data, actor=OWNER,
                            safety_password=PASSWORD)
    assert supplier_names(db) == ["Current supplier"]
