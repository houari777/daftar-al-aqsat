"""SQLite setup for the single-computer desktop application."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import tempfile
from typing import Iterator

from daftar_aqsat.core.document_format import validate_document_file
from daftar_aqsat.core.local_time import local_now_str
from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.database.encrypted_backup import (
    ENCRYPTED_EXTENSION, MAGIC, MIN_PASSWORD_LENGTH, BackupFormatError,
    BackupInfo, BackupPasswordError, atomic_replace, decrypt_stream,
    encrypt_stream, inspect_stream,
)

SCHEMA_VERSION = 6

# Document-number sequences: name -> (table, number column).  Seeded during
# migration from the largest numeric suffix already issued so an upgraded
# database never reissues a number, even after rows are deleted.
_DOCUMENT_SEQUENCES = {
    "contract": ("contracts", "contract_number"),
    "payment_receipt": ("payments", "receipt_number"),
    "cash_sale": ("cash_sales", "sale_number"),
    "cash_sale_receipt": ("cash_sale_payments", "receipt_number"),
    "supplier_payment_receipt": ("supplier_payments", "receipt_number"),
    "exchange_receipt": ("product_exchanges", "receipt_number"),
    "purchase_return_receipt": ("purchase_returns", "receipt_number"),
    "maintenance_order": ("maintenance_orders", "order_number"),
}


def connect(database_path: str | Path) -> sqlite3.Connection:
    path = Path(database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA busy_timeout = 10000")
    return connection


@contextmanager
def write_transaction(database_path: str | Path) -> Iterator[sqlite3.Connection]:
    """Run a critical write under ``BEGIN IMMEDIATE``.

    The write lock is taken before any check-then-write logic runs, so two
    connections (or two application copies that slipped past the single
    instance lock) cannot both pass a stock/balance/session check and then
    both commit.  Rolls back on any exception.
    """
    connection = connect(database_path)
    connection.isolation_level = None
    try:
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield connection
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        else:
            connection.execute("COMMIT")
    finally:
        connection.close()


def next_document_number(
    db: sqlite3.Connection, sequence_name: str, prefix: str, period: str
) -> str:
    """Allocate the next document number inside a write transaction.

    The counter lives in ``document_sequences`` and only ever moves forward,
    so numbers are never reused after deletions and never collide between
    concurrent writers (callers must hold ``BEGIN IMMEDIATE``).
    """
    if sequence_name not in _DOCUMENT_SEQUENCES:
        raise ValueError(f"تسلسل مستندات غير معروف: {sequence_name}")
    db.execute(
        "INSERT OR IGNORE INTO document_sequences(name, next_value) VALUES (?, 1)",
        (sequence_name,),
    )
    row = db.execute(
        "SELECT next_value FROM document_sequences WHERE name=?", (sequence_name,)
    ).fetchone()
    value = int(row[0])
    db.execute(
        "UPDATE document_sequences SET next_value=? WHERE name=?",
        (value + 1, sequence_name),
    )
    return f"{prefix}-{period}-{value:06d}"


def _table_columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def _add_column_if_missing(db: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    if column not in _table_columns(db, table):
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _seed_document_sequences(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS document_sequences (
             name TEXT PRIMARY KEY,
             next_value INTEGER NOT NULL CHECK(next_value > 0)
           )"""
    )
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    for name, (table, column) in _DOCUMENT_SEQUENCES.items():
        if table not in tables:
            continue
        highest = 0
        for (value,) in db.execute(f"SELECT {column} FROM {table}"):
            match = re.search(r"-(\d+)$", str(value or ""))
            if match:
                highest = max(highest, int(match.group(1)))
        row = db.execute(f"SELECT COALESCE(MAX(id),0), COUNT(*) FROM {table}").fetchone()
        highest = max(highest, int(row[0]), int(row[1]))
        db.execute(
            "INSERT OR IGNORE INTO document_sequences(name, next_value) VALUES (?, ?)",
            (name, highest + 1),
        )
        db.execute(
            "UPDATE document_sequences SET next_value=MAX(next_value, ?) WHERE name=?",
            (highest + 1, name),
        )


def _rebuild_returns_tables_if_needed(db: sqlite3.Connection) -> bool:
    """Allow zero-amount returns (approved zero-price POS items).

    Older databases carry ``CHECK(refund_amount_da > 0)``; SQLite cannot
    alter a CHECK in place, so the two return tables are rebuilt preserving
    every row.  Audit triggers on them are dropped with the tables and
    restored by re-applying the schema in ``initialize_database``.
    """
    row = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='cash_sale_returns'"
    ).fetchone()
    if row is None or "refund_amount_da > 0" not in (row[0] or ""):
        return False
    db.commit()
    db.execute("PRAGMA foreign_keys = OFF")
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """CREATE TABLE cash_sale_returns_new (
                 id INTEGER PRIMARY KEY,
                 sale_id INTEGER NOT NULL REFERENCES cash_sales(id),
                 cash_session_id INTEGER REFERENCES cash_sessions(id),
                 return_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
                 refund_amount_da INTEGER NOT NULL CHECK(refund_amount_da >= 0),
                 refund_method TEXT NOT NULL CHECK(refund_method IN ('cash','bank_transfer','cheque','other')),
                 refund_override_reason TEXT,
                 notes TEXT
               )"""
        )
        has_override = "refund_override_reason" in _table_columns(db, "cash_sale_returns")
        override_expr = "refund_override_reason" if has_override else "NULL"
        db.execute(
            f"""INSERT INTO cash_sale_returns_new
                (id, sale_id, cash_session_id, return_date, refund_amount_da,
                 refund_method, refund_override_reason, notes)
                SELECT id, sale_id, cash_session_id, return_date, refund_amount_da,
                       refund_method, {override_expr}, notes
                FROM cash_sale_returns"""
        )
        db.execute(
            """CREATE TABLE cash_sale_return_items_new (
                 id INTEGER PRIMARY KEY,
                 return_id INTEGER NOT NULL REFERENCES cash_sale_returns(id) ON DELETE CASCADE,
                 sale_item_id INTEGER NOT NULL REFERENCES cash_sale_items(id),
                 quantity INTEGER NOT NULL CHECK(quantity > 0),
                 amount_da INTEGER NOT NULL CHECK(amount_da >= 0)
               )"""
        )
        db.execute(
            """INSERT INTO cash_sale_return_items_new
               (id, return_id, sale_item_id, quantity, amount_da)
               SELECT id, return_id, sale_item_id, quantity, amount_da
               FROM cash_sale_return_items"""
        )
        db.execute("DROP TABLE cash_sale_return_items")
        db.execute("DROP TABLE cash_sale_returns")
        db.execute("ALTER TABLE cash_sale_returns_new RENAME TO cash_sale_returns")
        db.execute(
            "ALTER TABLE cash_sale_return_items_new RENAME TO cash_sale_return_items"
        )
        violations = db.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise sqlite3.DatabaseError("فشل ترحيل جداول المرتجعات: علاقات غير سليمة.")
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    finally:
        db.execute("PRAGMA foreign_keys = ON")
    return True



