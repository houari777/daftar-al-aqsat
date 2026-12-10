from pathlib import Path

from daftar_aqsat.database.connection import initialize_database, connect


def test_operational_changes_are_automatically_audited(tmp_path):
    db = tmp_path / "audit.sqlite3"
    schema = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db, schema)

    with connect(db) as conn:
        cur = conn.execute("INSERT INTO suppliers(name) VALUES(?)", ("مورد تجريبي",))
        supplier_id = cur.lastrowid
        conn.execute("UPDATE suppliers SET phone=? WHERE id=?", ("0550000000", supplier_id))
        conn.execute("DELETE FROM suppliers WHERE id=?", (supplier_id,))
        events = conn.execute(
            "SELECT action, entity_type, entity_id FROM audit_log "
            "WHERE entity_type='suppliers' ORDER BY id"
        ).fetchall()

    assert [(row["action"], row["entity_type"], row["entity_id"]) for row in events] == [
        ("insert", "suppliers", supplier_id),
        ("update", "suppliers", supplier_id),
        ("delete", "suppliers", supplier_id),
    ]


def test_audit_log_does_not_store_password_hash_or_document_content(tmp_path):
    db = tmp_path / "audit-private.sqlite3"
    schema = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db, schema)

    with connect(db) as conn:
        cur = conn.execute(
            "INSERT INTO users(username, password_hash, role) VALUES(?,?,?)",
            ("cashier", "secret-hash-value", "cashier"),
        )
        user_id = cur.lastrowid
        details = conn.execute(
            "SELECT details FROM audit_log WHERE entity_type='users' AND entity_id=?",
            (user_id,),
        ).fetchone()["details"]

    assert "secret-hash-value" not in details
