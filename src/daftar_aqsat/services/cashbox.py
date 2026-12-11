"""Daily cash drawer sessions and expense tracking."""
from pathlib import Path

import sqlite3

from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.core.local_time import local_now_str, parse_business_date
from daftar_aqsat.database.connection import connect, write_transaction


class CashboxError(ValueError):
    pass


def blind_count_difference(actual_balance_da: int,
                           expected_balance_da: int) -> int:
    """Difference revealed only AFTER the blind count is entered."""
    return int(actual_balance_da) - int(expected_balance_da)


def blind_count_needs_confirmation(actual_balance_da: int,
                                   expected_balance_da: int) -> bool:
    return blind_count_difference(
        actual_balance_da, expected_balance_da) != 0


class CashboxService:
    def __init__(self, database_path: str | Path, actor=None):
        self.actor = actor
        self.database_path = Path(database_path)

    def current_session(self):
        require(self.actor, "cashbox.view")
        with connect(self.database_path) as db:
            row = db.execute(
                "SELECT * FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row else None

    def open_session(self, opening_balance_da: int) -> int:
        require(self.actor, "cashbox.operate")
        if not isinstance(opening_balance_da, int) or opening_balance_da < 0:
            raise CashboxError("رصيد الافتتاح يجب أن يكون صفراً أو أكثر.")
        try:
            with write_transaction(self.database_path) as db:
                existing = db.execute(
                    "SELECT id FROM cash_sessions WHERE status='open' LIMIT 1"
                ).fetchone()
                if existing:
                    raise CashboxError("يوجد صندوق مفتوح بالفعل.")
                cur = db.execute(
                    """INSERT INTO cash_sessions
                       (opened_at, opening_balance_da, status, opened_by)
                       VALUES (?, ?, 'open', ?)""",
                    (local_now_str(), opening_balance_da,
                     self.actor.id if self.actor else None),
                )
                return int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise CashboxError("يوجد صندوق مفتوح بالفعل.") from exc

    def add_expense(self, amount_da: int, category: str, description: str = "", expense_date: str | None = None) -> int:
        require(self.actor, "expenses.create")
        if not isinstance(amount_da, int) or amount_da <= 0:
            raise CashboxError("مبلغ المصروف يجب أن يكون أكبر من صفر.")
        if not category.strip():
            raise CashboxError("حدد تصنيف المصروف.")
        try:
            spent_on = parse_business_date(expense_date, "تاريخ المصروف")
        except ValueError as exc:
            raise CashboxError(str(exc)) from exc
        with write_transaction(self.database_path) as db:
            session = db.execute(
                "SELECT id FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if session is None:
                raise CashboxError("افتح الصندوق قبل تسجيل المصروف.")
            cur = db.execute(
                """INSERT INTO expenses
                (cash_session_id, expense_date, category, description, amount_da)
                VALUES (?, ?, ?, ?, ?)""",
                (session["id"], spent_on.isoformat(),
                 category.strip(), description.strip(), amount_da),
            )
            return int(cur.lastrowid)

    def summary(self, session_id: int | None = None) -> dict:
        require(self.actor, "cashbox.view")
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
        require(self.actor, "cashbox.operate")
        if not isinstance(actual_balance_da, int) or actual_balance_da < 0:
            raise CashboxError("الرصيد الفعلي غير صالح.")
        with write_transaction(self.database_path) as db:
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
                actual_balance_da=?, difference_da=?, status='closed',
                closed_by=? WHERE id=?""",
                (local_now_str(),
                 expected, actual_balance_da, difference,
                 self.actor.id if self.actor else None, session["id"]),
            )
            return {
                "session_id": session["id"], "opening_balance_da": session["opening_balance_da"],
                "cash_in_da": incoming, "expenses_da": expenses,
                "supplier_payments_da": supplier_paid, "cash_refunds_da": refunds,
                "expected_balance_da": expected, "actual_balance_da": actual_balance_da,
                "difference_da": difference,
            }
