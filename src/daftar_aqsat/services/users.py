"""Local user accounts, Argon2 password hashes and audit events."""
from pathlib import Path
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError
from daftar_aqsat.database.connection import connect


class UserService:
    ROLES={"owner","manager","cashier","viewer"}
    def __init__(self,database_path):
        self.database_path=Path(database_path); self.hasher=PasswordHasher()

    def count(self):
        with connect(self.database_path) as db:return db.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def create(self,username,password,role="owner"):
        username=username.strip()
        if len(username)<3:raise ValueError("اسم المستخدم يجب أن يتكون من 3 أحرف على الأقل.")
        if len(password)<10:raise ValueError("كلمة المرور يجب أن تتكون من 10 أحرف على الأقل.")
        if role not in self.ROLES:raise ValueError("الدور غير صالح.")
        with connect(self.database_path) as db:
            cur=db.execute("INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                (username,self.hasher.hash(password),role))
            return int(cur.lastrowid)

    def authenticate(self,username,password):
        with connect(self.database_path) as db:
            user=db.execute("SELECT * FROM users WHERE username=? AND active=1",(username.strip(),)).fetchone()
        if user is None:return None
        try:self.hasher.verify(user["password_hash"],password)
        except (VerifyMismatchError,VerificationError):return None
        return {k:user[k] for k in ("id","username","role","active")}

    def list(self):
        with connect(self.database_path) as db:
            return [dict(x) for x in db.execute("SELECT id,username,role,active,created_at FROM users ORDER BY id")]

    def set_active(self,user_id,active):
        with connect(self.database_path) as db:
            target = db.execute("SELECT role, active FROM users WHERE id=?", (user_id,)).fetchone()
            if target is None:
                raise LookupError("المستخدم غير موجود.")
            if not active and target["role"] == "owner" and target["active"]:
                owners = db.execute(
                    "SELECT COUNT(*) FROM users WHERE role='owner' AND active=1"
                ).fetchone()[0]
                if owners <= 1:
                    raise ValueError("لا يمكن تعطيل حساب المالك الوحيد النشط.")
            db.execute("UPDATE users SET active=? WHERE id=?", (int(bool(active)), user_id))

    def set_current_actor(self, user_id):
        """Set the authenticated user recorded by automatic SQLite audit triggers."""
        with connect(self.database_path) as db:
            if user_id is not None:
                exists = db.execute("SELECT 1 FROM users WHERE id=? AND active=1", (user_id,)).fetchone()
                if exists is None:
                    raise LookupError("حساب المستخدم غير موجود أو معطل.")
            db.execute(
                "INSERT INTO audit_context(id,user_id) VALUES(1,?) "
                "ON CONFLICT(id) DO UPDATE SET user_id=excluded.user_id",
                (user_id,),
            )

    def audit_events(self, limit=500):
        """Return recent audit metadata without exposing passwords or document contents."""
        limit = max(1, min(int(limit), 2000))
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT a.id, a.created_at, a.action, a.entity_type, a.entity_id,
                          a.details, COALESCE(u.username, 'غير محدد') AS username
                   FROM audit_log a
                   LEFT JOIN users u ON u.id=a.user_id
                   ORDER BY a.id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def audit(self,user_id,action,entity_type,entity_id=None,details=""):
        with connect(self.database_path) as db:
            db.execute("INSERT INTO audit_log(user_id,action,entity_type,entity_id,details) VALUES(?,?,?,?,?)",
                (user_id,action,entity_type,entity_id,details))
