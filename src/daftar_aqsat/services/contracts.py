"""Installment contract creation with atomic stock reservation and schedules."""
from __future__ import annotations
from calendar import monthrange
from datetime import date
from pathlib import Path
import sqlite3

from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.core.local_time import (
    local_now_str, parse_business_date, validate_payment_method,
)
from daftar_aqsat.core.pagination import DEFAULT_PAGE_SIZE, Page, normalize_page
from daftar_aqsat.database.connection import connect, next_document_number, write_transaction


class ContractValidationError(ValueError):
    pass


def add_months(value: date, months: int) -> date:
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, monthrange(year, month)[1])
    return date(year, month, day)


class ContractService:
    def __init__(self, database_path: str | Path, actor=None):
        self.actor = actor
        self.database_path = Path(database_path)

    def create(
        self, customer_id: int, product_id: int, quantity: int,
        down_payment_da: int, installment_count: int,
        first_due_date: str, contract_date: str | None = None,
        notes: str | None = None, down_payment_method: str = "cash",
    ) -> int:
        require(self.actor, "contracts.create")
        if not all(isinstance(v, int) for v in (customer_id, product_id, quantity, down_payment_da, installment_count)):
            raise ContractValidationError("المدخلات الرقمية غير صحيحة.")
        if customer_id <= 0 or product_id <= 0 or quantity <= 0:
            raise ContractValidationError("اختر زبوناً ومنتجاً وأدخل كمية صحيحة.")
        if down_payment_da < 0 or installment_count < 1 or installment_count > 120:
            raise ContractValidationError("المقدم أو عدد الأقساط غير صالح.")
        try:
            validate_payment_method(down_payment_method)
            signed_date = parse_business_date(contract_date, "تاريخ العقد")
            first_due = parse_business_date(
                first_due_date, "تاريخ أول قسط", allow_future=True)
        except ValueError as exc:
            raise ContractValidationError(str(exc)) from exc
        if first_due < signed_date:
            raise ContractValidationError("تاريخ أول قسط لا يمكن أن يسبق تاريخ العقد.")
        if first_due > add_months(signed_date, 60):
            raise ContractValidationError(
                "تاريخ أول قسط بعيد بشكل غير منطقي (أكثر من خمس سنوات بعد العقد).")

        try:
            with write_transaction(self.database_path) as db:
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
                if financed < installment_count:
                    raise ContractValidationError(
                        "المبلغ المموّل أقل من عدد الأقساط، فينتج أقساط بقيمة صفر. "
                        "قلّل عدد الأقساط حتى يكون كل قسط دينارًا واحدًا على الأقل."
                    )
                base, remainder = divmod(financed, installment_count)
                monthly = base
                number = next_document_number(
                    db, "contract", "CTR", signed_date.strftime("%Y%m"))
                cur = db.execute(
                    """INSERT INTO contracts
                    (contract_number, customer_id, contract_date, total_price_da,
                     down_payment_da, down_payment_method, financed_amount_da,
                     installment_count, monthly_installment_da, status, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)""",
                    (number, customer_id, signed_date.isoformat(), total,
                     down_payment_da, down_payment_method, financed,
                     installment_count, monthly, notes),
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
                    (product_id, movement_date, movement_type, quantity_change,
                     reference_type, reference_id, notes)
                    VALUES (?, ?, 'sale', ?, 'contract', ?, ?)""",
                    (product_id, local_now_str(), -quantity, contract_id,
                     f"عقد {number}"),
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
                    cash_session_id = None
                    if down_payment_method == "cash":
                        cash_session = db.execute(
                            "SELECT id FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1"
                        ).fetchone()
                        if cash_session is None:
                            raise ContractValidationError("افتح الصندوق قبل إنشاء عقد يتضمن مقدماً نقدياً.")
                        cash_session_id = cash_session["id"]
                    now = local_now_str()
                    receipt = next_document_number(
                        db, "payment_receipt", "REC", now[:10].replace("-", ""))
                    db.execute(
                        """INSERT INTO payments
                        (contract_id, customer_id, cash_session_id, receipt_number, payment_date,
                         amount_da, payment_method, notes)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (contract_id, customer_id, cash_session_id, receipt, now,
                         down_payment_da, down_payment_method,
                         "دفعة أولى عند إنشاء العقد"),
                    )
                return contract_id
        except sqlite3.IntegrityError as exc:
            raise ContractValidationError("تعذر حفظ العقد بسبب تعارض في البيانات.") from exc

    _SEARCH_WHERE = """(?='%%' OR c.contract_number LIKE ? OR cu.full_name LIKE ?)
                  AND (? IS NULL OR c.status=?)"""

    def count(self, search: str = "", status: str | None = None) -> int:
        require(self.actor, "contracts.view")
        term = f"%{search.strip()}%"
        with connect(self.database_path) as db:
            return int(db.execute(
                f"""SELECT COUNT(*) FROM contracts c
                    JOIN customers cu ON cu.id=c.customer_id
                    WHERE {self._SEARCH_WHERE}""",
                (term, term, term, status, status)).fetchone()[0])

    def list_page(self, search: str = "", status: str | None = None,
                  page: int = 1, page_size: int = DEFAULT_PAGE_SIZE) -> Page[dict]:
        total = self.count(search, status)
        current, size, offset = normalize_page(page, page_size, total)
        return Page(self.list(search, status, limit=size, offset=offset),
                    total, current, size)

    def list(self, search: str = "", status: str | None = None,
             limit: int = 500, offset: int = 0) -> list[dict]:
        require(self.actor, "contracts.view")
        term = f"%{search.strip()}%"
        with connect(self.database_path) as db:
            rows = db.execute(
                f"""SELECT c.*, cu.full_name, cu.customer_code,
                   COALESCE((SELECT SUM(i.amount_due_da) FROM installments i
                     WHERE i.contract_id=c.id AND i.status<>'waived'),0) AS scheduled_da,
                   COALESCE((SELECT SUM(p.amount_da) FROM payments p
                     WHERE p.contract_id=c.id),0) AS paid_da
                FROM contracts c JOIN customers cu ON cu.id=c.customer_id
                WHERE {self._SEARCH_WHERE}
                ORDER BY c.id DESC LIMIT ? OFFSET ?""",
                (term, term, term, status, status,
                 max(1, min(limit, 1000)), max(0, offset)),
            ).fetchall()
        return [dict(row) for row in rows]

    def preview(self, customer_id: int, product_id: int, quantity: int,
                down_payment_da: int, installment_count: int,
                first_due_date: str) -> dict:
        """Figures shown before a contract exists; writes nothing.

        Affordability is included when the actor may see salary data and
        three confirmed slips exist; otherwise ``affordability`` is None
        with an Arabic reason instead of failing the whole preview.
        """
        require(self.actor, "contracts.create")
        if quantity <= 0 or down_payment_da < 0 or not 1 <= installment_count <= 120:
            raise ContractValidationError("الكمية أو المقدم أو عدد الأقساط غير صالح.")
        try:
            first_due = parse_business_date(
                first_due_date, "تاريخ أول قسط", allow_future=True)
        except ValueError as exc:
            raise ContractValidationError(str(exc)) from exc
        with connect(self.database_path) as db:
            customer = db.execute(
                "SELECT full_name FROM customers WHERE id=?",
                (customer_id,)).fetchone()
            product = db.execute(
                "SELECT * FROM products WHERE id=? AND active=1",
                (product_id,)).fetchone()
        if customer is None:
            raise ContractValidationError("الزبون غير موجود.")
        if product is None:
            raise ContractValidationError("المنتج غير موجود أو غير نشط.")
        total = int(product["installment_price_da"]) * quantity
        if total <= 0:
            raise ContractValidationError("حدد سعر البيع بالتقسيط للمنتج أولاً.")
        if down_payment_da >= total:
            raise ContractValidationError("المقدم يجب أن يكون أقل من إجمالي العقد.")
        financed = total - down_payment_da
        if financed < installment_count:
            raise ContractValidationError(
                "المبلغ المموّل أقل من عدد الأقساط، فينتج أقساط بقيمة صفر. "
                "قلّل عدد الأقساط حتى يكون كل قسط دينارًا واحدًا على الأقل.")
        base, remainder = divmod(financed, installment_count)
        amounts = [base + (1 if i < remainder else 0)
                   for i in range(installment_count)]
        result = {
            "customer_name": customer["full_name"],
            "product_name": product["name"],
            "quantity": quantity,
            "stock_on_hand": int(product["quantity_on_hand"]),
            "stock_sufficient": int(product["quantity_on_hand"]) >= quantity,
            "unit_price_da": int(product["installment_price_da"]),
            "total_da": total,
            "down_payment_da": down_payment_da,
            "financed_da": financed,
            "installment_count": installment_count,
            "first_installment_da": amounts[0],
            "last_installment_da": amounts[-1],
            "monthly_installment_da": base,
            "first_due_date": first_due.isoformat(),
            "last_due_date": add_months(
                first_due, installment_count - 1).isoformat(),
            "affordability": None,
            "affordability_note": "",
        }
        try:
            from daftar_aqsat.services.salaries import SalaryService
            result["affordability"] = SalaryService(
                self.database_path, actor=self.actor).assess(
                    customer_id, amounts[0])
        except Exception as exc:  # no slips / no salary permission
            result["affordability_note"] = str(exc)
        return result

    def installments(self, contract_id: int) -> list[dict]:
        require(self.actor, "contracts.view")
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT i.*,
                   COALESCE((SELECT SUM(p.amount_da) FROM payments p
                     WHERE p.installment_id=i.id),0) AS paid_da
                FROM installments i WHERE i.contract_id=?
                ORDER BY i.installment_no""", (contract_id,)
            ).fetchall()
        return [dict(row) for row in rows]