_PHASE3_REBUILDS = {
    # table -> (old-check marker, new CREATE TABLE body without name)
    "payments": ("amount_da > 0", """(
  id INTEGER PRIMARY KEY,
  contract_id INTEGER REFERENCES contracts(id),
  installment_id INTEGER REFERENCES installments(id),
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  receipt_number TEXT NOT NULL UNIQUE,
  payment_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  amount_da INTEGER NOT NULL CHECK(amount_da <> 0),
  payment_method TEXT NOT NULL CHECK(payment_method IN ('cash','bank_transfer','cheque','other','postal_deduction')),
  notes TEXT,
  external_reference TEXT,
  reversal_of_id INTEGER REFERENCES payments(id),
  is_reversal INTEGER NOT NULL DEFAULT 0 CHECK(is_reversal IN (0,1)))"""),
    "expenses": ("amount_da > 0", """(
  id INTEGER PRIMARY KEY,
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  expense_date TEXT NOT NULL,
  category TEXT NOT NULL,
  description TEXT,
  amount_da INTEGER NOT NULL CHECK(amount_da <> 0),
  reversal_of_id INTEGER REFERENCES expenses(id),
  is_reversal INTEGER NOT NULL DEFAULT 0 CHECK(is_reversal IN (0,1)))"""),
    "supplier_payments": ("amount_da > 0", """(
  id INTEGER PRIMARY KEY,
  purchase_id INTEGER NOT NULL REFERENCES purchases(id),
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  payment_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  amount_da INTEGER NOT NULL CHECK(amount_da <> 0),
  payment_method TEXT NOT NULL CHECK(payment_method IN ('cash','bank_transfer','cheque','other')),
  receipt_number TEXT NOT NULL UNIQUE,
  notes TEXT,
  reversal_of_id INTEGER REFERENCES supplier_payments(id),
  is_reversal INTEGER NOT NULL DEFAULT 0 CHECK(is_reversal IN (0,1)))"""),
    "cash_sale_payments": ("amount_da > 0", """(
  id INTEGER PRIMARY KEY,
  sale_id INTEGER NOT NULL REFERENCES cash_sales(id),
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  payment_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  amount_da INTEGER NOT NULL CHECK(amount_da <> 0),
  payment_method TEXT NOT NULL CHECK(payment_method IN ('cash','bank_transfer','cheque','other')),
  receipt_number TEXT NOT NULL UNIQUE,
  reversal_of_id INTEGER REFERENCES cash_sale_payments(id),
  is_reversal INTEGER NOT NULL DEFAULT 0 CHECK(is_reversal IN (0,1)))"""),
    "cash_sales": ("'returned'))", """(
  id INTEGER PRIMARY KEY,
  sale_number TEXT NOT NULL UNIQUE,
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  sale_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  total_da INTEGER NOT NULL CHECK(total_da >= 0),
  discount_approved INTEGER NOT NULL DEFAULT 0 CHECK(discount_approved IN (0,1)),
  discount_reason TEXT,
  status TEXT NOT NULL DEFAULT 'paid'
    CHECK(status IN ('paid','partially_returned','returned','cancelled')),
  reversal_reason TEXT)"""),
    "cash_sale_returns": ("refund_amount_da >= 0)", """(
  id INTEGER PRIMARY KEY,
  sale_id INTEGER NOT NULL REFERENCES cash_sales(id),
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  return_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  refund_amount_da INTEGER NOT NULL CHECK(refund_amount_da <> 0 OR is_reversal = 0),
  refund_method TEXT NOT NULL CHECK(refund_method IN ('cash','bank_transfer','cheque','other')),
  refund_override_reason TEXT,
  notes TEXT,
  reversal_of_id INTEGER REFERENCES cash_sale_returns(id),
  is_reversal INTEGER NOT NULL DEFAULT 0 CHECK(is_reversal IN (0,1)))"""),
    "cash_sale_return_items": ("quantity > 0", """(
  id INTEGER PRIMARY KEY,
  return_id INTEGER NOT NULL REFERENCES cash_sale_returns(id) ON DELETE CASCADE,
  sale_item_id INTEGER NOT NULL REFERENCES cash_sale_items(id),
  quantity INTEGER NOT NULL CHECK(quantity <> 0),
  amount_da INTEGER NOT NULL)"""),
}


def _rebuild_phase3_tables_if_needed(db: sqlite3.Connection) -> bool:
    """Allow negative compensating reversal rows in the money ledgers.

    Older CHECKs forbid amount <= 0; SQLite cannot alter a CHECK, so
    affected tables are rebuilt preserving every row.  Audit/sync
    triggers dropped with them are restored by re-applying the schema
    and re-running the migration in ``initialize_database``.
    """
    todo = []
    for table, (marker, _body) in _PHASE3_REBUILDS.items():
        row = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        if row and marker in (row[0] or ""):
            todo.append(table)
    if not todo:
        return False
    db.commit()
    db.execute("PRAGMA foreign_keys = OFF")
    try:
        db.execute("BEGIN IMMEDIATE")
        for table in todo:
            _marker, body = _PHASE3_REBUILDS[table]
            old_columns = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
            db.execute(f"CREATE TABLE {table}_phase3_new {body}")
            new_columns = [r[1] for r in
                           db.execute(f"PRAGMA table_info({table}_phase3_new)")]
            shared = [c for c in new_columns if c in old_columns]
            cols = ", ".join(shared)
            db.execute(f"INSERT INTO {table}_phase3_new ({cols}) "
                       f"SELECT {cols} FROM {table}")
            db.execute(f"DROP TABLE {table}")
            db.execute(f"ALTER TABLE {table}_phase3_new RENAME TO {table}")
        violations = db.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise sqlite3.DatabaseError(
                "فشل ترحيل جداول العكس: علاقات غير سليمة.")
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    finally:
        db.execute("PRAGMA foreign_keys = ON")
    return True


