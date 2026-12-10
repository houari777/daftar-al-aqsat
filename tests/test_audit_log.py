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


def test_automatic_audit_records_authenticated_actor(tmp_path):
    from daftar_aqsat.services.users import UserService

    db = tmp_path / "audit-actor.sqlite3"
    schema = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db, schema)
    users = UserService(db)
    actor_id = users.create("owneractor", "long-password-123", "owner")
    users.set_current_actor(actor_id)

    with connect(db) as conn:
        cur = conn.execute("INSERT INTO suppliers(name) VALUES(?)", ("مورد",))
        event = conn.execute(
            "SELECT user_id FROM audit_log WHERE entity_type='suppliers' AND entity_id=?",
            (cur.lastrowid,),
        ).fetchone()

    assert event["user_id"] == actor_id


def test_audit_events_show_actor_and_safe_metadata(tmp_path):
    from daftar_aqsat.services.users import UserService

    db = tmp_path / "audit-events.sqlite3"
    schema = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db, schema)
    users = UserService(db)
    actor_id = users.create("auditowner", "long-password-123", "owner")
    users.set_current_actor(actor_id)

    with connect(db) as conn:
        cur = conn.execute("INSERT INTO suppliers(name) VALUES(?)", ("مورد ظاهر",))
        supplier_id = cur.lastrowid

    events = users.audit_events()
    event = next(x for x in events if x["entity_type"] == "suppliers" and x["entity_id"] == supplier_id)
    assert event["username"] == "auditowner"
    assert event["action"] == "insert"
    assert "مورد ظاهر" not in event["details"]
    assert len(events) >= 1
