from pathlib import Path
from daftar_aqsat.database.connection import initialize_database,connect
from daftar_aqsat.services.users import UserService


def test_passwords_are_hashed_and_login_validates(tmp_path):
    db=tmp_path/"users.sqlite3"
    initialize_database(db,Path(__file__).parents[1]/"src"/"daftar_aqsat"/"database"/"schema.sql")
    service=UserService(db); uid=service.create("owneruser","long-password-123","owner")
    assert service.authenticate("owneruser","wrong-password") is None
    assert service.authenticate("owneruser","long-password-123")["id"]==uid
    with connect(db) as conn:
        stored=conn.execute("SELECT password_hash FROM users WHERE id=?",(uid,)).fetchone()[0]
    assert stored!="long-password-123" and stored.startswith("$argon2")


def test_only_active_owner_cannot_be_disabled(tmp_path):
    db=tmp_path/"owners.sqlite3"
    initialize_database(db,Path(__file__).parents[1]/"src"/"daftar_aqsat"/"database"/"schema.sql")
    service=UserService(db)
    owner_id=service.create("singleowner","long-password-123","owner")
    try:
        service.set_active(owner_id,False)
    except ValueError as exc:
        assert "المالك الوحيد" in str(exc)
    else:
        raise AssertionError("The only active owner must not be disabled")
    assert service.authenticate("singleowner","long-password-123") is not None