def _migrate_v2(db: sqlite3.Connection) -> None:
    """Phase 2: money/stock correctness columns."""
    _add_column_if_missing(
        db, "contracts", "down_payment_method",
        "TEXT NOT NULL DEFAULT 'cash' "
        "CHECK(down_payment_method IN ('cash','bank_transfer','cheque','other','postal_deduction'))",
    )
    _add_column_if_missing(
        db, "cash_sales", "discount_approved",
        "INTEGER NOT NULL DEFAULT 0 CHECK(discount_approved IN (0,1))",
    )
    _add_column_if_missing(db, "cash_sales", "discount_reason", "TEXT")
    _add_column_if_missing(db, "cash_sale_returns", "refund_override_reason", "TEXT")



def _migrate_v3(db: sqlite3.Connection) -> None:
    """Phase 3: login lockout, richer audit, documented reversals."""
    _add_column_if_missing(db, "users", "failed_login_count",
                           "INTEGER NOT NULL DEFAULT 0 CHECK(failed_login_count >= 0)")
    _add_column_if_missing(db, "users", "locked_until", "TEXT")
    _add_column_if_missing(db, "audit_log", "before_value", "TEXT")
    _add_column_if_missing(db, "audit_log", "after_value", "TEXT")
    for _table in ("payments", "expenses", "supplier_payments",
                   "cash_sale_payments", "cash_sale_returns"):
        _add_column_if_missing(db, _table, "reversal_of_id", "INTEGER")
        _add_column_if_missing(
            db, _table, "is_reversal",
            "INTEGER NOT NULL DEFAULT 0 CHECK(is_reversal IN (0,1))")
    _add_column_if_missing(db, "cash_sales", "reversal_reason", "TEXT")
    db.execute(
        """CREATE TABLE IF NOT EXISTS financial_reversals (
             id INTEGER PRIMARY KEY,
             entity_type TEXT NOT NULL CHECK(entity_type IN
               ('payment','expense','supplier_payment','cash_sale',
                'cash_sale_return','contract','installment')),
             entity_id INTEGER NOT NULL,
             compensating_id INTEGER,
             amount_da INTEGER NOT NULL DEFAULT 0,
             reason TEXT NOT NULL,
             actor_id INTEGER REFERENCES users(id),
             created_at TEXT NOT NULL
               DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
             UNIQUE(entity_type, entity_id))""")
    db.execute(
        """CREATE INDEX IF NOT EXISTS idx_financial_reversals_entity
           ON financial_reversals(entity_type, entity_id)""")



def _migrate_v4(db: sqlite3.Connection,
                database_path: str | Path | None) -> None:
    """Phase 4: app identity and stored document fingerprints."""
    _add_column_if_missing(db, "customer_documents", "sha256_digest", "TEXT")
    _add_column_if_missing(db, "customer_documents", "size_bytes", "INTEGER")
    db.execute(
        """CREATE TABLE IF NOT EXISTS app_metadata (
             metadata_key TEXT PRIMARY KEY,
             metadata_value TEXT NOT NULL)""")
    db.execute(
        "INSERT OR IGNORE INTO app_metadata(metadata_key, metadata_value) "
        "VALUES('app_id', 'daftar-al-aqsat')")
    # Backfill fingerprints for documents archived before Phase 4, only
    # for files safely under documents/ whose content matches its format.
    if database_path is None:
        return
    data_root = Path(database_path).parent
    documents_root = (data_root / "documents").resolve()
    rows = db.execute(
        "SELECT id, relative_path FROM customer_documents "
        "WHERE sha256_digest IS NULL").fetchall()
    for document_id, relative_path in rows:
        candidate = (data_root / str(relative_path or "")).resolve()
        if documents_root not in candidate.parents or not candidate.is_file():
            continue
        try:
            validate_document_file(candidate)
        except Exception:
            continue
        db.execute(
            "UPDATE customer_documents SET sha256_digest=?, size_bytes=? "
            "WHERE id=?",
            (hashlib.sha256(candidate.read_bytes()).hexdigest(),
             candidate.stat().st_size, document_id))


