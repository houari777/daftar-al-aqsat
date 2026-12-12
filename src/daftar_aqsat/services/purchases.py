"""Supplier, purchase, payable and supplier-payment ledger."""
from pathlib import Path
import sqlite3

from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.core.local_time import (
    local_now_str, parse_business_date, validate_payment_method,
)
from daftar_aqsat.database.connection import connect, next_document_number, write_transaction


class PurchaseValidationError(ValueError):
    pass


class SupplierService:
    def __init__(self, database_path: str | Path, actor=None):
        self.actor = actor
        self.database_path = Path(database_path)

    def create(self, name: str, phone: str = "", address: str = "", notes: str = "") -> int:
        require(self.actor, "suppliers.manage")
        if not name.strip():
            raise PurchaseValidationError("اسم المورد إلزامي.")
        with connect(self.database_path) as db:
            cur = db.execute(
                "INSERT INTO suppliers(name,phone,address,notes) VALUES(?,?,?,?)",
                (name.strip(), phone.strip(), address.strip(), notes.strip()),
            )
            return int(cur.lastrowid)

    def list(self, search: str = "") -> list[dict]:
        require(self.actor, "suppliers.view")
        term = f"%{search.strip()}%"
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT s.*, COALESCE((SELECT SUM(p.total_da - COALESCE(
                     (SELECT SUM(sp.amount_da) FROM supplier_payments sp
                      WHERE sp.purchase_id=p.id),0))
                FROM purchases p WHERE p.supplier_id=s.id),0) AS balance_da
                FROM suppliers s WHERE s.name LIKE ? OR COALESCE(s.phone,'') LIKE ?
                ORDER BY s.name""", (term, term)
            ).fetchall()
        return [dict(x) for x in rows]


class PurchaseService:
    def __init__(self, database_path: str | Path, actor=None):
        self.actor = actor
        self.database_path = Path(database_path)

    def create(self, supplier_id: int, items: list[dict], invoice_number: str = "",
               purchase_date: str | None = None, paid_da: int = 0, notes: str = "",
               payment_method: str = "cash") -> int:
        require(self.actor, "purchases.manage")
        if not items:
            raise PurchaseValidationError("أضف منتجاً واحداً على الأقل إلى الفاتورة.")
        if not isinstance(paid_da, int) or paid_da < 0:
            raise PurchaseValidationError("المبلغ المدفوع غير صالح.")
        try:
            validate_payment_method(payment_method)
            purchased_on = parse_business_date(purchase_date, "تاريخ الفاتورة").isoformat()
        except ValueError as exc:
            raise PurchaseValidationError(str(exc)) from exc
        normalized = []
        total = 0
        for item in items:
            product_id, quantity, unit_cost = item.get("product_id"), item.get("quantity"), item.get("unit_cost_da")
            if not all(isinstance(v, int) for v in (product_id, quantity, unit_cost)) or product_id <= 0 or quantity <= 0 or unit_cost < 0:
                raise PurchaseValidationError("بيانات أحد أسطر الفاتورة غير صحيحة.")
            normalized.append((product_id, quantity, unit_cost))
            total += quantity * unit_cost
        if paid_da > total:
            raise PurchaseValidationError("المبلغ المدفوع أكبر من إجمالي الفاتورة.")
        try:
            with write_transaction(self.database_path) as db:
                if db.execute("SELECT id FROM suppliers WHERE id=?", (supplier_id,)).fetchone() is None:
                    raise PurchaseValidationError("المورد غير موجود.")
                if paid_da and payment_method == "cash":
                    session = db.execute("SELECT id FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1").fetchone()
                    if session is None:
                        raise PurchaseValidationError("افتح الصندوق قبل تسجيل دفع نقدي للمورد.")
                    cash_session_id = session["id"]
                else:
                    cash_session_id = None
                cur = db.execute(
                    """INSERT INTO purchases(supplier_id,invoice_number,purchase_date,total_da,paid_da,notes)
                    VALUES(?,?,?,?,?,?)""",
                    (supplier_id, invoice_number.strip() or None, purchased_on, total, 0, notes.strip()),
                )
                purchase_id = int(cur.lastrowid)
                for product_id, quantity, unit_cost in normalized:
                    if db.execute("SELECT id FROM products WHERE id=? AND active=1", (product_id,)).fetchone() is None:
                        raise PurchaseValidationError(f"المنتج رقم {product_id} غير موجود أو غير نشط.")
                    db.execute(
                        "INSERT INTO purchase_items(purchase_id,product_id,quantity,unit_cost_da) VALUES(?,?,?,?)",
                        (purchase_id, product_id, quantity, unit_cost),
                    )
                    db.execute("UPDATE products SET quantity_on_hand=quantity_on_hand+?, purchase_price_da=? WHERE id=?",
                               (quantity, unit_cost, product_id))
                    db.execute(
                        """INSERT INTO stock_movements(product_id,movement_date,movement_type,quantity_change,reference_type,reference_id,notes)
                        VALUES(?,?,'purchase',?,'purchase',?,?)""",
                        (product_id, local_now_str(), quantity, purchase_id,
                         f"فاتورة شراء {invoice_number}".strip()),
                    )
                if paid_da:
                    now = local_now_str()
                    receipt = next_document_number(
                        db, "supplier_payment_receipt", "SUP",
                        now[:10].replace("-", ""))
                    db.execute(
                        """INSERT INTO supplier_payments(purchase_id,supplier_id,cash_session_id,payment_date,
                        amount_da,payment_method,receipt_number,notes) VALUES(?,?,?,?,?,?,?,?)""",
                        (purchase_id, supplier_id, cash_session_id, now,
                         paid_da, payment_method, receipt, "دفعة عند تسجيل الفاتورة"),
                    )
                return purchase_id
        except sqlite3.IntegrityError as exc:
            raise PurchaseValidationError("تعذر حفظ فاتورة الشراء بسبب تعارض في البيانات.") from exc

    def pay(self, purchase_id: int, amount_da: int, payment_method: str = "cash", notes: str = "") -> int:
        require(self.actor, "purchases.manage")
        if not isinstance(amount_da, int) or amount_da <= 0:
            raise PurchaseValidationError("مبلغ التسديد يجب أن يكون أكبر من صفر.")
        try:
            validate_payment_method(payment_method)
        except ValueError as exc:
            raise PurchaseValidationError(str(exc)) from exc
        with write_transaction(self.database_path) as db:
            purchase = db.execute("SELECT * FROM purchases WHERE id=?", (purchase_id,)).fetchone()
            if purchase is None:
                raise PurchaseValidationError("فاتورة الشراء غير موجودة.")
            paid_total = db.execute(
                "SELECT COALESCE(SUM(amount_da),0) AS n FROM supplier_payments WHERE purchase_id=?",
                (purchase_id,),
            ).fetchone()["n"]
            balance = purchase["total_da"] - paid_total
            if amount_da > balance:
                raise PurchaseValidationError(f"المبلغ يتجاوز الدين المتبقي ({balance:,} دج).")
            session_id = None
            if payment_method == "cash":
                session = db.execute("SELECT id FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1").fetchone()
                if session is None:
                    raise PurchaseValidationError("افتح الصندوق قبل التسديد النقدي للمورد.")
                session_id = session["id"]
            now = local_now_str()
            receipt = next_document_number(
                db, "supplier_payment_receipt", "SUP", now[:10].replace("-", ""))
            cur = db.execute(
                """INSERT INTO supplier_payments(purchase_id,supplier_id,cash_session_id,payment_date,
                amount_da,payment_method,receipt_number,notes) VALUES(?,?,?,?,?,?,?,?)""",
                (purchase_id, purchase["supplier_id"], session_id, now, amount_da,
                 payment_method, receipt, notes.strip()),
            )
            # purchases.paid_da cache is synced from the ledger by trigger.
            return int(cur.lastrowid)

    def list(self, supplier_id: int | None = None) -> list[dict]:
        require(self.actor, "suppliers.view")
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT p.*, s.name AS supplier_name,
                COALESCE((SELECT SUM(sp.amount_da) FROM supplier_payments sp WHERE sp.purchase_id=p.id),0) AS paid_total_da
                FROM purchases p JOIN suppliers s ON s.id=p.supplier_id
                WHERE (? IS NULL OR p.supplier_id=?) ORDER BY p.id DESC""",
                (supplier_id, supplier_id),
            ).fetchall()
        result = [dict(x) for x in rows]
        for row in result:
            row["balance_da"] = row["total_da"] - row["paid_total_da"]
        return result
