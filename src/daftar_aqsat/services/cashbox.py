"""Daily cash drawer sessions and expense tracking."""
from datetime import datetime
from pathlib import Path

from daftar_aqsat.database.connection import connect


class CashboxError(ValueError):
    pass


class CashboxService:
    def __init__(self, database_path: str | Path):
        self.database_path = Path(database_path)

    def current_session(self):
        with connect(self.database_path) as db:
            row = db.execute(
                "SELECT * FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row else None

    def open_session(self, opening_balance_da: int) -> int:
        if not isinstance(opening_balance_da, int) or opening_balance_da < 0:
            raise CashboxError("رصيد الافتتاح يجب أن يكون صفراً أو أكثر.")
        with connect(self.database_path) as db:
            existing = db.execute(
                "SELECT id FROM cash_sessions WHERE status='open' LIMIT 1"
            ).fetchone()
            if existing:
                raise CashboxError("يوجد صندوق مفتوح بالفعل.")
            cur = db.execute(
                "INSERT INTO cash_sessions (opening_balance_da, status) VALUES (?, 'open')",
                (opening_balance_da,),
            )
            return int(cur.lastrowid)

    def add_expense(self, amount_da: int, category: str, description: str = "", expense_date: str | None = None) -> int:
        if not isinstance(amount_da, int) or amount_da <= 0:
            raise CashboxError("مبلغ المصروف يجب أن يكون أكبر من صفر.")
        if not category.strip():
            raise CashboxError("حدد تصنيف المصروف.")
        with connect(self.database_path) as db:
            session = db.execute(
                "SELECT id FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if session is None:
                raise CashboxError("افتح الصندوق قبل تسجيل المصروف.")
            cur = db.execute(
                """INSERT INTO expenses
                (cash_session_id, expense_date, category, description, amount_da)
                VALUES (?, ?, ?, ?, ?)""",
                (session["id"], expense_date or datetime.now().date().isoformat(),
                 category.strip(), description.strip(), amount_da),
            )
            return int(cur.lastrowid)

    def summary(self, session_id: int | None = None) -> dict:
        with connect(self.database_path) as db:
            session = (
                db.execute("SELECT * FROM cash_sessions WHERE id=?", (session_id,)).fetchone()
                if session_id else db.execute(
                    "SELECT * FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1"
                ).fetchone()
            )
            if session is None:
                raise CashboxError("لا توجد جلسة صندوق.")
            incoming = db.execute(
                """SELECT COALESCE(SUM(amount_da),0) AS total FROM payments
                WHERE cash_session_id=? AND payment_method='cash'""", (session["id"],)
            ).fetchone()["total"]
            pos_incoming = db.execute("SELECT COALESCE(SUM(amount_da),0) AS total FROM cash_sale_payments WHERE cash_session_id=? AND payment_method='cash'", (session["id"],)).fetchone()["total"]
            expenses = db.execute(
                "SELECT COALESCE(SUM(amount_da),0) AS total FROM expenses WHERE cash_session_id=?",
                (session["id"],),
            ).fetchone()["total"]
            refunds = db.execute("SELECT COALESCE(SUM(refund_amount_da),0) AS total FROM cash_sale_returns WHERE cash_session_id=? AND refund_method='cash'", (session["id"],)).fetchone()["total"]
            supplier_paid = db.execute(
                "SELECT COALESCE(SUM(amount_da),0) AS total FROM supplier_payments WHERE cash_session_id=? AND payment_method='cash'",
                (session["id"],),
            ).fetchone()["total"]
            incoming += pos_incoming
            expected = session["opening_balance_da"] + incoming - expenses - supplier_paid - refunds
            return {
                "session": dict(session), "cash_in_da": incoming,
                "expenses_da": expenses, "supplier_payments_da": supplier_paid,
                "cash_refunds_da": refunds, "expected_balance_da": expected,
            }

    def close_session(self, actual_balance_da: int) -> dict:
        if not isinstance(actual_balance_da, int) or actual_balance_da < 0:
            raise CashboxError("الرصيد الفعلي غير صالح.")
        with connect(self.database_path) as db:
            session = db.execute(
                "SELECT * FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if session is None:
                raise CashboxError("لا يوجد صندوق مفتوح لإغلاقه.")
            incoming = db.execute(
                """SELECT COALESCE(SUM(amount_da),0) AS total FROM payments
                WHERE cash_session_id=? AND payment_method='cash'""", (session["id"],)
            ).fetchone()["total"]
            pos_incoming = db.execute("SELECT COALESCE(SUM(amount_da),0) AS total FROM cash_sale_payments WHERE cash_session_id=? AND payment_method='cash'", (session["id"],)).fetchone()["total"]
            expenses = db.execute(
                "SELECT COALESCE(SUM(amount_da),0) AS total FROM expenses WHERE cash_session_id=?",
                (session["id"],),
            ).fetchone()["total"]
            refunds = db.execute("SELECT COALESCE(SUM(refund_amount_da),0) AS total FROM cash_sale_returns WHERE cash_session_id=? AND refund_method='cash'", (session["id"],)).fetchone()["total"]
            supplier_paid = db.execute(
                "SELECT COALESCE(SUM(amount_da),0) AS total FROM supplier_payments WHERE cash_session_id=? AND payment_method='cash'",
                (session["id"],),
            ).fetchone()["total"]
            incoming += pos_incoming
            expected = session["opening_balance_da"] + incoming - expenses - supplier_paid - refunds
            difference = actual_balance_da - expected
            db.execute(
                """UPDATE cash_sessions SET closed_at=?, expected_balance_da=?,
                actual_balance_da=?, difference_da=?, status='closed' WHERE id=?""",
                (datetime.now().isoformat(sep=" ", timespec="seconds"),
                 expected, actual_balance_da, difference, session["id"]),
            )
            return {
                "session_id": session["id"], "opening_balance_da": session["opening_balance_da"],
                "cash_in_da": incoming, "expenses_da": expenses,
                "supplier_payments_da": supplier_paid, "cash_refunds_da": refunds,
                "expected_balance_da": expected, "actual_balance_da": actual_balance_da,
                "difference_da": difference,
            }