def _repair_invariants(db: sqlite3.Connection) -> bool:
    """Idempotent repairs run on every startup, whatever the version."""
    _seed_document_sequences(db)

    # Repair legacy duplicate open cash sessions (keep the newest), then let
    # the database itself forbid a second open session.
    db.execute(
        """UPDATE cash_sessions SET status='closed', closed_at=?
           WHERE status='open'
             AND id <> (SELECT MAX(id) FROM cash_sessions WHERE status='open')""",
        (local_now_str(),),
    )
    db.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_cash_sessions_single_open
           ON cash_sessions(status) WHERE status='open'"""
    )

    # purchases.paid_da is only a cache; the supplier_payments ledger is the
    # source of truth.  Repair any drift, then keep the cache in sync.
    db.execute(
        """UPDATE purchases SET paid_da = MAX(0, MIN(total_da, COALESCE(
             (SELECT SUM(amount_da) FROM supplier_payments
              WHERE purchase_id = purchases.id), 0)))"""
    )
    for suffix in ("insert", "update", "delete"):
        db.execute(f"DROP TRIGGER IF EXISTS sync_purchase_paid_{suffix}")
    for suffix, timing in (
        ("insert", "AFTER INSERT"),
        ("update", "AFTER UPDATE"),
        ("delete", "AFTER DELETE"),
    ):
        db.execute(
            f"""CREATE TRIGGER IF NOT EXISTS sync_purchase_paid_{suffix}
                {timing} ON supplier_payments
                BEGIN
                  UPDATE purchases SET paid_da = MAX(0, MIN(total_da, COALESCE(
                    (SELECT SUM(amount_da) FROM supplier_payments
                     WHERE purchase_id = purchases.id), 0)))
                  WHERE id IN (OLD.purchase_id, NEW.purchase_id);
                END"""
            if suffix == "update" else
            f"""CREATE TRIGGER IF NOT EXISTS sync_purchase_paid_{suffix}
                {timing} ON supplier_payments
                BEGIN
                  UPDATE purchases SET paid_da = MAX(0, MIN(total_da, COALESCE(
                    (SELECT SUM(amount_da) FROM supplier_payments
                     WHERE purchase_id = purchases.id), 0)))
                  WHERE id = {'OLD' if suffix == 'delete' else 'NEW'}.purchase_id;
                END"""
        )
    db.commit()
    rebuilt = _migrate_v6(db)
    rebuilt = _rebuild_returns_tables_if_needed(db) or rebuilt
    rebuilt = _rebuild_phase3_tables_if_needed(db) or rebuilt
    return rebuilt


def _migrate_v5(db: sqlite3.Connection) -> None:
    """Prompt-gap completion: additive columns; tables come from schema.sql."""
    _add_column_if_missing(db, "customers", "employer", "TEXT")
    _add_column_if_missing(
        db, "customers", "monthly_income_da",
        "INTEGER CHECK(monthly_income_da IS NULL OR monthly_income_da >= 0)")
    _add_column_if_missing(db, "products", "image_path", "TEXT")
    _add_column_if_missing(
        db, "products", "supplier_id", "INTEGER REFERENCES suppliers(id)")


# Schema v6 rebuild bodies: payments/contracts gain the postal-deduction
# (اقتطاع بريدي CCP) method, which older CHECK constraints reject.
_V6_REBUILDS = {
    "payments": """(
  id INTEGER PRIMARY KEY,
  contract_id INTEGER REFERENCES contracts(id),
  installment_id INTEGER REFERENCES installments(id),
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  receipt_number TEXT NOT NULL UNIQUE,
  payment_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  amount_da INTEGER NOT NULL CHECK(amount_da <> 0),
  payment_method TEXT NOT NULL CHECK(payment_method IN ('cash','bank_transfer','cheque','other','postal_deduction')),
  notes TEXT,
  external_reference TEXT,
  reversal_of_id INTEGER REFERENCES payments(id),
  is_reversal INTEGER NOT NULL DEFAULT 0 CHECK(is_reversal IN (0,1)))""",
    "contracts": """(
  id INTEGER PRIMARY KEY,
  contract_number TEXT NOT NULL UNIQUE,
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  contract_date TEXT NOT NULL,
  total_price_da INTEGER NOT NULL CHECK(total_price_da >= 0),
  down_payment_da INTEGER NOT NULL DEFAULT 0 CHECK(down_payment_da >= 0),
  down_payment_method TEXT NOT NULL DEFAULT 'cash' CHECK(down_payment_method IN ('cash','bank_transfer','cheque','other','postal_deduction')),
  financed_amount_da INTEGER NOT NULL CHECK(financed_amount_da >= 0),
  installment_count INTEGER NOT NULL CHECK(installment_count > 0),
  monthly_installment_da INTEGER NOT NULL CHECK(monthly_installment_da >= 0),
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('draft','active','completed','cancelled','defaulted')),
  notes TEXT,
  CHECK(down_payment_da + financed_amount_da = total_price_da))""",
}


def _rebuild_tables_for_postal_deduction(db: sqlite3.Connection) -> bool:
    """Rebuild payments/contracts whose CHECK forbids postal deductions.

    SQLite cannot alter a CHECK in place.  Rows are preserved; audit
    triggers dropped with the tables are restored by re-applying the
    schema in ``initialize_database`` (this returns True then).
    """
    todo = []
    for table in _V6_REBUILDS:
        row = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        if row and "postal_deduction" not in (row[0] or ""):
            todo.append(table)
    if not todo:
        return False
    db.commit()
    db.execute("PRAGMA foreign_keys = OFF")
    try:
        db.execute("BEGIN IMMEDIATE")
        for table in todo:
            old_columns = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
            db.execute(f"CREATE TABLE {table}_v6_new {_V6_REBUILDS[table]}")
            new_columns = [r[1] for r in
                           db.execute(f"PRAGMA table_info({table}_v6_new)")]
            shared = [c for c in new_columns if c in old_columns]
            cols = ", ".join(shared)
            db.execute(f"INSERT INTO {table}_v6_new ({cols}) "
                       f"SELECT {cols} FROM {table}")
            db.execute(f"DROP TABLE {table}")
            db.execute(f"ALTER TABLE {table}_v6_new RENAME TO {table}")
        violations = db.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise sqlite3.DatabaseError(
                "فشل ترحيل جداول الاقتطاع البريدي: علاقات غير سليمة.")
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    finally:
        db.execute("PRAGMA foreign_keys = ON")
    return True


def _migrate_v6(db: sqlite3.Connection) -> bool:
    """Legacy Excel import + postal (CCP) deduction pointage support.

    Additive: customers.ccp_account for matching deductions, and
    payments.external_reference with a unique partial index so the same
    postal deduction can never be posted twice.  Returns True when a
    table rebuild dropped audit triggers (schema must be re-applied).
    Indexes live here, not in schema.sql, because schema.sql runs before
    migrations and the columns may not exist yet on an old database.
    """
    _add_column_if_missing(db, "customers", "ccp_account", "TEXT")
    _add_column_if_missing(db, "payments", "external_reference", "TEXT")
    rebuilt = _rebuild_tables_for_postal_deduction(db)
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_customers_ccp_account "
        "ON customers(ccp_account)")
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS "
        "idx_payments_external_reference_unique "
        "ON payments(external_reference) "
        "WHERE external_reference IS NOT NULL AND trim(external_reference) <> ''")
    return rebuilt


# Sequential migration steps: (target schema version, step).  Each step is
# additive and idempotent; initialize_database runs every step newer than
# the database's recorded user_version, in order.
_MIGRATION_STEPS = ((2, _migrate_v2), (3, _migrate_v3), (4, _migrate_v4),
                    (5, _migrate_v5), (6, _migrate_v6))


def _migrate(db: sqlite3.Connection,
             database_path: str | Path | None = None,
             from_version: int = 0) -> bool:
    """Run sequential migrations, then the always-on invariant repairs.

    Returns True when a table rebuild dropped audit triggers and the schema
    script must be re-applied to restore them.
    """
    rebuilt = False
    for target_version, step in _MIGRATION_STEPS:
        if from_version < target_version:
            if target_version == 4:
                step(db, database_path)
            elif step(db):
                rebuilt = True
    return _repair_invariants(db) or rebuilt


def _existing_schema_version(database_path: Path) -> int:
    if not database_path.is_file() or database_path.stat().st_size == 0:
        return 0
    with database_path.open("rb") as handle:
        if handle.read(16) != b"SQLite format 3\x00":
            raise sqlite3.DatabaseError(
                "ملف قاعدة البيانات تالف أو ليس قاعدة SQLite صالحة.")
    probe = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True)
    try:
        return int(probe.execute("PRAGMA user_version").fetchone()[0])
    finally:
        probe.close()


def initialize_database(database_path: str | Path, schema_path: str | Path) -> None:
    """Create/migrate the database to SCHEMA_VERSION, sequentially.

    A database from a newer application version is refused untouched
    rather than silently downgraded.
    """
    schema = Path(schema_path).read_text(encoding="utf-8")
    db_path = Path(database_path)
    from_version = _existing_schema_version(db_path)
    if from_version > SCHEMA_VERSION:
        raise ValueError(
            f"مخطط قاعدة البيانات (إصدار {from_version}) أحدث من هذا "
            f"التطبيق (إصدار {SCHEMA_VERSION})؛ حدّث التطبيق أولًا. "
            "لم يتغير أي شيء.")
    connection = connect(db_path)
    try:
        connection.executescript(schema)
        if _migrate(connection, db_path, from_version):
            # Restore audit triggers dropped by a table rebuild, then re-run
            # the idempotent migration to re-seed/repair anything it touched.
            connection.executescript(schema)
            _migrate(connection, db_path, from_version)
        connection.execute(
            "INSERT INTO app_metadata(metadata_key, metadata_value) "
            "VALUES('app_id', 'daftar-al-aqsat') "
            "ON CONFLICT(metadata_key) DO UPDATE "
            "SET metadata_value='daftar-al-aqsat'")
        connection.execute(
            "INSERT INTO app_metadata(metadata_key, metadata_value) "
            "VALUES('schema_version', ?) "
            "ON CONFLICT(metadata_key) DO UPDATE "
            "SET metadata_value=excluded.metadata_value",
            (str(SCHEMA_VERSION),))
        # No session survives a restart or a restore: audit triggers must
        # never attribute new work to the previous user.
        connection.execute(
            "INSERT INTO audit_context(id, user_id) VALUES(1, NULL) "
            "ON CONFLICT(id) DO UPDATE SET user_id=NULL")
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.commit()
    finally:
        connection.close()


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


# ---------------------------------------------------------------------------
# Application backup / restore (Phase 4: encrypted by default)
# ---------------------------------------------------------------------------

# ZIP safety limits.  Generous for a single shop (documents are capped at
# 20 MiB each on the way in) but firm against zip bombs and crafted files.
MAX_BACKUP_ARCHIVE_BYTES = 2 * 1024 ** 3
MAX_BACKUP_ENTRIES = 10_000
MAX_BACKUP_UNCOMPRESSED_BYTES = 4 * 1024 ** 3
MAX_BACKUP_ENTRY_BYTES = 1024 ** 3
MAX_BACKUP_COMPRESSION_RATIO = 100

_KNOWN_TABLES = {
    "customers", "customer_documents", "salary_slips", "salary_deductions",
    "products", "suppliers", "purchases", "purchase_items", "contracts",
    "contract_items", "installments", "cash_sessions", "payments",
    "expenses", "stock_movements", "warranties", "users", "audit_log",
    "app_settings", "app_metadata", "supplier_payments", "cash_sales",
    "cash_sale_items", "cash_sale_payments", "cash_sale_returns",
    "cash_sale_return_items", "document_sequences", "financial_reversals",
    "audit_context", "customer_references", "product_categories",
    "product_serials", "stock_counts", "stock_count_items",
    "contract_reschedules", "product_exchanges", "purchase_returns",
    "purchase_return_items", "maintenance_orders", "maintenance_parts",
}
# Core tables/columns every supported historical database must already have;
# newer tables/columns arrive through the sequential migrations.
_CORE_COLUMNS = {
    "customers": {"id", "customer_code", "full_name"},
    "customer_documents": {"id", "customer_id", "document_type", "relative_path"},
    "products": {"id", "name"},
    "suppliers": {"id", "name"},
    "purchases": {"id", "supplier_id", "total_da"},
    "contracts": {"id", "contract_number", "customer_id", "total_price_da"},
    "installments": {"id", "contract_id", "amount_due_da"},
    "cash_sessions": {"id", "status"},
    "payments": {"id", "customer_id", "amount_da"},
    "users": {"id", "username", "password_hash", "role"},
    "app_settings": {"setting_key", "setting_value"},
}
_KNOWN_SETTINGS = {
    "shop_name", "shop_phone", "shop_address", "shop_logo_path",
    "currency", "date_format", "invoice_footer", "receipt_paper",
    "print_copies", "backup_reminder_days", "overdue_alert_days",
    "low_stock_alerts", "warranty_alert_days", "tesseract_cmd",
    "idle_lock_minutes",
}
_KNOWN_INDEXES = {
    "idx_customers_national_id_unique", "idx_customers_name",
    "idx_documents_customer", "idx_slips_customer_month",
    "idx_contracts_customer", "idx_installments_due", "idx_payments_date",
    "idx_stock_product_date", "idx_supplier_payments_supplier",
    "idx_purchases_supplier_date", "idx_cash_sales_date",
    "idx_cash_sale_payments_session", "idx_financial_reversals_entity",
    "idx_cash_sessions_single_open", "idx_customer_references_customer",
    "idx_product_serials_product", "idx_contract_reschedules_contract",
    "idx_product_exchanges_customer", "idx_purchase_returns_supplier",
    "idx_maintenance_orders_status", "idx_maintenance_orders_customer",
    "idx_customers_ccp_account", "idx_payments_external_reference_unique",
}


@dataclass(frozen=True)
class RestoreResult:
    encrypted: bool
    safety_backup_path: Path | None
    warnings: tuple[str, ...] = ()


def inspect_backup(backup_path: str | Path) -> BackupInfo:
    """Tell the UI whether a backup is encrypted (and its versions)."""
    path = Path(backup_path)
    if not path.is_file():
        raise FileNotFoundError("ملف النسخة الاحتياطية غير موجود.")
    with path.open("rb") as handle:
        head = handle.read(len(MAGIC))
        handle.seek(0)
        if head == MAGIC:
            return inspect_stream(handle)
        if head[:2] == b"PK":
            return BackupInfo(encrypted=False)
    raise BackupFormatError("ملف النسخة الاحتياطية غير معروف الصيغة.")


def _referenced_documents(db_path: Path, data_root: Path) -> list[tuple[Path, str]]:
    """Validate and list document files the database actually references."""
    documents_root = (data_root / "documents").resolve()
    found: list[tuple[Path, str]] = []
    seen: set[str] = set()
    with connect(db_path) as db:
        columns = _table_columns(db, "customer_documents")
        digest_expr = "sha256_digest" if "sha256_digest" in columns else "NULL"
        rows = db.execute(
            f"SELECT relative_path, {digest_expr} FROM customer_documents"
        ).fetchall()
    for relative_path, digest in rows:
        relative = str(relative_path or "")
        if relative in seen:
            continue
        seen.add(relative)
        candidate = (data_root / relative).resolve()
        if documents_root not in candidate.parents:
            raise ValueError(
                "مسار وثيقة مسجل خارج مجلد الوثائق؛ أُوقف النسخ الاحتياطي.")
        if not candidate.is_file():
            raise FileNotFoundError(
                f"وثيقة مسجلة غير موجودة على القرص: {relative}؛ "
                "أُوقف النسخ حتى لا تنشأ نسخة ناقصة بصمت.")
        validate_document_file(candidate)
        if digest and hashlib.sha256(candidate.read_bytes()).hexdigest() != digest:
            raise ValueError(
                f"بصمة وثيقة لا تطابق قاعدة البيانات: {relative}؛ "
                "أُوقف النسخ الاحتياطي.")
        found.append((candidate, relative))
    return found


def _write_plain_archive(db_path: Path, data_root: Path, target: Path,
                         *, referenced_only: bool) -> None:
    """Write the ZIP payload to ``target`` (a temp file) atomically later."""
    import tempfile
    import zipfile
    with tempfile.TemporaryDirectory() as temp:
        db_copy = Path(temp) / "database.sqlite3"
        backup_database(db_path, db_copy)
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(db_copy, "database.sqlite3")
            if referenced_only:
                for file_path, relative in _referenced_documents(db_path, data_root):
                    archive.write(file_path, relative)
            else:
                documents = data_root / "documents"
                if documents.is_dir():
                    for file_path in sorted(documents.rglob("*")):
                        if file_path.is_file() and not file_path.is_symlink():
                            archive.write(
                                file_path,
                                file_path.relative_to(data_root).as_posix())


def _atomic_write_backup(plain_zip: Path, target: Path,
                         password: str | bytes | None) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as out:
            if password is None:
                with plain_zip.open("rb") as source:
                    shutil.copyfileobj(source, out, 1024 * 1024)
            else:
                with plain_zip.open("rb") as source:
                    encrypt_stream(
                        source, out, password,
                        schema_version=SCHEMA_VERSION,
                        created_at=local_now_str())
            out.flush()
            os.fsync(out.fileno())
        atomic_replace(temp_path, target)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def backup_application(database_path: str | Path, data_directory: str | Path,
                       backup_path: str | Path, actor: Actor | None = None,
                       password: str | bytes | None = None,
                       *, allow_unencrypted: bool = False) -> Path:
    """Create an encrypted backup of the database and referenced documents.

    Encryption is the default and requires a password of at least
    ``MIN_PASSWORD_LENGTH`` characters.  A plain ZIP is only produced when
    the caller explicitly passes ``allow_unencrypted=True`` (legacy/tests).
    The file is written to a temp file in the target directory, fsynced
    and renamed over the target, so an interruption never destroys a
    previous good backup.
    """
    effective = require(actor, "backup.create")
    if password is None and not allow_unencrypted:
        raise BackupPasswordError(
            "النسخ الاحتياطي مشفر افتراضيًا ويلزم كلمة مرور من "
            f"{MIN_PASSWORD_LENGTH} أحرف على الأقل. "
            "فقدان كلمة المرور يعني فقدان النسخة نهائيًا.")
    data_root = Path(data_directory)
    target = Path(backup_path)
    with tempfile.TemporaryDirectory() as temp:
        plain_zip = Path(temp) / "payload.zip"
        _write_plain_archive(Path(database_path), data_root, plain_zip,
                             referenced_only=True)
        _atomic_write_backup(plain_zip, target, password)
    _audit_file_event(
        database_path, effective, "backup_created", "backup", None,
        f"إنشاء نسخة احتياطية {'مشفرة' if password else 'غير مشفرة'}: "
        f"{target.name}")
    return target


def _create_safety_backup(database_path: Path, data_root: Path,
                          password: str | bytes | None) -> tuple[Path | None, list[str]]:
    """Snapshot current data before a restore replaces it.

    Encrypted with the restore/safety password when one is available;
    otherwise a plain ZIP inside the app data folder, clearly named and
    reported as a warning.  Raw (unvalidated) so a restore still works
    when the current data is the broken thing being replaced.
    """
    warnings: list[str] = []
    if not database_path.is_file():
        return None, warnings
    stamp = local_now_str().replace(":", "").replace(" ", "-")
    backups_dir = data_root / "backups"
    suffix = ENCRYPTED_EXTENSION if password else ".zip"
    label = "pre-restore" if password else "pre-restore-UNENCRYPTED"
    target = backups_dir / f"{label}-{stamp}-{secrets.token_hex(3)}{suffix}"
    with tempfile.TemporaryDirectory() as temp:
        plain_zip = Path(temp) / "payload.zip"
        try:
            _write_plain_archive(database_path, data_root, plain_zip,
                                 referenced_only=False)
        except Exception:
            # Even a corrupt current database deserves a raw snapshot.
            import zipfile
            with zipfile.ZipFile(plain_zip, "w",
                                 compression=zipfile.ZIP_DEFLATED) as archive:
                archive.write(database_path, "database.sqlite3")
                documents = data_root / "documents"
                if documents.is_dir():
                    for file_path in sorted(documents.rglob("*")):
                        if file_path.is_file() and not file_path.is_symlink():
                            archive.write(
                                file_path,
                                file_path.relative_to(data_root).as_posix())
        _atomic_write_backup(plain_zip, target, password)
    if not password:
        warnings.append(
            "نسخة الأمان التلقائية قبل الاسترجاع غير مشفرة لأن النسخة "
            f"المسترجعة قديمة بلا كلمة مرور: {target.name} — "
            "انقلها لمكان آمن أو احذفها بعد التأكد من الاسترجاع.")
    return target, warnings


def _extract_archive_safely(archive_path: Path, staging: Path) -> None:
    import zipfile
    if archive_path.stat().st_size > MAX_BACKUP_ARCHIVE_BYTES:
        raise BackupFormatError("حجم ملف النسخة الاحتياطية يتجاوز الحد المسموح.")
    try:
        archive = zipfile.ZipFile(archive_path, "r")
    except zipfile.BadZipFile as exc:
        raise BackupFormatError("ملف النسخة الاحتياطية تالف أو ليس أرشيفًا صالحًا.") from exc
    with archive:
        members = archive.infolist()
        if len(members) > MAX_BACKUP_ENTRIES:
            raise BackupFormatError("عدد ملفات النسخة الاحتياطية يتجاوز الحد المسموح.")
        names: set[str] = set()
        total_uncompressed = 0
        for member in members:
            name = member.filename
            parts = Path(name).parts
            if (
                name in names
                or Path(name).is_absolute()
                or ".." in parts
                or "\\" in name
                or not (name == "database.sqlite3"
                        or name.startswith("documents/"))
                or member.flag_bits & 0x1  # encrypted ZIP entry
                or member.compress_type not in (zipfile.ZIP_STORED,
                                                zipfile.ZIP_DEFLATED)
                or stat.S_ISLNK(member.external_attr >> 16)
            ):
                raise BackupFormatError(
                    "يحتوي ملف النسخة الاحتياطية على مسار أو عنصر غير آمن.")
            names.add(name)
            if member.is_dir():
                continue
            if member.file_size > MAX_BACKUP_ENTRY_BYTES:
                raise BackupFormatError(
                    "ملف داخل النسخة الاحتياطية يتجاوز الحجم المسموح.")
            total_uncompressed += member.file_size
            if total_uncompressed > MAX_BACKUP_UNCOMPRESSED_BYTES:
                raise BackupFormatError(
                    "الحجم الكلي للنسخة الاحتياطية بعد فك الضغط يتجاوز الحد المسموح.")
            if (member.file_size > 1024 * 1024
                    and member.compress_size > 0
                    and member.file_size / member.compress_size
                    > MAX_BACKUP_COMPRESSION_RATIO):
                raise BackupFormatError(
                    "نسبة ضغط غير معقولة داخل النسخة الاحتياطية؛ رُفضت حمايةً من قنابل ZIP.")
        if "database.sqlite3" not in names:
            raise BackupFormatError("ملف النسخة لا يحتوي على قاعدة البيانات.")
        written_total = 0
        for member in members:
            if member.is_dir():
                continue
            destination = staging / member.filename
            destination.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with archive.open(member) as source, destination.open("wb") as out:
                while chunk := source.read(1024 * 1024):
                    written += len(chunk)
                    written_total += len(chunk)
                    if (written > MAX_BACKUP_ENTRY_BYTES
                            or written_total > MAX_BACKUP_UNCOMPRESSED_BYTES):
                        raise BackupFormatError(
                            "تجاوزت النسخة الاحتياطية حدود الحجم أثناء فك الضغط.")
                    out.write(chunk)
            if written != member.file_size:
                raise BackupFormatError("ملف داخل النسخة الاحتياطية مقطوع أو تالف.")


def _expected_trigger_names() -> set[str]:
    schema = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
    names = set(re.findall(r"CREATE TRIGGER (\w+)", schema))
    names |= {f"sync_purchase_paid_{suffix}"
              for suffix in ("insert", "update", "delete")}
    return names


def _validate_staged_database(db_copy: Path, staging: Path) -> list[str]:
    """Fully validate a staged restore before anything is replaced.

    Returns warnings (legacy data, reset settings, orphan files...).
    Raises BackupFormatError/sqlite3.DatabaseError on any hard failure;
    the caller's current data is untouched in that case.
    """
    warnings: list[str] = []
    with db_copy.open("rb") as handle:
        if handle.read(16) != b"SQLite format 3\x00":
            raise BackupFormatError("قاعدة البيانات داخل النسخة ليست قاعدة SQLite صالحة.")
    db = sqlite3.connect(f"file:{db_copy}?mode=ro", uri=True)
    try:
        db.execute("PRAGMA query_only = ON")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("قاعدة البيانات داخل النسخة الاحتياطية تالفة.")
        if db.execute("PRAGMA foreign_key_check").fetchall():
            raise sqlite3.DatabaseError(
                "قاعدة البيانات داخل النسخة الاحتياطية فيها علاقات غير سليمة.")
        version = int(db.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            raise BackupFormatError(
                f"مخطط قاعدة النسخة (إصدار {version}) أحدث من هذا التطبيق "
                f"(إصدار {SCHEMA_VERSION})؛ حدّث التطبيق أولًا. لم يتغير أي شيء.")
        objects = db.execute(
            "SELECT type, name FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%'").fetchall()
        tables = {name for kind, name in objects if kind == "table"}
        unknown_tables = tables - _KNOWN_TABLES
        if unknown_tables:
            raise BackupFormatError(
                "قاعدة البيانات داخل النسخة ليست من هذا التطبيق "
                f"(جداول غريبة: {', '.join(sorted(unknown_tables))}).")
        missing_core = set(_CORE_COLUMNS) - tables
        if missing_core:
            raise BackupFormatError(
                "قاعدة البيانات داخل النسخة ليست من هذا التطبيق "
                f"(جداول أساسية مفقودة: {', '.join(sorted(missing_core))}).")
        for table, expected in _CORE_COLUMNS.items():
            if not expected <= _table_columns(db, table):
                raise BackupFormatError(
                    f"بنية جدول {table} داخل النسخة لا تطابق هذا التطبيق.")
        triggers = {name for kind, name in objects if kind == "trigger"}
        unknown_triggers = triggers - _expected_trigger_names()
        if unknown_triggers:
            raise BackupFormatError(
                "تحتوي النسخة على محفزات قاعدة بيانات غريبة رُفضت حمايةً "
                f"من التنفيذ غير المتوقع: {', '.join(sorted(unknown_triggers))}.")
        views = {name for kind, name in objects if kind == "view"}
        if views:
            raise BackupFormatError(
                "تحتوي النسخة على عروض قاعدة بيانات غريبة رُفضت: "
                f"{', '.join(sorted(views))}.")
        indexes = {name for kind, name in objects if kind == "index"}
        unknown_indexes = indexes - _KNOWN_INDEXES
        if unknown_indexes:
            raise BackupFormatError(
                "تحتوي النسخة على فهارس غريبة رُفضت: "
                f"{', '.join(sorted(unknown_indexes))}.")
        if "app_metadata" in tables:
            row = db.execute(
                "SELECT metadata_value FROM app_metadata "
                "WHERE metadata_key='app_id'").fetchone()
            if row is not None and row[0] != "daftar-al-aqsat":
                raise BackupFormatError(
                    "قاعدة البيانات داخل النسخة ليست من هذا التطبيق.")
            row = db.execute(
                "SELECT metadata_value FROM app_metadata "
                "WHERE metadata_key='schema_version'").fetchone()
            if row is not None:
                try:
                    metadata_version = int(row[0])
                except (TypeError, ValueError):
                    metadata_version = SCHEMA_VERSION + 1
                if metadata_version > SCHEMA_VERSION:
                    raise BackupFormatError(
                        "مخطط قاعدة النسخة أحدث من هذا التطبيق؛ "
                        "حدّث التطبيق أولًا. لم يتغير أي شيء.")
        elif version == 0:
            warnings.append(
                "نسخة من إصدار قديم قبل بصمة هوية التطبيق؛ "
                "قُبلت بعد مطابقة بنيتها الأساسية.")
        settings = {}
        if "app_settings" in tables:
            settings = dict(db.execute(
                "SELECT setting_key, setting_value FROM app_settings"))
        document_rows = []
        if "customer_documents" in tables:
            columns = _table_columns(db, "customer_documents")
            digest_expr = "sha256_digest" if "sha256_digest" in columns else "NULL"
            document_rows = db.execute(
                f"SELECT relative_path, {digest_expr} FROM customer_documents"
            ).fetchall()
    finally:
        db.close()

    # Neutralize dangerous settings in the staged copy before it lands:
    # unknown keys are dropped, a non-Tesseract executable path is reset.
    unknown_settings = set(settings) - _KNOWN_SETTINGS
    tesseract_cmd = str(settings.get("tesseract_cmd") or "")
    tesseract_ok = (
        not tesseract_cmd
        or (Path(tesseract_cmd).name.lower() in ("tesseract.exe", "tesseract")
            and not any(ch in tesseract_cmd for ch in '"\';&|<>`$\n\r'))
    )
    if unknown_settings or not tesseract_ok:
        with connect(db_copy) as db:
            for key in unknown_settings:
                db.execute("DELETE FROM app_settings WHERE setting_key=?", (key,))
            if not tesseract_ok:
                db.execute(
                    "UPDATE app_settings SET setting_value='' "
                    "WHERE setting_key='tesseract_cmd'")
            db.commit()
        if unknown_settings:
            warnings.append(
                "حُذفت إعدادات غريبة من النسخة المسترجعة: "
                + "، ".join(sorted(unknown_settings)))
        if not tesseract_ok:
            warnings.append(
                "أُعيد ضبط مسار Tesseract من النسخة المسترجعة لأنه لم يكن "
                "مسار tesseract متوقعًا؛ اختره من جديد من الإعدادات.")

    # Every referenced document must be present, of the claimed format,
    # and match its stored SHA-256 when one is recorded.
    referenced: set[str] = set()
    documents_root = (staging / "documents").resolve()
    for relative_path, digest in document_rows:
        relative = str(relative_path or "")
        referenced.add(relative)
        candidate = (staging / relative).resolve()
        if documents_root not in candidate.parents:
            raise BackupFormatError(
                "مسار وثيقة داخل النسخة خارج مجلد الوثائق؛ رُفض الاسترجاع.")
        if not candidate.is_file():
            raise BackupFormatError(
                f"وثيقة مسجلة مفقودة من النسخة الاحتياطية: {relative}؛ "
                "رُفض الاسترجاع ولم يتغير أي شيء.")
        validate_document_file(candidate)
        if digest:
            if hashlib.sha256(candidate.read_bytes()).hexdigest() != digest:
                raise BackupFormatError(
                    f"بصمة وثيقة داخل النسخة لا تطابق قاعدة البيانات: "
                    f"{relative}؛ رُفض الاسترجاع ولم يتغير أي شيء.")
        else:
            warnings.append(
                "وثائق بلا بصمة مسجلة من إصدار قديم؛ ستُحسب بصماتها "
                "بعد الاسترجاع.")
            break
    staged_files = {
        path.relative_to(staging).as_posix()
        for path in (staging / "documents").rglob("*")
        if path.is_file()
    } if (staging / "documents").is_dir() else set()
    orphans = staged_files - referenced
    if orphans:
        warnings.append(
            f"تُركت {len(orphans)} ملفات وثائق غير مرتبطة بسجل في قاعدة "
            "البيانات ولم تُسترجع.")
        for relative in orphans:
            (staging / relative).unlink()
    return warnings


def restore_application(backup_path: str | Path, database_path: str | Path,
                        data_directory: str | Path,
                        actor: Actor | None = None,
                        password: str | bytes | None = None,
                        *, safety_password: str | bytes | None = None,
                        allow_legacy_unencrypted: bool = True) -> RestoreResult:
    """Restore a backup only after full validation; owner-only.

    Encrypted backups need their password.  Legacy plain ZIP backups are
    accepted with a warning.  A safety snapshot of the current data is
    taken first, the staged database/documents are fully validated before
    anything is replaced, migrations run on the restored database, and
    the audit identity is cleared so the caller must log in again.
    """
    effective = require(actor, "backup.restore")
    archive_path = Path(backup_path)
    data_root = Path(data_directory)
    target_db = Path(database_path)
    info = inspect_backup(archive_path)
    warnings: list[str] = []
    if not info.encrypted:
        if not allow_legacy_unencrypted:
            raise BackupFormatError(
                "هذه نسخة قديمة غير مشفرة ولا تُقبل في هذا المسار.")
        warnings.append(
            "هذه نسخة احتياطية قديمة غير مشفرة؛ أي شخص يحصل على ملفها "
            "يستطيع قراءة بيانات الزبائن والوثائق. أنشئ نسخة مشفرة جديدة "
            "بعد الاسترجاع واحذف القديمة من الأماكن غير الآمنة.")
    with tempfile.TemporaryDirectory() as temp:
        staging = Path(temp)
        plain_zip = staging / "payload.zip"
        if info.encrypted:
            with archive_path.open("rb") as source, plain_zip.open("wb") as out:
                decrypt_stream(source, out, password)
        else:
            shutil.copyfile(archive_path, plain_zip)
        extracted = staging / "extracted"
        extracted.mkdir()
        _extract_archive_safely(plain_zip, extracted)
        db_copy = extracted / "database.sqlite3"
        warnings.extend(_validate_staged_database(db_copy, extracted))

        safety_path, safety_warnings = _create_safety_backup(
            target_db, data_root, safety_password or password)
        warnings.extend(safety_warnings)

        docs_staged = extracted / "documents"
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
            # Sequential migrations + audit identity clearing, before the
            # restore is declared done; failure rolls everything back.
            initialize_database(
                target_db, Path(__file__).parent / "schema.sql")
        except Exception:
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
        _audit_file_event(
            target_db, effective, "backup_restored", "backup", None,
            f"استرجاع نسخة احتياطية "
            f"{'مشفرة' if info.encrypted else 'قديمة غير مشفرة'}: "
            f"{archive_path.name}"
            + (f"؛ نسخة أمان قبل الاسترجاع: {safety_path.name}"
               if safety_path else ""))
        return RestoreResult(
            encrypted=info.encrypted,
            safety_backup_path=safety_path,
            warnings=tuple(dict.fromkeys(warnings)),
        )


def _audit_file_event(database_path, actor, action, entity_type, entity_id, details):
    """Best-effort explicit audit for backup/restore file events."""
    try:
        from daftar_aqsat.services.audit import record_audit
        with connect(database_path) as db:
            # The actor may not exist in a restored database; keep the
            # event with a null user rather than failing the restore.
            user_id = actor.id if actor else None
            if user_id is not None and db.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone() is None:
                details = f"{details} (بواسطة {actor.username})"
                actor = Actor(id=None, username=actor.username, role=actor.role)
            record_audit(db, actor, action, entity_type, entity_id, details)
            db.commit()
    except Exception:
        pass
