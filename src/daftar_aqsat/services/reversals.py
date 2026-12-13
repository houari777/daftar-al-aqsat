"""Documented reversal of financial operations — never deletion.

Each reversal writes a compensating ledger row (negative amount, linked
to the original) inside the *current* cash session when cash is
involved, so today's drawer is correct and the original period keeps
its history.  ``financial_reversals`` (unique per original) plus the
``is_reversal`` flag make double reversal and reversing a reversal
impossible.  Every reversal needs a reason and the
``reversals.create`` permission (owner/manager).
"""
from __future__ import annotations

from pathlib import Path

from daftar_aqsat.core.local_time import local_now_str
from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.database.connection import (
    connect, next_document_number, write_transaction,
)
from daftar_aqsat.services.audit import record_audit


class ReversalError(ValueError):
    pass


class ReversalService:
    def __init__(self, database_path: str | Path, actor: Actor | None = None):
        self.database_path = Path(database_path)
        self.actor = actor

    # -- helpers ------------------------------------------------------
    @staticmethod
    def _reason(reason: str) -> str:
        reason = (reason or "").strip()
        if len(reason) < 3:
            raise ReversalError("سبب العكس إلزامي وموثق.")
        return reason

    def _guard(self, db, entity_type: str, entity_id: int, row) -> None:
        if row is None:
            raise ReversalError("العملية المطلوب عكسها غير موجودة.")
        if "is_reversal" in row.keys() and row["is_reversal"]:
            raise ReversalError("لا يمكن عكس قيد عكسي أصلًا.")
        done = db.execute(
            "SELECT id FROM financial_reversals "
            "WHERE entity_type=? AND entity_id=?",
            (entity_type, entity_id)).fetchone()
        if done:
            raise ReversalError("هذه العملية معكوسة من قبل، ولا تُعكس مرتين.")

    @staticmethod
    def _open_session(db, needed: bool):
        if not needed:
            return None
        row = db.execute(
            "SELECT id FROM cash_sessions WHERE status='open' "
            "ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            raise ReversalError(
                "افتح الصندوق قبل عكس عملية نقدية حتى يصح رصيد اليوم.")
        return row["id"]

    def _record(self, db, entity_type, entity_id, compensating_id,
                amount_da, reason, before, after):
        actor = require(self.actor, "reversals.create")
        db.execute(
            """INSERT INTO financial_reversals
               (entity_type, entity_id, compensating_id, amount_da, reason,
                actor_id, created_at) VALUES (?,?,?,?,?,?,?)""",
            (entity_type, entity_id, compensating_id, amount_da, reason,
             actor.id, local_now_str()))
        record_audit(db, actor, "reversal", entity_type, entity_id,
                     f"عكس موثق: {reason}", before=before, after=after)

    def list_reversals(self, limit: int = 500) -> list[dict]:
        require(self.actor, "reversals.create")
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT r.*, COALESCE(u.username,'غير محدد') AS username
                   FROM financial_reversals r
                   LEFT JOIN users u ON u.id=r.actor_id
                   ORDER BY r.id DESC LIMIT ?""",
                (max(1, min(limit, 2000)),)).fetchall()
        return [dict(r) for r in rows]

    # -- payments / expenses / supplier payments ----------------------
    def reverse_payment(self, payment_id: int, reason: str) -> int:
        require(self.actor, "reversals.create")
        reason = self._reason(reason)
        with write_transaction(self.database_path) as db:
            row = db.execute("SELECT * FROM payments WHERE id=?",
                             (payment_id,)).fetchone()
            self._guard(db, "payment", payment_id, row)
            session_id = self._open_session(
                db, row["payment_method"] == "cash")
            now = local_now_str()
            receipt = next_document_number(
                db, "payment_receipt", "REC", now[:10].replace("-", ""))
            cur = db.execute(
                """INSERT INTO payments
                   (contract_id, installment_id, customer_id, cash_session_id,
                    receipt_number, payment_date, amount_da, payment_method,
                    notes, reversal_of_id, is_reversal)
                   VALUES (?,?,?,?,?,?,?,?,?,?,1)""",
                (row["contract_id"], row["installment_id"], row["customer_id"],
                 session_id, receipt, now, -row["amount_da"],
                 row["payment_method"],
                 f"عكس {row['receipt_number']}: {reason}", payment_id))
            comp_id = int(cur.lastrowid)
            if row["installment_id"]:
                inst = db.execute(
                    "SELECT * FROM installments WHERE id=?",
                    (row["installment_id"],)).fetchone()
                paid = db.execute(
                    "SELECT COALESCE(SUM(amount_da),0) AS n FROM payments "
                    "WHERE installment_id=?", (row["installment_id"],)
                ).fetchone()["n"]
                if inst["status"] != "waived":
                    status = ("paid" if paid >= inst["amount_due_da"]
                              else "partial" if paid > 0 else "pending")
                    db.execute("UPDATE installments SET status=? WHERE id=?",
                               (status, inst["id"]))
                db.execute(
                    "UPDATE contracts SET status='active' "
                    "WHERE id=? AND status='completed'", (row["contract_id"],))
            self._record(db, "payment", payment_id, comp_id,
                         row["amount_da"], reason,
                         before=f"تحصيل {row['amount_da']:,} دج ({row['receipt_number']})",
                         after="معكوس بقيد مقابل")
            return comp_id

    def reverse_expense(self, expense_id: int, reason: str) -> int:
        require(self.actor, "reversals.create")
        reason = self._reason(reason)
        with write_transaction(self.database_path) as db:
            row = db.execute("SELECT * FROM expenses WHERE id=?",
                             (expense_id,)).fetchone()
            self._guard(db, "expense", expense_id, row)
            session_id = self._open_session(db, True)
            cur = db.execute(
                """INSERT INTO expenses
                   (cash_session_id, expense_date, category, description,
                    amount_da, reversal_of_id, is_reversal)
                   VALUES (?,?,?,?,?,?,1)""",
                (session_id, local_now_str()[:10], row["category"],
                 f"عكس مصروف #{expense_id}: {reason}",
                 -row["amount_da"], expense_id))
            comp_id = int(cur.lastrowid)
            self._record(db, "expense", expense_id, comp_id,
                         row["amount_da"], reason,
                         before=f"مصروف {row['amount_da']:,} دج ({row['category']})",
                         after="معكوس بقيد مقابل")
            return comp_id

    def reverse_supplier_payment(self, supplier_payment_id: int,
                                 reason: str) -> int:
        require(self.actor, "reversals.create")
        reason = self._reason(reason)
        with write_transaction(self.database_path) as db:
            row = db.execute("SELECT * FROM supplier_payments WHERE id=?",
                             (supplier_payment_id,)).fetchone()
            self._guard(db, "supplier_payment", supplier_payment_id, row)
            session_id = self._open_session(
                db, row["payment_method"] == "cash")
            now = local_now_str()
            receipt = next_document_number(
                db, "supplier_payment_receipt", "SUP",
                now[:10].replace("-", ""))
            cur = db.execute(
                """INSERT INTO supplier_payments
                   (purchase_id, supplier_id, cash_session_id, payment_date,
                    amount_da, payment_method, receipt_number, notes,
                    reversal_of_id, is_reversal)
                   VALUES (?,?,?,?,?,?,?,?,?,1)""",
                (row["purchase_id"], row["supplier_id"], session_id, now,
                 -row["amount_da"], row["payment_method"], receipt,
                 f"عكس {row['receipt_number']}: {reason}",
                 supplier_payment_id))
            comp_id = int(cur.lastrowid)
            self._record(db, "supplier_payment", supplier_payment_id, comp_id,
                         row["amount_da"], reason,
                         before=f"تسديد مورد {row['amount_da']:,} دج ({row['receipt_number']})",
                         after="معكوس بقيد مقابل؛ عاد الدين كما كان")
            return comp_id

    # -- POS sale / return ---------------------------------------------
    def reverse_cash_sale(self, sale_id: int, reason: str) -> int:
        require(self.actor, "reversals.create")
        reason = self._reason(reason)
        with write_transaction(self.database_path) as db:
            sale = db.execute("SELECT * FROM cash_sales WHERE id=?",
                              (sale_id,)).fetchone()
            self._guard(db, "cash_sale", sale_id, sale)
            if sale["status"] == "cancelled":
                raise ReversalError("هذا البيع ملغي/معكوس من قبل.")
            net_refund = db.execute(
                "SELECT COALESCE(SUM(refund_amount_da),0) AS n "
                "FROM cash_sale_returns WHERE sale_id=?", (sale_id,)
            ).fetchone()["n"]
            if net_refund:
                raise ReversalError(
                    "يوجد مرتجع قائم على هذا البيع؛ اعكس المرتجع أولًا "
                    "ثم اعكس البيع.")
            payment = db.execute(
                "SELECT * FROM cash_sale_payments WHERE sale_id=? "
                "AND is_reversal=0 ORDER BY id LIMIT 1", (sale_id,)).fetchone()
            session_id = self._open_session(
                db, bool(payment and payment["payment_method"] == "cash"
                         and sale["total_da"] > 0))
            now = local_now_str()
            comp_id = None
            if payment and sale["total_da"] > 0:
                receipt = next_document_number(
                    db, "cash_sale_receipt", "POSR",
                    now[:10].replace("-", ""))
                cur = db.execute(
                    """INSERT INTO cash_sale_payments
                       (sale_id, customer_id, cash_session_id, payment_date,
                        amount_da, payment_method, receipt_number,
                        reversal_of_id, is_reversal)
                       VALUES (?,?,?,?,?,?,?,?,1)""",
                    (sale_id, sale["customer_id"], session_id, now,
                     -sale["total_da"], payment["payment_method"], receipt,
                     payment["id"]))
                comp_id = int(cur.lastrowid)
            for item in db.execute(
                    "SELECT * FROM cash_sale_items WHERE sale_id=?",
                    (sale_id,)).fetchall():
                db.execute(
                    "UPDATE products SET quantity_on_hand="
                    "quantity_on_hand+? WHERE id=?",
                    (item["quantity"], item["product_id"]))
                db.execute(
                    """INSERT INTO stock_movements
                       (product_id, movement_date, movement_type,
                        quantity_change, reference_type, reference_id, notes)
                       VALUES (?,?,'return',?,'cash_sale_reversal',?,?)""",
                    (item["product_id"], now, item["quantity"], sale_id,
                     f"عكس بيع {sale['sale_number']}: {reason}"))
            db.execute(
                "UPDATE cash_sales SET status='cancelled', "
                "reversal_reason=? WHERE id=?", (reason, sale_id))
            self._record(db, "cash_sale", sale_id, comp_id,
                         sale["total_da"], reason,
                         before=f"بيع {sale['sale_number']} بقيمة "
                                f"{sale['total_da']:,} دج",
                         after="ملغي؛ عاد المخزون والمبلغ بقيد مقابل")
            return comp_id or sale_id

    def reverse_cash_sale_return(self, return_id: int, reason: str) -> int:
        require(self.actor, "reversals.create")
        reason = self._reason(reason)
        with write_transaction(self.database_path) as db:
            row = db.execute("SELECT * FROM cash_sale_returns WHERE id=?",
                             (return_id,)).fetchone()
            self._guard(db, "cash_sale_return", return_id, row)
            sale = db.execute("SELECT * FROM cash_sales WHERE id=?",
                              (row["sale_id"],)).fetchone()
            if sale["status"] == "cancelled":
                raise ReversalError("البيع الأصلي ملغي؛ لا مرتجع يُعكس.")
            items = db.execute(
                """SELECT ri.*, si.product_id FROM cash_sale_return_items ri
                   JOIN cash_sale_items si ON si.id=ri.sale_item_id
                   WHERE ri.return_id=?""", (return_id,)).fetchall()
            for item in items:
                stock = db.execute(
                    "SELECT quantity_on_hand FROM products WHERE id=?",
                    (item["product_id"],)).fetchone()[0]
                if stock < item["quantity"]:
                    raise ReversalError(
                        "المخزون الحالي لا يكفي لإعادة خصم كمية المرتجع.")
            session_id = self._open_session(
                db, row["refund_method"] == "cash"
                and row["refund_amount_da"] > 0)
            now = local_now_str()
            cur = db.execute(
                """INSERT INTO cash_sale_returns
                   (sale_id, cash_session_id, return_date, refund_amount_da,
                    refund_method, notes, reversal_of_id, is_reversal)
                   VALUES (?,?,?,?,?,?,?,1)""",
                (row["sale_id"], session_id, now, -row["refund_amount_da"],
                 row["refund_method"], f"عكس مرتجع #{return_id}: {reason}",
                 return_id))
            comp_id = int(cur.lastrowid)
            for item in items:
                db.execute(
                    """INSERT INTO cash_sale_return_items
                       (return_id, sale_item_id, quantity, amount_da)
                       VALUES (?,?,?,?)""",
                    (comp_id, item["sale_item_id"], -item["quantity"],
                     -item["amount_da"]))
                db.execute(
                    "UPDATE products SET quantity_on_hand="
                    "quantity_on_hand-? WHERE id=?",
                    (item["quantity"], item["product_id"]))
                db.execute(
                    """INSERT INTO stock_movements
                       (product_id, movement_date, movement_type,
                        quantity_change, reference_type, reference_id, notes)
                       VALUES (?,?,'adjustment',?,'cash_sale_return_reversal',?,?)""",
                    (item["product_id"], now, -item["quantity"], comp_id,
                     f"عكس مرتجع: {reason}"))
            remaining = db.execute(
                """SELECT COALESCE(SUM(si.quantity - COALESCE(
                     (SELECT SUM(ri.quantity) FROM cash_sale_return_items ri
                      WHERE ri.sale_item_id=si.id),0)),0) AS n
                   FROM cash_sale_items si WHERE si.sale_id=?""",
                (row["sale_id"],)).fetchone()["n"]
            total_qty = db.execute(
                "SELECT COALESCE(SUM(quantity),0) AS n FROM cash_sale_items "
                "WHERE sale_id=?", (row["sale_id"],)).fetchone()["n"]
            status = ("returned" if remaining == 0 else
                      "partially_returned" if remaining < total_qty else "paid")
            db.execute("UPDATE cash_sales SET status=? WHERE id=?",
                       (status, row["sale_id"]))
            self._record(db, "cash_sale_return", return_id, comp_id,
                         row["refund_amount_da"], reason,
                         before=f"مرتجع {row['refund_amount_da']:,} دج",
                         after="معكوس؛ أُعيد خصم المخزون والمبلغ")
            return comp_id

    # -- contract / installment transitions ----------------------------
    def cancel_contract(self, contract_id: int, reason: str) -> None:
        require(self.actor, "contracts.transition")
        reason = self._reason(reason)
        with write_transaction(self.database_path) as db:
            contract = db.execute("SELECT * FROM contracts WHERE id=?",
                                  (contract_id,)).fetchone()
            self._guard(db, "contract", contract_id, contract)
            if contract["status"] in ("cancelled", "completed"):
                raise ReversalError(
                    "لا يمكن إلغاء عقد مكتمل أو ملغي من قبل.")
            net_paid = db.execute(
                "SELECT COALESCE(SUM(amount_da),0) AS n FROM payments "
                "WHERE contract_id=?", (contract_id,)).fetchone()["n"]
            if net_paid:
                raise ReversalError(
                    "يوجد مبلغ مقبوض قائم على العقد؛ اعكس التحصيلات "
                    "والمقدم أولًا ثم ألغِ العقد.")
            now = local_now_str()
            for item in db.execute(
                    "SELECT * FROM contract_items WHERE contract_id=?",
                    (contract_id,)).fetchall():
                if item["product_id"]:
                    db.execute(
                        "UPDATE products SET quantity_on_hand="
                        "quantity_on_hand+? WHERE id=?",
                        (item["quantity"], item["product_id"]))
                    db.execute(
                        """INSERT INTO stock_movements
                           (product_id, movement_date, movement_type,
                            quantity_change, reference_type, reference_id, notes)
                           VALUES (?,?,'return',?,'contract_cancellation',?,?)""",
                        (item["product_id"], now, item["quantity"],
                         contract_id,
                         f"إلغاء عقد {contract['contract_number']}: {reason}"))
            db.execute(
                "UPDATE installments SET status='waived' WHERE contract_id=? "
                "AND status IN ('pending','partial','late')", (contract_id,))
            db.execute("UPDATE contracts SET status='cancelled' WHERE id=?",
                       (contract_id,))
            actor = require(self.actor, "contracts.transition")
            db.execute(
                """INSERT INTO financial_reversals
                   (entity_type, entity_id, compensating_id, amount_da,
                    reason, actor_id, created_at) VALUES ('contract',?,NULL,?,?,?,?)""",
                (contract_id, contract["total_price_da"], reason,
                 actor.id, now))
            record_audit(db, actor, "contract_cancelled", "contracts",
                         contract_id, f"إلغاء عقد موثق: {reason}",
                         before=f"الحالة: {contract['status']}",
                         after="الحالة: cancelled؛ عاد المخزون")

    def set_contract_defaulted(self, contract_id: int, reason: str,
                               defaulted: bool = True) -> None:
        actor = require(self.actor, "contracts.transition")
        reason = self._reason(reason)
        target = "defaulted" if defaulted else "active"
        allowed_from = "active" if defaulted else "defaulted"
        with write_transaction(self.database_path) as db:
            contract = db.execute("SELECT * FROM contracts WHERE id=?",
                                  (contract_id,)).fetchone()
            if contract is None:
                raise ReversalError("العقد غير موجود.")
            if contract["status"] != allowed_from:
                raise ReversalError(
                    f"انتقال غير مسموح من حالة {contract['status']} "
                    f"إلى {target}.")
            db.execute("UPDATE contracts SET status=? WHERE id=?",
                       (target, contract_id))
            record_audit(db, actor, "contract_status", "contracts",
                         contract_id,
                         f"{'تعثر' if defaulted else 'إعادة تفعيل'} عقد: {reason}",
                         before=f"الحالة: {allowed_from}",
                         after=f"الحالة: {target}")

    def waive_installment(self, installment_id: int, reason: str) -> None:
        actor = require(self.actor, "contracts.transition")
        reason = self._reason(reason)
        with write_transaction(self.database_path) as db:
            inst = db.execute(
                """SELECT i.*, c.status AS contract_status
                   FROM installments i JOIN contracts c ON c.id=i.contract_id
                   WHERE i.id=?""", (installment_id,)).fetchone()
            self._guard(db, "installment", installment_id, inst)
            if inst["status"] not in ("pending", "partial", "late"):
                raise ReversalError("لا يمكن إعفاء قسط مسدد أو معفى من قبل.")
            paid = db.execute(
                "SELECT COALESCE(SUM(amount_da),0) AS n FROM payments "
                "WHERE installment_id=?", (installment_id,)).fetchone()["n"]
            remaining = inst["amount_due_da"] - paid
            db.execute("UPDATE installments SET status='waived' WHERE id=?",
                       (installment_id,))
            left = db.execute(
                "SELECT COUNT(*) AS n FROM installments WHERE contract_id=? "
                "AND status NOT IN ('paid','waived')",
                (inst["contract_id"],)).fetchone()["n"]
            if left == 0 and inst["contract_status"] == "active":
                db.execute(
                    "UPDATE contracts SET status='completed' WHERE id=?",
                    (inst["contract_id"],))
            db.execute(
                """INSERT INTO financial_reversals
                   (entity_type, entity_id, compensating_id, amount_da,
                    reason, actor_id, created_at)
                   VALUES ('installment',?,NULL,?,?,?,?)""",
                (installment_id, remaining, reason, actor.id,
                 local_now_str()))
            record_audit(db, actor, "installment_waived", "installments",
                         installment_id, f"إعفاء قسط موثق: {reason}",
                         before=f"متبقٍ {remaining:,} دج",
                         after="معفى (waived)")
