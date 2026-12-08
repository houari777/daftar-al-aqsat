"""Payment collection with transactional installment balance updates."""
from __future__ import annotations
from pathlib import Path
import sqlite3
from datetime import datetime

from daftar_aqsat.database.connection import connect


class PaymentValidationError(ValueError):
    pass


class PaymentService:
    def __init__(self, database_path: str | Path):
        self.database_path = Path(database_path)

    def collect(
        self, installment_id: int, amount_da: int,
        payment_method: str = "cash", payment_date: str | None = None,
        notes: str | None = None,
    ) -> int:
        if not isinstance(amount_da, int) or amount_da <= 0:
            raise PaymentValidationError("مبلغ التحصيل يجب أن يكون أكبر من صفر.")
        if payment_method not in {"cash", "bank_transfer", "cheque", "other"}:
            raise PaymentValidationError("طريقة الدفع غير صالحة.")
        try:
            paid_at = datetime.fromisoformat(payment_date).isoformat(sep=" ") if payment_date else datetime.now().isoformat(sep=" ", timespec="seconds")
        except ValueError as exc:
            raise PaymentValidationError("تاريخ التحصيل غير صالح.") from exc
        try:
            with connect(self.database_path) as db:
                installment = db.execute(
                    """SELECT i.*, c.customer_id, c.status AS contract_status
                    FROM installments i JOIN contracts c ON c.id=i.contract_id
                    WHERE i.id=?""", (installment_id,)
                ).fetchone()
                if installment is None:
                    raise PaymentValidationError("القسط غير موجود.")
                if installment["contract_status"] != "active":
                    raise PaymentValidationError("لا يمكن التحصيل من عقد غير نشط.")
                already_paid = db.execute(
                    "SELECT COALESCE(SUM(amount_da),0) AS total FROM payments WHERE installment_id=?",
                    (installment_id,),
                ).fetchone()["total"]
                balance = installment["amount_due_da"] - already_paid
                if balance <= 0:
                    raise PaymentValidationError("هذا القسط مسدد بالكامل.")
                if amount_da > balance:
                    raise PaymentValidationError(f"المبلغ يتجاوز المتبقي للقسط ({balance:,} دج).")
                cash_session_id = None
                if payment_method == "cash":
                    cash_session = db.execute(
                        "SELECT id FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1"
                    ).fetchone()
                    if cash_session is None:
                        raise PaymentValidationError("افتح الصندوق قبل تسجيل تحصيل نقدي.")
                    cash_session_id = cash_session["id"]
                sequence = db.execute(
                    "SELECT COUNT(*)+1 AS n FROM payments"
                ).fetchone()["n"]
                receipt = f"REC-{datetime.now():%Y%m%d}-{sequence:06d}"
                cur = db.execute(
                    """INSERT INTO payments
                    (contract_id, installment_id, customer_id, cash_session_id, receipt_number,
                     payment_date, amount_da, payment_method, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (installment["contract_id"], installment_id, installment["customer_id"],
                     cash_session_id, receipt, paid_at, amount_da, payment_method, notes),
                )
                new_paid = already_paid + amount_da
                status = "paid" if new_paid == installment["amount_due_da"] else "partial"
                db.execute("UPDATE installments SET status=? WHERE id=?", (status, installment_id))
                remaining = db.execute(
                    """SELECT COUNT(*) AS n FROM installments
                    WHERE contract_id=? AND status<>'paid' AND status<>'waived'""",
                    (installment["contract_id"],),
                ).fetchone()["n"]
                if remaining == 0:
                    db.execute(
                        "UPDATE contracts SET status='completed' WHERE id=?",
                        (installment["contract_id"],),
                    )
                return int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise PaymentValidationError("تعذر تسجيل التحصيل بسبب تعارض في البيانات.") from exc

    def list(self, search: str = "", limit: int = 500) -> list[dict]:
        term = f"%{search.strip()}%"
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT p.*, cu.full_name, c.contract_number, i.installment_no
                FROM payments p JOIN customers cu ON cu.id=p.customer_id
                LEFT JOIN contracts c ON c.id=p.contract_id
                LEFT JOIN installments i ON i.id=p.installment_id
                WHERE (?='%%' OR p.receipt_number LIKE ? OR cu.full_name LIKE ? OR c.contract_number LIKE ?)
                ORDER BY p.payment_date DESC, p.id DESC LIMIT ?""",
                (term, term, term, term, max(1, min(limit, 1000))),
            ).fetchall()
        return [dict(row) for row in rows]

    def due_installments(self, include_paid: bool = False, limit: int = 1000) -> list[dict]:
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT i.*, c.contract_number, cu.full_name, cu.phone,
                   COALESCE((SELECT SUM(p.amount_da) FROM payments p
                     WHERE p.installment_id=i.id),0) AS paid_da
                FROM installments i JOIN contracts c ON c.id=i.contract_id
                JOIN customers cu ON cu.id=c.customer_id
                WHERE c.status='active' AND (?=1 OR i.status NOT IN ('paid','waived'))
                ORDER BY i.due_date, c.contract_number LIMIT ?""",
                (int(include_paid), max(1, min(limit, 2000))),
            ).fetchall()
        result = []
        today = datetime.now().date().isoformat()
        for row in rows:
            item = dict(row)
            item["remaining_da"] = item["amount_due_da"] - item["paid_da"]
            item["display_status"] = (
                "مسدد" if item["remaining_da"] <= 0 else
                "متأخر" if item["due_date"] < today else
                "جزئي" if item["paid_da"] else "مستحق"
            )
            result.append(item)
        return result
