"""Installment contract creation with atomic stock reservation and schedules."""
from __future__ import annotations
from calendar import monthrange
from datetime import date, datetime
from pathlib import Path
import sqlite3

from daftar_aqsat.database.connection import connect


class ContractValidationError(ValueError):
    pass


def add_months(value: date, months: int) -> date:
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, monthrange(year, month)[1])
    return date(year, month, day)


class ContractService:
    def __init__(self, database_path: str | Path):
        self.database_path = Path(database_path)

    def create(
        self, customer_id: int, product_id: int, quantity: int,
        down_payment_da: int, installment_count: int,
        first_due_date: str, contract_date: str | None = None,
        notes: str | None = None,
    ) -> int:
        if not all(isinstance(v, int) for v in (customer_id, product_id, quantity, down_payment_da, installment_count)):
            raise ContractValidationError("المدخلات الرقمية غير صحيحة.")
        if customer_id <= 0 or product_id <= 0 or quantity <= 0:
            raise ContractValidationError("اختر زبوناً ومنتجاً وأدخل كمية صحيحة.")
        if down_payment_da < 0 or installment_count < 1 or installment_count > 120:
            raise ContractValidationError("المقدم أو عدد الأقساط غير صالح.")
        try:
            first_due = date.fromisoformat(first_due_date)
            signed_date = date.fromisoformat(contract_date) if contract_date else date.today()
        except ValueError as exc:
            raise ContractValidationError("تاريخ العقد أو أول قسط غير صالح.") from exc
        if first_due < signed_date:
            raise ContractValidationError("تاريخ أول قسط لا يمكن أن يسبق تاريخ العقد.")

        try:
            with connect(self.database_path) as db:
                customer = db.execute(
                    "SELECT id FROM customers WHERE id=?", (customer_id,)
                ).fetchone()
                product = db.execute(
                    "SELECT * FROM products WHERE id=? AND active=1", (product_id,)
                ).fetchone()
                if customer is None:
                    raise ContractValidationError("الزبون غير موجود.")
                if product is None:
                    raise ContractValidationError("المنتج غير موجود أو غير نشط.")
                if product["quantity_on_hand"] < quantity:
                    raise ContractValidationError("المخزون لا يكفي للكمية المطلوبة.")
                total = int(product["installment_price_da"]) * quantity
                if total <= 0:
                    raise ContractValidationError("حدد سعر البيع بالتقسيط للمنتج أولاً.")
                if down_payment_da >= total:
                    raise ContractValidationError("المقدم يجب أن يكون أقل من إجمالي العقد.")
                financed = total - down_payment_da
                base, remainder = divmod(financed, installment_count)
                monthly = base
                code_row = db.execute(
                    "SELECT COALESCE(MAX(id),0)+1 AS n FROM contracts"
                ).fetchone()
                number = f"CTR-{signed_date:%Y%m}-{code_row['n']:06d}"
                cur = db.execute(
                    """INSERT INTO contracts
                    (contract_number, customer_id, contract_date, total_price_da,
                     down_payment_da, financed_amount_da, installment_count,
                     monthly_installment_da, status, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)""",
                    (number, customer_id, signed_date.isoformat(), total,
                     down_payment_da, financed, installment_count, monthly, notes),
                )
                contract_id = int(cur.lastrowid)
                db.execute(
                    """INSERT INTO contract_items
                    (contract_id, product_id, description, quantity, unit_price_da, unit_cost_da)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                    (contract_id, product_id, product["name"], quantity,
                     product["installment_price_da"], product["purchase_price_da"]),
                )
                db.execute(
                    "UPDATE products SET quantity_on_hand=quantity_on_hand-? WHERE id=?",
                    (quantity, product_id),
                )
                db.execute(
                    """INSERT INTO stock_movements
                    (product_id, movement_type, quantity_change, reference_type, reference_id, notes)
                    VALUES (?, 'sale', ?, 'contract', ?, ?)""",
                    (product_id, -quantity, contract_id, f"عقد {number}"),
                )
                for index in range(installment_count):
                    amount = base + (1 if index < remainder else 0)
                    due = add_months(first_due, index)
                    db.execute(
                        """INSERT INTO installments
                        (contract_id, installment_no, due_date, amount_due_da, status)
                        VALUES (?, ?, ?, ?, 'pending')""",
                        (contract_id, index + 1, due.isoformat(), amount),
                    )
                # The down payment is recorded as a payment too, so contract
                # balances, receipts and the cash ledger can reconcile later.
                if down_payment_da:
                    cash_session = db.execute(
                        "SELECT id FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1"
                    ).fetchone()
                    if cash_session is None:
                        raise ContractValidationError("افتح الصندوق قبل إنشاء عقد يتضمن مقدماً نقدياً.")
                    receipt_seq = db.execute("SELECT COUNT(*)+1 AS n FROM payments").fetchone()["n"]
                    db.execute(
                        """INSERT INTO payments
                        (contract_id, customer_id, cash_session_id, receipt_number, payment_date,
                         amount_da, payment_method, notes)
                        VALUES (?, ?, ?, ?, ?, ?, 'cash', ?)""",
                        (contract_id, customer_id, cash_session["id"],
                         f"REC-{datetime.now():%Y%m%d}-{receipt_seq:06d}",
                         datetime.now().isoformat(sep=" ", timespec="seconds"),
                         down_payment_da, "دفعة أولى عند إنشاء العقد"),
                    )
                return contract_id
        except sqlite3.IntegrityError as exc:
            raise ContractValidationError("تعذر حفظ العقد بسبب تعارض في البيانات.") from exc

    def list(self, search: str = "", status: str | None = None, limit: int = 500) -> list[dict]:
        term = f"%{search.strip()}%"
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT c.*, cu.full_name, cu.customer_code,
                   COALESCE((SELECT SUM(i.amount_due_da) FROM installments i
                     WHERE i.contract_id=c.id AND i.status<>'waived'),0) AS scheduled_da,
                   COALESCE((SELECT SUM(p.amount_da) FROM payments p
                     WHERE p.contract_id=c.id),0) AS paid_da
                FROM contracts c JOIN customers cu ON cu.id=c.customer_id
                WHERE (?='%%' OR c.contract_number LIKE ? OR cu.full_name LIKE ?)
                  AND (? IS NULL OR c.status=?)
                ORDER BY c.id DESC LIMIT ?""",
                (term, term, term, status, status, max(1, min(limit, 1000))),
            ).fetchall()
        return [dict(row) for row in rows]

    def installments(self, contract_id: int) -> list[dict]:
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT i.*,
                   COALESCE((SELECT SUM(p.amount_da) FROM payments p
                     WHERE p.installment_id=i.id),0) AS paid_da
                FROM installments i WHERE i.contract_id=?
                ORDER BY i.installment_no""", (contract_id,)
            ).fetchall()
        return [dict(row) for row in rows]
