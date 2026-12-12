"""Local user accounts, Argon2 hashes, login lockout and audit events."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError

from daftar_aqsat.core.local_time import local_now, local_now_str
from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.database.connection import connect
from daftar_aqsat.services.audit import record_audit

MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15


class AccountLockedError(ValueError):
    """Raised while an account is temporarily locked after failures."""


class UserService:
    ROLES = {"owner", "manager", "cashier", "viewer"}

    def __init__(self, database_path, actor: Actor | None = None):
        self.database_path = Path(database_path)
        self.actor = actor
        self.hasher = PasswordHasher()

    def count(self):
        with connect(self.database_path) as db:
            return db.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def create(self, username, password, role="owner"):
        # First-run owner creation has no actor yet; afterwards only an
        # owner may create accounts.
        if self.count() > 0:
            require(self.actor, "users.manage")
        username = username.strip()
        if len(username) < 3:
            raise ValueError("اسم المستخدم يجب أن يتكون من 3 أحرف على الأقل.")
        if len(password) < 10:
            raise ValueError("كلمة المرور يجب أن تتكون من 10 أحرف على الأقل.")
        if role not in self.ROLES:
            raise ValueError("الدور غير صالح.")
        with connect(self.database_path) as db:
            cur = db.execute(
                "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                (username, self.hasher.hash(password), role))
            user_id = int(cur.lastrowid)
            record_audit(db, self.actor, "user_created", "users", user_id,
                         f"إنشاء حساب {username}", after=f"الدور: {role}")
            db.commit()
            return user_id

    def authenticate(self, username, password, now: datetime | None = None):
        """Return the user dict, None on bad credentials.

        After MAX_FAILED_LOGINS consecutive failures the account locks
        for LOCKOUT_MINUTES; failures and lockouts are audited (never
        with the attempted password).
        """
        moment = now or local_now()
        name = username.strip()
        with connect(self.database_path) as db:
            user = db.execute(
                "SELECT * FROM users WHERE username=? AND active=1",
                (name,)).fetchone()
            if user is None:
                record_audit(db, None, "login_failed", "user", None,
                             f"محاولة دخول فاشلة لاسم غير معروف: {name}")
                db.commit()
                return None
            locked_until = user["locked_until"] if "locked_until" in user.keys() else None
            if locked_until and locked_until > moment.strftime("%Y-%m-%d %H:%M:%S"):
                record_audit(db, Actor(user["id"], name, user["role"]),
                             "login_locked", "user", user["id"],
                             f"محاولة دخول أثناء القفل حتى {locked_until}")
                db.commit()
                raise AccountLockedError(
                    f"الحساب مقفل مؤقتًا بسبب محاولات فاشلة. "
                    f"حاول بعد {locked_until}.")
            try:
                self.hasher.verify(user["password_hash"], password)
            except (VerifyMismatchError, VerificationError):
                failures = int(user["failed_login_count"] or 0) + 1
                lock = None
                if failures >= MAX_FAILED_LOGINS:
                    lock = (moment + timedelta(minutes=LOCKOUT_MINUTES)
                            ).strftime("%Y-%m-%d %H:%M:%S")
                db.execute(
                    "UPDATE users SET failed_login_count=?, locked_until=? "
                    "WHERE id=?", (failures, lock, user["id"]))
                record_audit(
                    db, Actor(user["id"], name, user["role"]),
                    "login_failed", "user", user["id"],
                    f"كلمة مرور غير صحيحة (محاولة {failures})"
                    + (f"؛ قُفل الحساب حتى {lock}" if lock else ""))
                db.commit()
                if lock:
                    raise AccountLockedError(
                        f"قُفل الحساب مؤقتًا بعد {failures} محاولات فاشلة. "
                        f"حاول بعد {lock}.")
                return None
            db.execute(
                "UPDATE users SET failed_login_count=0, locked_until=NULL "
                "WHERE id=?", (user["id"],))
            db.commit()
        return {k: user[k] for k in ("id", "username", "role", "active")}

    def change_password(self, user_id, current_password, new_password):
        """Any signed-in user may change their own password."""
        if self.actor is not None and self.actor.id != user_id:
            require(self.actor, "users.manage")
        if len(new_password) < 10:
            raise ValueError("كلمة المرور يجب أن تتكون من 10 أحرف على الأقل.")
        with connect(self.database_path) as db:
            user = db.execute(
                "SELECT * FROM users WHERE id=? AND active=1",
                (user_id,)).fetchone()
            if user is None:
                raise LookupError("المستخدم غير موجود.")
            try:
                self.hasher.verify(user["password_hash"], current_password)
            except (VerifyMismatchError, VerificationError) as exc:
                record_audit(db, Actor(user_id, user["username"], user["role"]),
                             "password_change_failed", "user", user_id,
                             "كلمة المرور الحالية غير صحيحة")
                db.commit()
                raise ValueError("كلمة المرور الحالية غير صحيحة.") from exc
            db.execute(
                "UPDATE users SET password_hash=?, failed_login_count=0, "
                "locked_until=NULL WHERE id=?",
                (self.hasher.hash(new_password), user_id))
            record_audit(db, Actor(user_id, user["username"], user["role"]),
                         "password_changed", "user", user_id,
                         "تغيير كلمة المرور")
            db.commit()

    def list(self):
        require(self.actor, "users.manage")
        with connect(self.database_path) as db:
            return [dict(x) for x in db.execute(
                "SELECT id,username,role,active,created_at FROM users ORDER BY id")]

    def set_active(self, user_id, active):
        require(self.actor, "users.manage")
        with connect(self.database_path) as db:
            target = db.execute(
                "SELECT username, role, active FROM users WHERE id=?",
                (user_id,)).fetchone()
            if target is None:
                raise LookupError("المستخدم غير موجود.")
            if not active and target["role"] == "owner" and target["active"]:
                owners = db.execute(
                    "SELECT COUNT(*) FROM users WHERE role='owner' AND active=1"
                ).fetchone()[0]
                if owners <= 1:
                    raise ValueError("لا يمكن تعطيل حساب المالك الوحيد النشط.")
            db.execute("UPDATE users SET active=? WHERE id=?",
                       (int(bool(active)), user_id))
            record_audit(db, self.actor,
                         "user_activated" if active else "user_deactivated",
                         "users", user_id,
                         f"{'تفعيل' if active else 'تعطيل'} حساب {target['username']}",
                         before=f"نشط={target['active']}",
                         after=f"نشط={int(bool(active))}")
            db.commit()

    def set_current_actor(self, user_id):
        """Set/clear the authenticated user recorded by audit triggers."""
        with connect(self.database_path) as db:
            if user_id is not None:
                exists = db.execute(
                    "SELECT 1 FROM users WHERE id=? AND active=1",
                    (user_id,)).fetchone()
                if exists is None:
                    raise LookupError("حساب المستخدم غير موجود أو معطل.")
            db.execute(
                "INSERT INTO audit_context(id,user_id) VALUES(1,?) "
                "ON CONFLICT(id) DO UPDATE SET user_id=excluded.user_id",
                (user_id,))
            db.commit()

    def clear_current_actor(self):
        self.set_current_actor(None)

    def audit_events(self, limit=500):
        """Recent audit metadata; owner only, no secrets/document content."""
        require(self.actor, "audit.view")
        limit = max(1, min(int(limit), 2000))
        with connect(self.database_path) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(audit_log)")}
            extra = (", a.before_value, a.after_value"
                     if {"before_value", "after_value"} <= columns else
                     ", NULL AS before_value, NULL AS after_value")
            rows = db.execute(
                f"""SELECT a.id, a.created_at, a.action, a.entity_type,
                           a.entity_id, a.details{extra},
                           COALESCE(u.username, 'غير محدد') AS username
                    FROM audit_log a
                    LEFT JOIN users u ON u.id=a.user_id
                    ORDER BY a.id DESC LIMIT ?""",
                (limit,)).fetchall()
        return [dict(row) for row in rows]

    def audit(self, user_id, action, entity_type, entity_id=None, details="",
              before=None, after=None):
        actor = Actor(user_id, "", "") if user_id else None
        with connect(self.database_path) as db:
            record_audit(db, actor, action, entity_type, entity_id, details,
                         before=before, after=after)
            db.commit()
