"""Payment collection with transactional installment balance updates."""
from __future__ import annotations
from pathlib import Path
import sqlite3

from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.core.local_time import (
    local_today, parse_business_datetime, validate_payment_method,
)
from daftar_aqsat.core.pagination import DEFAULT_PAGE_SIZE, Page, normalize_page
from daftar_aqsat.database.connection import connect, next_document_number, write_transaction


class PaymentValidationError(ValueError):
    pass


class PaymentService:
    def __init__(self, database_path: str | Path, actor=None):
        self.actor = actor
        self.database_path = Path(database_path)

    def collect(
        self, installment_id: int, amount_da: int,
        payment_method: str = "cash", payment_date: str | None = None,
        notes: str | None = None, external_reference: str | None = None,
    ) -> int:
        require(self.actor, "payments.collect")
        if not isinstance(amount_da, int) or amount_da <= 0:
            raise PaymentValidationError("مبلغ التحصيل يجب أن يكون أكبر من صفر.")
        try:
            validate_payment_method(payment_method)
            paid_at = parse_business_datetime(payment_date, "تاريخ التحصيل")
        except ValueError as exc:
            raise PaymentValidationError(str(exc)) from exc
        try:
            with write_transaction(self.database_path) as db:
                installment = db.execute(
                    """SELECT i.*, c.customer_id, c.contract_date,
                           c.status AS contract_status
                    FROM installments i JOIN contracts c ON c.id=i.contract_id
                    WHERE i.id=?""", (installment_id,)
                ).fetchone()
                if installment is None:
                    raise PaymentValidationError("القسط غير موجود.")
                if installment["status"] == "waived":
                    raise PaymentValidationError("هذا القسط معفى؛ لا تحصيل عليه.")
                if installment["contract_status"] != "active":
                    raise PaymentValidationError("لا يمكن التحصيل من عقد غير نشط.")
                if paid_at[:10] < installment["contract_date"]:
                    raise PaymentValidationError("تاريخ التحصيل لا يمكن أن يسبق تاريخ العقد.")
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
                receipt = next_document_number(
                    db, "payment_receipt", "REC", paid_at[:10].replace("-", ""))
                cur = db.execute(
                    """INSERT INTO payments
                    (contract_id, installment_id, customer_id, cash_session_id, receipt_number,
                     payment_date, amount_da, payment_method, notes, external_reference)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (installment["contract_id"], installment_id, installment["customer_id"],
                     cash_session_id, receipt, paid_at, amount_da, payment_method, notes,
                     (external_reference or "").strip() or None),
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

    _SEARCH_WHERE = """(?='%%' OR p.receipt_number LIKE ? OR cu.full_name LIKE ? OR c.contract_number LIKE ?)"""
    _FROM = """FROM payments p JOIN customers cu ON cu.id=p.customer_id
                LEFT JOIN contracts c ON c.id=p.contract_id
                LEFT JOIN installments i ON i.id=p.installment_id"""

    def count(self, search: str = "") -> int:
        require(self.actor, "payments.view")
        term = f"%{search.strip()}%"
        with connect(self.database_path) as db:
            return int(db.execute(
                f"SELECT COUNT(*) {self._FROM} WHERE {self._SEARCH_WHERE}",
                (term,) * 4).fetchone()[0])

    def list_page(self, search: str = "", page: int = 1,
                  page_size: int = DEFAULT_PAGE_SIZE) -> Page[dict]:
        total = self.count(search)
        current, size, offset = normalize_page(page, page_size, total)
        return Page(self.list(search, limit=size, offset=offset),
                    total, current, size)

    def list(self, search: str = "", limit: int = 500,
             offset: int = 0) -> list[dict]:
        require(self.actor, "payments.view")
        term = f"%{search.strip()}%"
        with connect(self.database_path) as db:
            rows = db.execute(
                f"""SELECT p.*, cu.full_name, c.contract_number, i.installment_no
                {self._FROM}
                WHERE {self._SEARCH_WHERE}
                ORDER BY p.payment_date DESC, p.id DESC LIMIT ? OFFSET ?""",
                (term, term, term, term,
                 max(1, min(limit, 1000)), max(0, offset)),
            ).fetchall()
        return [dict(row) for row in rows]

    def overdue_count(self) -> int:
        """Unpaid installments past due on active contracts (sidebar badge)."""
        require(self.actor, "payments.view")
        with connect(self.database_path) as db:
            return int(db.execute(
                """SELECT COUNT(*) FROM installments i
                   JOIN contracts c ON c.id=i.contract_id
                   WHERE c.status='active'
                     AND i.status NOT IN ('paid','waived')
                     AND i.due_date < ?""",
                (local_today().isoformat(),)).fetchone()[0])

    def due_installments(self, include_paid: bool = False, limit: int = 1000) -> list[dict]:
        require(self.actor, "payments.view")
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
        today = local_today().isoformat()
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
