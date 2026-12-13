"""Prompt-gap operations: references, classification, statements, serials,
stock counts, rescheduling, exchanges, purchase returns, maintenance.

Every mutating method is permission-checked in the service layer, writes
inside ``BEGIN IMMEDIATE`` where money/stock is involved, and relies on
audit triggers plus explicit audit rows for sensitive operations.  Money
history is never deleted: corrections are new documented rows.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from daftar_aqsat.core.local_time import local_now_str, local_today, validate_payment_method
from daftar_aqsat.core.permissions import require
from daftar_aqsat.database.connection import connect, next_document_number, write_transaction
from daftar_aqsat.services.audit import record_audit


class OperationValidationError(ValueError):
    pass


REQUIRED_DOCUMENTS = (
    "national_id", "residence_certificate", "crossed_cheque", "salary_slip",
)
DOCUMENT_LABELS = {
    "national_id": "بطاقة التعريف الوطنية",
    "residence_certificate": "شهادة الإقامة",
    "crossed_cheque": "صك مشطوب",
    "salary_slip": "كشوف الراتب (3 أشهر)",
    "other": "وثيقة إضافية",
}


def _open_session(db, method: str):
    if method != "cash":
        return None
    row = db.execute(
        "SELECT id FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        raise OperationValidationError("افتح الصندوق قبل تسجيل عملية نقدية.")
    return row["id"]


class OperationsService:
    def __init__(self, database_path: str | Path, actor=None):
        self.database_path = Path(database_path)
        self.actor = actor

    # -- customers: references, duplicate guard, classification, statement
    def add_reference(self, customer_id, full_name, relationship="", phone="", notes=""):
        require(self.actor, "customers.update")
        if len((full_name or "").strip()) < 3:
            raise OperationValidationError("اسم الشخص المرجعي إلزامي.")
        with write_transaction(self.database_path) as db:
            if not db.execute("SELECT 1 FROM customers WHERE id=?", (customer_id,)).fetchone():
                raise LookupError("الزبون غير موجود.")
            cur = db.execute(
                "INSERT INTO customer_references(customer_id,full_name,relationship,phone,notes)"
                " VALUES(?,?,?,?,?)",
                (customer_id, full_name.strip(), relationship.strip() or None,
                 phone.strip() or None, notes.strip() or None))
            return int(cur.lastrowid)

    def references(self, customer_id):
        require(self.actor, "customers.view")
        with connect(self.database_path) as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM customer_references WHERE customer_id=? ORDER BY id",
                (customer_id,))]

    def possible_duplicates(self, full_name="", phone="", national_id=""):
        """Duplicate warning by national ID, phone, or normalized name."""
        require(self.actor, "customers.view")
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT id,customer_code,full_name,phone,national_id FROM customers
                   WHERE (?<>'' AND national_id=?)
                      OR (?<>'' AND phone=?)
                      OR (?<>'' AND lower(trim(full_name))=lower(trim(?)))
                   ORDER BY id LIMIT 50""",
                (national_id.strip(), national_id.strip(), phone.strip(), phone.strip(),
                 full_name.strip(), full_name.strip())).fetchall()
        return [dict(r) for r in rows]

    def customer_classification(self, customer_id, as_of=None):
        require(self.actor, "customers.view")
        today = (as_of or local_today()).isoformat() if not isinstance(as_of, str) else as_of
        with connect(self.database_path) as db:
            row = db.execute(
                """SELECT
                   COALESCE(SUM(CASE WHEN c.status='active' THEN i.amount_due_da END),0) due,
                   COALESCE(SUM(CASE WHEN c.status='active' THEN COALESCE(p.paid,0) END),0) paid,
                   COALESCE(SUM(CASE WHEN c.status='active' AND i.due_date<?
                     AND i.status NOT IN ('paid','waived')
                     THEN i.amount_due_da-COALESCE(p.paid,0) END),0) overdue,
                   COUNT(DISTINCT CASE WHEN c.status='defaulted' THEN c.id END) defaulted,
                   COUNT(DISTINCT c.id) contracts
                   FROM contracts c LEFT JOIN installments i ON i.contract_id=c.id
                   LEFT JOIN (SELECT installment_id,SUM(amount_da) paid FROM payments
                              GROUP BY installment_id) p ON p.installment_id=i.id
                   WHERE c.customer_id=?""", (today, customer_id)).fetchone()
        balance = int(row["due"] - row["paid"])
        overdue = int(row["overdue"] or 0)
        if row["defaulted"]:
            code, label = "defaulted", "متعثر"
        elif overdue > 0:
            code, label = "late", "متأخر"
        elif balance > 0:
            code, label = "regular", "منتظم"
        elif row["contracts"]:
            code, label = "settled", "مسدد بالكامل"
        else:
            code, label = "new", "جديد"
        return {"customer_id": customer_id, "classification": code, "label_ar": label,
                "balance_da": balance, "overdue_da": overdue,
                "contracts": int(row["contracts"] or 0)}

    def customer_statement(self, customer_id):
        require(self.actor, "customers.view")
        with connect(self.database_path) as db:
            customer = db.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
            if customer is None:
                raise LookupError("الزبون غير موجود.")
            contracts = [dict(r) for r in db.execute(
                "SELECT * FROM contracts WHERE customer_id=? ORDER BY contract_date,id",
                (customer_id,))]
            payments = [dict(r) for r in db.execute(
                """SELECT p.*,c.contract_number FROM payments p
                   LEFT JOIN contracts c ON c.id=p.contract_id
                   WHERE p.customer_id=? ORDER BY p.payment_date,p.id""", (customer_id,))]
            sales = [dict(r) for r in db.execute(
                "SELECT * FROM cash_sales WHERE customer_id=? ORDER BY sale_date,id",
                (customer_id,))]
        total_contracts = sum(c["total_price_da"] for c in contracts if c["status"] != "cancelled")
        total_paid = sum(p["amount_da"] for p in payments)
        return {"customer": dict(customer), "contracts": contracts, "payments": payments,
                "cash_sales": sales, "total_contracts_da": total_contracts,
                "total_paid_da": total_paid,
                "balance_da": total_contracts - total_paid,
                "classification": self.customer_classification(customer_id)}

    def missing_documents(self, customer_id):
        require(self.actor, "documents.view")
        with connect(self.database_path) as db:
            rows = db.execute(
                "SELECT document_type,COUNT(*) n FROM customer_documents"
                " WHERE customer_id=? GROUP BY document_type", (customer_id,)).fetchall()
            slips = db.execute(
                "SELECT COUNT(*) FROM salary_slips WHERE customer_id=? AND confirmed=1",
                (customer_id,)).fetchone()[0]
        counts = {r["document_type"]: r["n"] for r in rows}
        missing = []
        for kind in REQUIRED_DOCUMENTS:
            if kind == "salary_slip":
                if slips < 3:
                    missing.append({"document_type": kind, "label_ar": DOCUMENT_LABELS[kind],
                                    "present": int(slips), "required": 3})
            elif not counts.get(kind):
                missing.append({"document_type": kind, "label_ar": DOCUMENT_LABELS[kind],
                                "present": 0, "required": 1})
        return missing

    # -- products: categories, image, supplier, serials, stock count
    def ensure_category(self, name):
        require(self.actor, "products.create")
        name = (name or "").strip()
        if not name:
            raise OperationValidationError("اسم التصنيف إلزامي.")
        with write_transaction(self.database_path) as db:
            db.execute("INSERT OR IGNORE INTO product_categories(name) VALUES(?)", (name,))
            return int(db.execute(
                "SELECT id FROM product_categories WHERE name=?", (name,)).fetchone()[0])

    def categories(self):
        require(self.actor, "products.view")
        with connect(self.database_path) as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM product_categories WHERE active=1 ORDER BY name")]

    def set_product_image_supplier(self, product_id, image_path=None, supplier_id=None):
        require(self.actor, "products.update")
        with write_transaction(self.database_path) as db:
            cur = db.execute(
                "UPDATE products SET image_path=COALESCE(?,image_path),"
                " supplier_id=COALESCE(?,supplier_id) WHERE id=?",
                (image_path, supplier_id, product_id))
            if not cur.rowcount:
                raise LookupError("المنتج غير موجود.")

    def register_serial(self, product_id, serial_number, notes=""):
        require(self.actor, "products.update")
        serial = (serial_number or "").strip()
        if not serial:
            raise OperationValidationError("الرقم التسلسلي إلزامي.")
        try:
            with write_transaction(self.database_path) as db:
                if not db.execute("SELECT 1 FROM products WHERE id=? AND active=1",
                                  (product_id,)).fetchone():
                    raise LookupError("المنتج غير موجود.")
                cur = db.execute(
                    "INSERT INTO product_serials(product_id,serial_number,notes) VALUES(?,?,?)",
                    (product_id, serial, notes.strip() or None))
                return int(cur.lastrowid)
        except Exception as exc:
            if "UNIQUE" in str(exc):
                raise OperationValidationError("الرقم التسلسلي مسجل من قبل.") from exc
            raise

    def serials(self, product_id=None, search=""):
        require(self.actor, "products.view")
        with connect(self.database_path) as db:
            return [dict(r) for r in db.execute(
                """SELECT s.*,p.name product_name FROM product_serials s
                   JOIN products p ON p.id=s.product_id
                   WHERE (? IS NULL OR s.product_id=?) AND s.serial_number LIKE ?
                   ORDER BY s.id DESC LIMIT 1000""",
                (product_id, product_id, f"%{search.strip()}%"))]

    def create_stock_count(self, counted: dict[int, int], notes=""):
        require(self.actor, "stock.count")
        if not counted:
            raise OperationValidationError("أدخل كمية معدودة واحدة على الأقل.")
        with write_transaction(self.database_path) as db:
            cur = db.execute(
                "INSERT INTO stock_counts(count_date,notes,created_by) VALUES(?,?,?)",
                (local_today().isoformat(), notes.strip() or None,
                 self.actor.id if self.actor else None))
            count_id = int(cur.lastrowid)
            for product_id, quantity in counted.items():
                if not isinstance(quantity, int) or quantity < 0:
                    raise OperationValidationError("الكمية المعدودة يجب أن تكون عددًا غير سالب.")
                row = db.execute("SELECT quantity_on_hand FROM products WHERE id=? AND active=1",
                                 (product_id,)).fetchone()
                if row is None:
                    raise LookupError("منتج في الجرد غير موجود.")
                expected = int(row[0])
                db.execute(
                    "INSERT INTO stock_count_items(stock_count_id,product_id,"
                    "expected_quantity,counted_quantity,difference_quantity) VALUES(?,?,?,?,?)",
                    (count_id, product_id, expected, quantity, quantity - expected))
            return count_id

    def approve_stock_count(self, stock_count_id):
        require(self.actor, "stock.count")
        with write_transaction(self.database_path) as db:
            head = db.execute("SELECT status FROM stock_counts WHERE id=?",
                              (stock_count_id,)).fetchone()
            if head is None:
                raise LookupError("محضر الجرد غير موجود.")
            if head["status"] != "draft":
                raise OperationValidationError("محضر الجرد ليس مسودة قابلة للاعتماد.")
            items = db.execute("SELECT * FROM stock_count_items WHERE stock_count_id=?",
                               (stock_count_id,)).fetchall()
            for item in items:
                current = db.execute("SELECT quantity_on_hand FROM products WHERE id=?",
                                     (item["product_id"],)).fetchone()[0]
                if int(current) != item["expected_quantity"]:
                    raise OperationValidationError(
                        "تغير المخزون منذ بدء الجرد؛ أعد الجرد قبل الاعتماد.")
                diff = int(item["difference_quantity"])
                if diff:
                    db.execute("UPDATE products SET quantity_on_hand=? WHERE id=?",
                               (item["counted_quantity"], item["product_id"]))
                    db.execute(
                        "INSERT INTO stock_movements(product_id,movement_date,movement_type,"
                        "quantity_change,reference_type,reference_id,notes)"
                        " VALUES(?,?,'adjustment',?,'stock_count',?,'تسوية جرد معتمدة')",
                        (item["product_id"], local_now_str(), diff, stock_count_id))
            db.execute(
                "UPDATE stock_counts SET status='approved',approved_by=?,approved_at=? WHERE id=?",
                (self.actor.id if self.actor else None, local_now_str(), stock_count_id))
            record_audit(db, self.actor, "stock_count_approved", "stock_counts",
                         stock_count_id, "اعتماد جرد وتسوية المخزون")

    def stock_counts(self, status=None):
        """Stock-count headers with difference summary (newest first)."""
        require(self.actor, "products.view")
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT sc.*,
                     COUNT(sci.id) AS item_count,
                     COALESCE(SUM(CASE WHEN sci.difference_quantity<>0
                                  THEN 1 ELSE 0 END),0) AS differing_items,
                     COALESCE(SUM(sci.difference_quantity),0) AS net_difference
                   FROM stock_counts sc
                   LEFT JOIN stock_count_items sci ON sci.stock_count_id=sc.id
                   WHERE (? IS NULL OR sc.status=?)
                   GROUP BY sc.id ORDER BY sc.id DESC LIMIT 200""",
                (status, status)).fetchall()
        return [dict(r) for r in rows]

    def stock_count_details(self, stock_count_id):
        """One count with per-product expected/counted/difference rows."""
        require(self.actor, "products.view")
        with connect(self.database_path) as db:
            head = db.execute("SELECT * FROM stock_counts WHERE id=?",
                              (stock_count_id,)).fetchone()
            if head is None:
                raise LookupError("محضر الجرد غير موجود.")
            items = db.execute(
                """SELECT sci.*,p.name AS product_name,p.sku,
                     p.quantity_on_hand AS current_quantity
                   FROM stock_count_items sci
                   JOIN products p ON p.id=sci.product_id
                   WHERE sci.stock_count_id=? ORDER BY p.name COLLATE NOCASE""",
                (stock_count_id,)).fetchall()
        result = dict(head)
        result["items"] = [dict(r) for r in items]
        result["differing_items"] = sum(
            1 for r in result["items"] if r["difference_quantity"])
        result["net_difference"] = sum(
            r["difference_quantity"] for r in result["items"])
        return result

    def update_stock_count_draft(self, stock_count_id, counted, notes=None):
        """Correct counted quantities on a draft before approval.

        The expected snapshot taken when the product first entered the
        count is preserved, so differences stay honest; newly added
        products snapshot the current stock as their expected quantity.
        """
        require(self.actor, "stock.count")
        if not counted:
            raise OperationValidationError("أدخل كمية معدودة واحدة على الأقل.")
        with write_transaction(self.database_path) as db:
            head = db.execute("SELECT status FROM stock_counts WHERE id=?",
                              (stock_count_id,)).fetchone()
            if head is None:
                raise LookupError("محضر الجرد غير موجود.")
            if head["status"] != "draft":
                raise OperationValidationError("لا يمكن تعديل محضر جرد غير مسودة.")
            for product_id, quantity in counted.items():
                if not isinstance(quantity, int) or quantity < 0:
                    raise OperationValidationError(
                        "الكمية المعدودة يجب أن تكون عددًا غير سالب.")
                existing = db.execute(
                    "SELECT expected_quantity FROM stock_count_items"
                    " WHERE stock_count_id=? AND product_id=?",
                    (stock_count_id, product_id)).fetchone()
                if existing is not None:
                    db.execute(
                        "UPDATE stock_count_items SET counted_quantity=?,"
                        " difference_quantity=? WHERE stock_count_id=? AND product_id=?",
                        (quantity, quantity - int(existing[0]),
                         stock_count_id, product_id))
                else:
                    row = db.execute(
                        "SELECT quantity_on_hand FROM products"
                        " WHERE id=? AND active=1", (product_id,)).fetchone()
                    if row is None:
                        raise LookupError("منتج في الجرد غير موجود.")
                    expected = int(row[0])
                    db.execute(
                        "INSERT INTO stock_count_items(stock_count_id,product_id,"
                        "expected_quantity,counted_quantity,difference_quantity)"
                        " VALUES(?,?,?,?,?)",
                        (stock_count_id, product_id, expected, quantity,
                         quantity - expected))
            if notes is not None:
                db.execute("UPDATE stock_counts SET notes=? WHERE id=?",
                           (notes.strip() or None, stock_count_id))

    def cancel_stock_count(self, stock_count_id):
        """Abandon a draft count; approved counts are history, never undone."""
        require(self.actor, "stock.count")
        with write_transaction(self.database_path) as db:
            head = db.execute("SELECT status FROM stock_counts WHERE id=?",
                              (stock_count_id,)).fetchone()
            if head is None:
                raise LookupError("محضر الجرد غير موجود.")
            if head["status"] != "draft":
                raise OperationValidationError("لا يمكن إلغاء محضر جرد غير مسودة.")
            db.execute("UPDATE stock_counts SET status='cancelled' WHERE id=?",
                       (stock_count_id,))
            record_audit(db, self.actor, "stock_count_cancelled", "stock_counts",
                         stock_count_id, "إلغاء مسودة جرد قبل الاعتماد")

    # -- contracts: early settlement allocation + documented reschedule
    def _contract_open_installments(self, db, contract_id):
        return db.execute(
            """SELECT i.id,i.installment_no,i.due_date,i.status,
                 i.amount_due_da,
                 COALESCE(SUM(p.amount_da),0) AS paid_da,
                 i.amount_due_da-COALESCE(SUM(p.amount_da),0) AS balance_da
               FROM installments i
               LEFT JOIN payments p ON p.installment_id=i.id
               JOIN contracts c ON c.id=i.contract_id
               WHERE i.contract_id=? AND c.status='active'
                 AND i.status NOT IN ('paid','waived')
               GROUP BY i.id HAVING balance_da>0
               ORDER BY i.due_date,i.installment_no""",
            (contract_id,)).fetchall()

    def prepay_preview(self, contract_id, amount_da=None):
        """Open balance + how an early payment would be allocated.

        Writes nothing; the dialog shows this allocation before the user
        confirms, and ``prepay_contract`` applies the same oldest-first
        rule for real.
        """
        require(self.actor, "payments.collect")
        if amount_da is not None and (
                not isinstance(amount_da, int) or amount_da <= 0):
            raise OperationValidationError(
                "مبلغ التسديد المسبق يجب أن يكون أكبر من صفر.")
        with connect(self.database_path) as db:
            contract = db.execute(
                """SELECT c.*,cu.full_name FROM contracts c
                   JOIN customers cu ON cu.id=c.customer_id WHERE c.id=?""",
                (contract_id,)).fetchone()
            if contract is None:
                raise LookupError("العقد غير موجود.")
            rows = self._contract_open_installments(db, contract_id)
        balance = sum(int(r["balance_da"]) for r in rows)
        if amount_da is not None and amount_da > balance:
            raise OperationValidationError(
                f"المبلغ يتجاوز رصيد العقد المتبقي ({balance:,} دج).")
        remaining = amount_da or 0
        allocation = []
        for row in rows:
            applied = min(remaining, int(row["balance_da"]))
            remaining -= applied
            allocation.append({
                "installment_id": int(row["id"]),
                "installment_no": int(row["installment_no"]),
                "due_date": row["due_date"],
                "amount_due_da": int(row["amount_due_da"]),
                "paid_da": int(row["paid_da"]),
                "balance_da": int(row["balance_da"]),
                "applied_da": applied,
                "remaining_after_da": int(row["balance_da"]) - applied,
            })
        return {"contract_id": contract_id,
                "contract_number": contract["contract_number"],
                "customer_name": contract["full_name"],
                "contract_status": contract["status"],
                "balance_da": balance, "allocation": allocation}

    def reschedule_preview(self, contract_id, new_count, first_due_date):
        """Proposed schedule for rescheduling; writes nothing.

        Raises the same validation errors ``reschedule_contract`` would,
        so the dialog can show the blocker instead of failing on save.
        """
        require(self.actor, "contracts.update")
        if not isinstance(new_count, int) or new_count <= 0:
            raise OperationValidationError(
                "عدد الأقساط الجديد يجب أن يكون أكبر من صفر.")
        try:
            first = date.fromisoformat(first_due_date)
        except (TypeError, ValueError) as exc:
            raise OperationValidationError("تاريخ أول استحقاق غير صالح.") from exc
        with connect(self.database_path) as db:
            contract = db.execute(
                """SELECT c.*,cu.full_name FROM contracts c
                   JOIN customers cu ON cu.id=c.customer_id WHERE c.id=?""",
                (contract_id,)).fetchone()
            if contract is None or contract["status"] != "active":
                raise OperationValidationError("العقد غير موجود أو غير نشط.")
            rows = db.execute(
                """SELECT i.*,COALESCE(SUM(p.amount_da),0) paid FROM installments i
                   LEFT JOIN payments p ON p.installment_id=i.id
                   WHERE i.contract_id=? GROUP BY i.id ORDER BY i.installment_no""",
                (contract_id,)).fetchall()
        unpaid = [r for r in rows if r["status"] not in ("paid", "waived")
                  and int(r["paid"]) == 0]
        partial = [r for r in rows if r["status"] not in ("paid", "waived")
                   and int(r["paid"]) > 0]
        if partial:
            raise OperationValidationError(
                "يوجد قسط مسدد جزئيًا؛ سدّده كاملًا أو أعد الجدولة بعده.")
        balance = sum(int(r["amount_due_da"]) for r in unpaid)
        if balance <= 0:
            raise OperationValidationError("لا يوجد رصيد قابل لإعادة الجدولة.")
        if new_count > balance:
            raise OperationValidationError(
                "عدد الأقساط أكبر من الرصيد؛ ستظهر أقساط صفرية.")
        from daftar_aqsat.services.contracts import add_months
        base, remainder = divmod(balance, new_count)
        amounts = [base + (1 if i < remainder else 0) for i in range(new_count)]
        start_no = max([int(r["installment_no"]) for r in rows
                        if r["status"] in ("paid", "waived")], default=0)
        return {
            "contract_id": contract_id,
            "contract_number": contract["contract_number"],
            "customer_name": contract["full_name"],
            "balance_da": balance,
            "current_unpaid_count": len(unpaid),
            "schedule": [
                {"installment_no": start_no + i + 1,
                 "due_date": add_months(first, i).isoformat(),
                 "amount_due_da": amounts[i]}
                for i in range(new_count)],
        }

    def prepay_contract(self, contract_id, amount_da, payment_method="cash", notes=""):
        """Allocate an early payment across earliest unpaid installments."""
        require(self.actor, "payments.collect")
        if not isinstance(amount_da, int) or amount_da <= 0:
            raise OperationValidationError("مبلغ التسديد المسبق يجب أن يكون أكبر من صفر.")
        validate_payment_method(payment_method)
        from daftar_aqsat.services.payments import PaymentService
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT i.id,i.amount_due_da-COALESCE(SUM(p.amount_da),0) balance
                   FROM installments i LEFT JOIN payments p ON p.installment_id=i.id
                   JOIN contracts c ON c.id=i.contract_id
                   WHERE i.contract_id=? AND c.status='active'
                     AND i.status NOT IN ('paid','waived')
                   GROUP BY i.id HAVING balance>0 ORDER BY i.due_date,i.installment_no""",
                (contract_id,)).fetchall()
        total_balance = sum(int(r["balance"]) for r in rows)
        if not rows or amount_da > total_balance:
            raise OperationValidationError(
                f"المبلغ يتجاوز رصيد العقد المتبقي ({total_balance:,} دج).")
        remaining, payment_ids = amount_da, []
        service = PaymentService(self.database_path, actor=self.actor)
        for row in rows:
            if remaining <= 0:
                break
            take = min(remaining, int(row["balance"]))
            payment_ids.append(service.collect(
                int(row["id"]), take, payment_method=payment_method,
                notes=notes or "تسديد مسبق"))
            remaining -= take
        return payment_ids

    def reschedule_contract(self, contract_id, new_count, first_due_date, reason):
        require(self.actor, "contracts.update")
        if not (reason or "").strip():
            raise OperationValidationError("سبب إعادة الجدولة إلزامي.")
        if not isinstance(new_count, int) or new_count <= 0:
            raise OperationValidationError("عدد الأقساط الجديد يجب أن يكون أكبر من صفر.")
        try:
            first = date.fromisoformat(first_due_date)
        except (TypeError, ValueError) as exc:
            raise OperationValidationError("تاريخ أول استحقاق غير صالح.") from exc
        with write_transaction(self.database_path) as db:
            contract = db.execute("SELECT * FROM contracts WHERE id=?", (contract_id,)).fetchone()
            if contract is None or contract["status"] != "active":
                raise OperationValidationError("العقد غير موجود أو غير نشط.")
            rows = db.execute(
                """SELECT i.*,COALESCE(SUM(p.amount_da),0) paid FROM installments i
                   LEFT JOIN payments p ON p.installment_id=i.id
                   WHERE i.contract_id=? GROUP BY i.id ORDER BY i.installment_no""",
                (contract_id,)).fetchall()
            unpaid = [r for r in rows if r["status"] not in ("paid", "waived")
                      and int(r["paid"]) == 0]
            partial = [r for r in rows if r["status"] not in ("paid", "waived")
                       and int(r["paid"]) > 0]
            if partial:
                raise OperationValidationError(
                    "يوجد قسط مسدد جزئيًا؛ سدّده كاملًا أو أعد الجدولة بعده.")
            balance = sum(int(r["amount_due_da"]) for r in unpaid)
            if balance <= 0:
                raise OperationValidationError("لا يوجد رصيد قابل لإعادة الجدولة.")
            if new_count > balance:
                raise OperationValidationError("عدد الأقساط أكبر من الرصيد؛ ستظهر أقساط صفرية.")
            previous = [{"installment_no": r["installment_no"], "due_date": r["due_date"],
                         "amount_due_da": r["amount_due_da"], "status": r["status"]}
                        for r in rows]
            base, remainder = divmod(balance, new_count)
            amounts = [base + (1 if i < remainder else 0) for i in range(new_count)]
            if any(a <= 0 for a in amounts):
                raise OperationValidationError("جدولة غير صالحة: قسط صفري.")
            # Reuse unpaid rows where possible; history of paid/waived rows stays.
            from daftar_aqsat.services.contracts import add_months
            start_no = max([int(r["installment_no"]) for r in rows
                            if r["status"] in ("paid", "waived")], default=0)
            for index, row in enumerate(unpaid):
                if index < new_count:
                    db.execute(
                        "UPDATE installments SET installment_no=?,due_date=?,"
                        "amount_due_da=?,status='pending' WHERE id=?",
                        (start_no + index + 1, add_months(first, index).isoformat(),
                         amounts[index], row["id"]))
                else:
                    db.execute(
                        "UPDATE installments SET status='waived',amount_due_da=0 WHERE id=?",
                        (row["id"],))
            for index in range(len(unpaid), new_count):
                db.execute(
                    "INSERT INTO installments(contract_id,installment_no,due_date,"
                    "amount_due_da,status) VALUES(?,?,?,?,'pending')",
                    (contract_id, start_no + index + 1,
                     add_months(first, index).isoformat(), amounts[index]))
            new_schedule = [{"installment_no": start_no + i + 1,
                             "due_date": add_months(first, i).isoformat(),
                             "amount_due_da": amounts[i]} for i in range(new_count)]
            cur = db.execute(
                "INSERT INTO contract_reschedules(contract_id,reason,previous_schedule,"
                "new_schedule,actor_id) VALUES(?,?,?,?,?)",
                (contract_id, reason.strip(), json.dumps(previous, ensure_ascii=False),
                 json.dumps(new_schedule, ensure_ascii=False),
                 self.actor.id if self.actor else None))
            db.execute(
                "UPDATE contracts SET installment_count=?,monthly_installment_da=? WHERE id=?",
                (start_no + new_count, amounts[0], contract_id))
            record_audit(db, self.actor, "contract_rescheduled", "contracts", contract_id,
                         f"إعادة جدولة الرصيد {balance:,} دج على {new_count} قسطًا: {reason.strip()}")
            return int(cur.lastrowid)

    # -- exchange + purchase returns + supplier statement
    def exchange_preview(self, customer_id, returned_product_id, returned_quantity,
                         returned_value_da, replacement_product_id,
                         replacement_quantity, replacement_value_da):
        """Difference + stock feasibility for an exchange; writes nothing."""
        require(self.actor, "exchanges.create")
        values = (returned_quantity, replacement_quantity,
                  returned_value_da, replacement_value_da)
        if any(not isinstance(v, int) for v in values) or returned_quantity <= 0 \
                or replacement_quantity <= 0 or returned_value_da < 0 \
                or replacement_value_da < 0:
            raise OperationValidationError("كميات وقيم الاستبدال غير صالحة.")
        with connect(self.database_path) as db:
            customer = db.execute("SELECT full_name FROM customers WHERE id=?",
                                  (customer_id,)).fetchone()
            if customer is None:
                raise LookupError("الزبون غير موجود.")
            products = {}
            for product_id in {returned_product_id, replacement_product_id}:
                row = db.execute(
                    "SELECT * FROM products WHERE id=? AND active=1",
                    (product_id,)).fetchone()
                if row is None:
                    raise LookupError("منتج في الاستبدال غير موجود أو غير نشط.")
                products[product_id] = dict(row)
        returned = products[returned_product_id]
        replacement = products[replacement_product_id]
        # Same product both ways: the returned units land before the
        # replacement units leave, exactly as exchange_product applies it.
        available = int(replacement["quantity_on_hand"]) + (
            returned_quantity if returned_product_id == replacement_product_id else 0)
        difference = replacement_value_da - returned_value_da
        return {
            "customer_name": customer["full_name"],
            "returned_product_name": returned["name"],
            "replacement_product_name": replacement["name"],
            "returned_stock_after": int(returned["quantity_on_hand"]) + returned_quantity
            - (replacement_quantity
               if returned_product_id == replacement_product_id else 0),
            "replacement_stock_on_hand": int(replacement["quantity_on_hand"]),
            "replacement_available": available,
            "stock_sufficient": available >= replacement_quantity,
            "price_difference_da": difference,
            "settlement_direction": (
                "customer_pays" if difference > 0
                else "shop_refunds" if difference < 0 else "even"),
        }

    def exchange_product(self, customer_id, returned_product_id, returned_quantity,
                         returned_value_da, replacement_product_id, replacement_quantity,
                         replacement_value_da, settlement_method="cash",
                         sale_id=None, contract_id=None, notes=""):
        require(self.actor, "exchanges.create")
        validate_payment_method(settlement_method)
        values = (returned_quantity, replacement_quantity, returned_value_da, replacement_value_da)
        if any(not isinstance(v, int) for v in values) or returned_quantity <= 0 \
                or replacement_quantity <= 0 or returned_value_da < 0 or replacement_value_da < 0:
            raise OperationValidationError("كميات وقيم الاستبدال غير صالحة.")
        difference = replacement_value_da - returned_value_da
        with write_transaction(self.database_path) as db:
            if not db.execute("SELECT 1 FROM customers WHERE id=?",
                              (customer_id,)).fetchone():
                raise LookupError("الزبون غير موجود.")
            session_id = _open_session(db, settlement_method) if difference else None
            for product_id, delta, kind in (
                    (returned_product_id, returned_quantity, "return"),
                    (replacement_product_id, -replacement_quantity, "sale")):
                row = db.execute("SELECT quantity_on_hand FROM products WHERE id=? AND active=1",
                                 (product_id,)).fetchone()
                if row is None or int(row[0]) + delta < 0:
                    raise OperationValidationError("المخزون غير كافٍ أو المنتج غير موجود.")
                db.execute("UPDATE products SET quantity_on_hand=quantity_on_hand+? WHERE id=?",
                           (delta, product_id))
                db.execute(
                    "INSERT INTO stock_movements(product_id,movement_date,movement_type,"
                    "quantity_change,reference_type,notes) VALUES(?,?,?,?, 'exchange',?)",
                    (product_id, local_now_str(), kind, delta, "استبدال منتج"))
            receipt = next_document_number(
                db, "exchange_receipt", "EXC", local_today().isoformat().replace("-", ""))
            cur = db.execute(
                """INSERT INTO product_exchanges(sale_id,contract_id,customer_id,cash_session_id,
                   returned_product_id,returned_quantity,returned_value_da,
                   replacement_product_id,replacement_quantity,replacement_value_da,
                   price_difference_da,settlement_method,receipt_number,notes,actor_id)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (sale_id, contract_id, customer_id, session_id, returned_product_id,
                 returned_quantity, returned_value_da, replacement_product_id,
                 replacement_quantity, replacement_value_da, difference, settlement_method,
                 receipt, notes.strip() or None, self.actor.id if self.actor else None))
            exchange_id = int(cur.lastrowid)
            if difference:
                # Price-difference settlement enters the unified ledger as a
                # documented customer payment (positive: customer pays shop;
                # negative: shop refunds), never as hidden revenue.
                db.execute(
                    """INSERT INTO payments(contract_id,installment_id,customer_id,
                       cash_session_id,receipt_number,payment_date,amount_da,
                       payment_method,notes) VALUES(?,NULL,?,?,?,?,?,?,?)""",
                    (contract_id, customer_id, session_id, receipt + "-PAY",
                     local_now_str(), difference, settlement_method,
                     f"تسوية فرق سعر استبدال {receipt}"))
            record_audit(db, self.actor, "product_exchanged", "product_exchanges",
                         exchange_id, f"استبدال بفرق سعر {difference:,} دج")
            return exchange_id

    def purchase_return_items(self, purchase_id):
        """Invoice lines with how much may still go back to the supplier.

        ``max_returnable`` is capped by both the not-yet-returned purchased
        quantity and the stock actually on hand, mirroring the checks in
        ``return_purchase``.
        """
        require(self.actor, "purchases.view")
        with connect(self.database_path) as db:
            purchase = db.execute(
                """SELECT p.*,s.name AS supplier_name FROM purchases p
                   JOIN suppliers s ON s.id=p.supplier_id WHERE p.id=?""",
                (purchase_id,)).fetchone()
            if purchase is None:
                raise LookupError("فاتورة الشراء غير موجودة.")
            rows = db.execute(
                """SELECT pi.id AS purchase_item_id,pi.product_id,pi.quantity,
                     pi.unit_cost_da,p.name AS product_name,p.sku,
                     p.quantity_on_hand,
                     COALESCE((SELECT SUM(pri.quantity) FROM purchase_return_items pri
                               WHERE pri.purchase_item_id=pi.id),0) AS returned_quantity
                   FROM purchase_items pi
                   JOIN products p ON p.id=pi.product_id
                   WHERE pi.purchase_id=? ORDER BY pi.id""",
                (purchase_id,)).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["returnable_quantity"] = max(
                0, int(item["quantity"]) - int(item["returned_quantity"]))
            item["max_returnable"] = min(
                item["returnable_quantity"], int(item["quantity_on_hand"]))
            items.append(item)
        result = dict(purchase)
        result["items"] = items
        return result

    def return_purchase(self, purchase_id, items, settlement_method="credit", notes=""):
        require(self.actor, "purchase_returns.create")
        if settlement_method not in {"cash", "bank_transfer", "cheque", "credit", "other"}:
            raise OperationValidationError("طريقة تسوية مرتجع الشراء غير صالحة.")
        if not items:
            raise OperationValidationError("أدخل بند مرتجع واحدًا على الأقل.")
        with write_transaction(self.database_path) as db:
            purchase = db.execute("SELECT * FROM purchases WHERE id=?", (purchase_id,)).fetchone()
            if purchase is None:
                raise LookupError("فاتورة الشراء غير موجودة.")
            # Aggregate duplicate lines first so caps apply to the sum.
            aggregated: dict = {}
            for item in items:
                quantity = item.get("quantity")
                if not isinstance(quantity, int) or quantity <= 0:
                    raise OperationValidationError("بند مرتجع الشراء غير صالح.")
                key = item.get("purchase_item_id")
                aggregated[key] = aggregated.get(key, 0) + quantity
            items = [{"purchase_item_id": key, "quantity": quantity}
                     for key, quantity in aggregated.items()]
            total, prepared = 0, []
            for item in items:
                row = db.execute(
                    """SELECT pi.*,p.quantity_on_hand FROM purchase_items pi
                       JOIN products p ON p.id=pi.product_id
                       WHERE pi.id=? AND pi.purchase_id=?""",
                    (item["purchase_item_id"], purchase_id)).fetchone()
                quantity = item.get("quantity")
                if row is None or not isinstance(quantity, int) or quantity <= 0:
                    raise OperationValidationError("بند مرتجع الشراء غير صالح.")
                already = db.execute(
                    "SELECT COALESCE(SUM(quantity),0) FROM purchase_return_items"
                    " WHERE purchase_item_id=?", (row["id"],)).fetchone()[0]
                if already + quantity > row["quantity"]:
                    raise OperationValidationError("كمية المرتجع تتجاوز الكمية المشتراة.")
                if int(row["quantity_on_hand"]) < quantity:
                    raise OperationValidationError("المخزون الحالي أقل من كمية مرتجع الشراء.")
                total += quantity * int(row["unit_cost_da"])
                prepared.append((row, quantity))
            session_id = _open_session(db, settlement_method) if settlement_method == "cash" else None
            receipt = next_document_number(
                db, "purchase_return_receipt", "PRET",
                local_today().isoformat().replace("-", ""))
            cur = db.execute(
                """INSERT INTO purchase_returns(purchase_id,supplier_id,cash_session_id,total_da,
                   settlement_method,receipt_number,notes,actor_id) VALUES(?,?,?,?,?,?,?,?)""",
                (purchase_id, purchase["supplier_id"], session_id, total, settlement_method,
                 receipt, notes.strip() or None, self.actor.id if self.actor else None))
            return_id = int(cur.lastrowid)
            for row, quantity in prepared:
                db.execute(
                    "INSERT INTO purchase_return_items(purchase_return_id,purchase_item_id,"
                    "product_id,quantity,unit_cost_da) VALUES(?,?,?,?,?)",
                    (return_id, row["id"], row["product_id"], quantity, row["unit_cost_da"]))
                db.execute("UPDATE products SET quantity_on_hand=quantity_on_hand-? WHERE id=?",
                           (quantity, row["product_id"]))
                db.execute(
                    "INSERT INTO stock_movements(product_id,movement_date,movement_type,"
                    "quantity_change,reference_type,reference_id,notes)"
                    " VALUES(?,?,'return',?,'purchase_return',?,'مرتجع مشتريات للمورد')",
                    (row["product_id"], local_now_str(), -quantity, return_id))
            record_audit(db, self.actor, "purchase_returned", "purchase_returns", return_id,
                         f"مرتجع مشتريات بقيمة {total:,} دج")
            return return_id

    def supplier_statement(self, supplier_id):
        require(self.actor, "suppliers.view")
        with connect(self.database_path) as db:
            supplier = db.execute("SELECT * FROM suppliers WHERE id=?", (supplier_id,)).fetchone()
            if supplier is None:
                raise LookupError("المورد غير موجود.")
            purchases = [dict(r) for r in db.execute(
                "SELECT * FROM purchases WHERE supplier_id=? ORDER BY purchase_date,id",
                (supplier_id,))]
            payments = [dict(r) for r in db.execute(
                "SELECT * FROM supplier_payments WHERE supplier_id=? ORDER BY payment_date,id",
                (supplier_id,))]
            returns = [dict(r) for r in db.execute(
                "SELECT * FROM purchase_returns WHERE supplier_id=? ORDER BY return_date,id",
                (supplier_id,))]
        total = sum(p["total_da"] for p in purchases)
        paid = sum(p["amount_da"] for p in payments)
        returned = sum(r["total_da"] for r in returns)
        return {"supplier": dict(supplier), "purchases": purchases, "payments": payments,
                "returns": returns, "total_purchases_da": total, "total_paid_da": paid,
                "total_returns_da": returned, "balance_da": total - paid - returned}

    # -- maintenance / warranty alerts
    def create_maintenance(self, customer_id, fault_description, warranty_id=None,
                           product_id=None, serial_number="", promised_at=None,
                           covered_by_warranty=False, notes=""):
        require(self.actor, "maintenance.create")
        if len((fault_description or "").strip()) < 3:
            raise OperationValidationError("وصف العطل إلزامي.")
        with write_transaction(self.database_path) as db:
            number = next_document_number(
                db, "maintenance_order", "MNT", local_today().isoformat().replace("-", ""))
            cur = db.execute(
                """INSERT INTO maintenance_orders(order_number,warranty_id,customer_id,product_id,
                   serial_number,fault_description,promised_at,covered_by_warranty,notes,actor_id)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (number, warranty_id, customer_id, product_id, serial_number.strip() or None,
                 fault_description.strip(), promised_at, int(bool(covered_by_warranty)),
                 notes.strip() or None, self.actor.id if self.actor else None))
            return int(cur.lastrowid)

    def update_maintenance(self, order_id, status=None, labor_cost_da=None,
                           charged_da=None, notes=None):
        require(self.actor, "maintenance.update")
        allowed = {"received", "diagnosing", "waiting_parts", "repairing",
                   "ready", "delivered", "cancelled"}
        if status is not None and status not in allowed:
            raise OperationValidationError("حالة الصيانة غير صالحة.")
        with write_transaction(self.database_path) as db:
            row = db.execute("SELECT * FROM maintenance_orders WHERE id=?", (order_id,)).fetchone()
            if row is None:
                raise LookupError("طلب الصيانة غير موجود.")
            db.execute(
                """UPDATE maintenance_orders SET status=COALESCE(?,status),
                   labor_cost_da=COALESCE(?,labor_cost_da), charged_da=COALESCE(?,charged_da),
                   notes=COALESCE(?,notes),
                   delivered_at=CASE WHEN ?='delivered' THEN ? ELSE delivered_at END
                   WHERE id=?""",
                (status, labor_cost_da, charged_da, notes, status, local_now_str(), order_id))
            record_audit(db, self.actor, "maintenance_updated", "maintenance_orders",
                         order_id, f"حالة الصيانة: {status or row['status']}")

    def add_maintenance_part(self, order_id, description, quantity, unit_cost_da,
                             product_id=None, deduct_stock=False):
        require(self.actor, "maintenance.update")
        if not description.strip() or quantity <= 0 or unit_cost_da < 0:
            raise OperationValidationError("بيانات قطعة الغيار غير صالحة.")
        with write_transaction(self.database_path) as db:
            if not db.execute("SELECT 1 FROM maintenance_orders WHERE id=?", (order_id,)).fetchone():
                raise LookupError("طلب الصيانة غير موجود.")
            if deduct_stock and product_id:
                row = db.execute("SELECT quantity_on_hand FROM products WHERE id=?",
                                 (product_id,)).fetchone()
                if row is None or int(row[0]) < quantity:
                    raise OperationValidationError("مخزون قطعة الغيار غير كافٍ.")
                db.execute("UPDATE products SET quantity_on_hand=quantity_on_hand-? WHERE id=?",
                           (quantity, product_id))
                db.execute(
                    "INSERT INTO stock_movements(product_id,movement_date,movement_type,"
                    "quantity_change,reference_type,reference_id,notes)"
                    " VALUES(?,?,'adjustment',?,'maintenance',?,'قطعة غيار صيانة')",
                    (product_id, local_now_str(), -quantity, order_id))
            cur = db.execute(
                "INSERT INTO maintenance_parts(maintenance_order_id,product_id,description,"
                "quantity,unit_cost_da) VALUES(?,?,?,?,?)",
                (order_id, product_id, description.strip(), quantity, unit_cost_da))
            db.execute(
                "UPDATE maintenance_orders SET parts_cost_da=parts_cost_da+? WHERE id=?",
                (quantity * unit_cost_da, order_id))
            return int(cur.lastrowid)

    def maintenance_order(self, order_id):
        """One maintenance order with customer/product and its parts."""
        require(self.actor, "maintenance.view")
        with connect(self.database_path) as db:
            row = db.execute(
                """SELECT m.*,cu.full_name,p.name AS product_name
                   FROM maintenance_orders m
                   JOIN customers cu ON cu.id=m.customer_id
                   LEFT JOIN products p ON p.id=m.product_id
                   WHERE m.id=?""", (order_id,)).fetchone()
            if row is None:
                raise LookupError("طلب الصيانة غير موجود.")
            parts = db.execute(
                """SELECT mp.*,p.name AS product_name FROM maintenance_parts mp
                   LEFT JOIN products p ON p.id=mp.product_id
                   WHERE mp.maintenance_order_id=? ORDER BY mp.id""",
                (order_id,)).fetchall()
        result = dict(row)
        result["parts"] = [dict(p) for p in parts]
        result["total_cost_da"] = int(result["parts_cost_da"]) + int(
            result["labor_cost_da"])
        return result

    def maintenance_orders(self, status=None, search=""):
        require(self.actor, "maintenance.view")
        with connect(self.database_path) as db:
            return [dict(r) for r in db.execute(
                """SELECT m.*,cu.full_name,p.name product_name FROM maintenance_orders m
                   JOIN customers cu ON cu.id=m.customer_id
                   LEFT JOIN products p ON p.id=m.product_id
                   WHERE (? IS NULL OR m.status=?)
                     AND (m.order_number LIKE ? OR cu.full_name LIKE ?
                          OR COALESCE(m.serial_number,'') LIKE ?)
                   ORDER BY m.received_at DESC,m.id DESC LIMIT 1000""",
                (status, status, f"%{search}%", f"%{search}%", f"%{search}%"))]

    def warranty_alerts(self, within_days=30):
        require(self.actor, "warranties.view")
        limit = (local_today() + timedelta(days=max(0, int(within_days)))).isoformat()
        with connect(self.database_path) as db:
            return [dict(r) for r in db.execute(
                """SELECT w.*,cu.full_name,ci.description FROM warranties w
                   JOIN contract_items ci ON ci.id=w.contract_item_id
                   JOIN contracts c ON c.id=ci.contract_id
                   JOIN customers cu ON cu.id=c.customer_id
                   WHERE w.status='active' AND w.end_date<=?
                   ORDER BY w.end_date""", (limit,))]
