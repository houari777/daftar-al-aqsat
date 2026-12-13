"""Cash point-of-sale, receipts and controlled merchandise returns."""
from pathlib import Path

from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.core.local_time import local_now_str, validate_payment_method
from daftar_aqsat.database.connection import (
    connect, next_document_number, write_transaction,
)


class SalesValidationError(ValueError):
    pass


class SalesService:
    def __init__(self, database_path, actor=None):
        self.actor = actor
        self.database_path = Path(database_path)

    def create_sale(self, customer_id: int, items: list[dict],
                    payment_method: str = "cash",
                    discount_approved: bool = False,
                    discount_reason: str = ""):
        """Create a POS sale.

        Any line priced at zero or below its purchase cost is a discount
        that must be explicitly approved with a documented reason; the
        approval and reason are stored on the sale itself.
        """
        require(self.actor, "sales.create")
        if not items:
            raise SalesValidationError("أضف سلعة واحدة على الأقل.")
        try:
            validate_payment_method(payment_method)
        except ValueError as exc:
            raise SalesValidationError(str(exc)) from exc
        normalized = []
        total = 0
        for x in items:
            pid, qty, price = x.get("product_id"), x.get("quantity"), x.get("unit_price_da")
            if (not all(isinstance(v, int) for v in (pid, qty, price))
                    or pid <= 0 or qty <= 0 or price < 0):
                raise SalesValidationError("بيانات السلعة غير صحيحة.")
            normalized.append((pid, qty, price))
            total += qty * price
        reason = (discount_reason or "").strip()
        with write_transaction(self.database_path) as db:
            if db.execute("SELECT id FROM customers WHERE id=?",
                          (customer_id,)).fetchone() is None:
                raise SalesValidationError("الزبون غير موجود.")
            products = {}
            discounted = []
            for pid, qty, price in normalized:
                product = db.execute(
                    "SELECT * FROM products WHERE id=? AND active=1", (pid,)
                ).fetchone()
                if product is None:
                    raise SalesValidationError("أحد المنتجات غير موجود أو غير نشط.")
                products[pid] = product
                if price == 0 or price < product["purchase_price_da"]:
                    discounted.append(product["name"])
            if discounted and discount_approved:
                # A cashier cannot approve their own below-cost discount.
                require(self.actor, "sales.discount_approve")
            if discounted and not (discount_approved and reason):
                raise SalesValidationError(
                    "بيع بسعر صفر أو أقل من التكلفة يحتاج اعتماد خصم صريحاً "
                    "مع سبب موثق. الأصناف المعنية: " + "، ".join(discounted))
            # Aggregate quantities per product so duplicate lines cannot
            # jointly oversell the available stock.
            wanted: dict[int, int] = {}
            for pid, qty, _price in normalized:
                wanted[pid] = wanted.get(pid, 0) + qty
            for pid, qty in wanted.items():
                if products[pid]["quantity_on_hand"] < qty:
                    raise SalesValidationError(
                        f"المخزون غير كافٍ للمنتج: {products[pid]['name']}.")
            session = None
            if payment_method == "cash" and total > 0:
                session = db.execute(
                    "SELECT id FROM cash_sessions WHERE status='open' "
                    "ORDER BY id DESC LIMIT 1").fetchone()
                if session is None:
                    raise SalesValidationError("افتح الصندوق قبل البيع النقدي.")
            now = local_now_str()
            sale_number = next_document_number(
                db, "cash_sale", "POS", now[:10].replace("-", ""))
            cur = db.execute(
                """INSERT INTO cash_sales
                   (sale_number, customer_id, sale_date, total_da,
                    discount_approved, discount_reason)
                   VALUES (?,?,?,?,?,?)""",
                (sale_number, customer_id, now, total,
                 int(bool(discounted and discount_approved)),
                 reason if discounted else None),
            )
            sale_id = int(cur.lastrowid)
            for pid, qty, price in normalized:
                product = products[pid]
                db.execute(
                    """INSERT INTO cash_sale_items
                       (sale_id, product_id, description, quantity,
                        unit_price_da, unit_cost_da) VALUES (?,?,?,?,?,?)""",
                    (sale_id, pid, product["name"], qty, price,
                     product["purchase_price_da"]))
                db.execute(
                    "UPDATE products SET quantity_on_hand=quantity_on_hand-? "
                    "WHERE id=?", (qty, pid))
                db.execute(
                    """INSERT INTO stock_movements
                       (product_id, movement_date, movement_type, quantity_change,
                        reference_type, reference_id, notes)
                       VALUES (?,?,'sale',?,'cash_sale',?,?)""",
                    (pid, now, -qty, sale_id, sale_number))
            if total > 0:
                receipt = next_document_number(
                    db, "cash_sale_receipt", "POSR", now[:10].replace("-", ""))
                db.execute(
                    """INSERT INTO cash_sale_payments
                       (sale_id, customer_id, cash_session_id, payment_date,
                        amount_da, payment_method, receipt_number)
                       VALUES (?,?,?,?,?,?,?)""",
                    (sale_id, customer_id,
                     session["id"] if session else None, now, total,
                     payment_method, receipt))
            return sale_id

    def list_sales(self):
        require(self.actor, "sales.create")
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT s.*, c.full_name,
                   COALESCE((SELECT SUM(r.refund_amount_da)
                             FROM cash_sale_returns r WHERE r.sale_id=s.id),0)
                     AS refunded_da
                   FROM cash_sales s JOIN customers c ON c.id=s.customer_id
                   ORDER BY s.id DESC""").fetchall()
        return [dict(x) for x in rows]

    def original_payment_method(self, sale_id: int) -> str | None:
        require(self.actor, "sales.return")
        with connect(self.database_path) as db:
            row = db.execute(
                """SELECT payment_method FROM cash_sale_payments
                   WHERE sale_id=? ORDER BY id LIMIT 1""", (sale_id,)).fetchone()
        return row[0] if row else None

    def return_item(self, sale_item_id: int, quantity: int,
                    refund_method: str = "cash", notes: str = "",
                    refund_override_confirmed: bool = False,
                    refund_override_reason: str = ""):
        """Return merchandise, refunding by the original payment method.

        A different refund method (above all cash out of the drawer for a
        bank-paid sale) requires explicit confirmation and a documented
        reason, both stored on the return.
        """
        require(self.actor, "sales.return")
        if not isinstance(quantity, int) or quantity <= 0:
            raise SalesValidationError("كمية الإرجاع غير صالحة.")
        try:
            validate_payment_method(refund_method)
        except ValueError as exc:
            raise SalesValidationError(str(exc)) from exc
        override_reason = (refund_override_reason or "").strip()
        with write_transaction(self.database_path) as db:
            item = db.execute(
                """SELECT si.*, s.id AS sale_id FROM cash_sale_items si
                   JOIN cash_sales s ON s.id=si.sale_id WHERE si.id=?""",
                (sale_item_id,)).fetchone()
            if item is None:
                raise SalesValidationError("بند البيع غير موجود.")
            sale_status = db.execute(
                "SELECT status FROM cash_sales WHERE id=?",
                (item["sale_id"],)).fetchone()[0]
            if sale_status == "cancelled":
                raise SalesValidationError("هذا البيع ملغي/معكوس؛ لا مرتجع عليه.")
            already = db.execute(
                """SELECT COALESCE(SUM(quantity),0) AS n
                   FROM cash_sale_return_items WHERE sale_item_id=?""",
                (sale_item_id,)).fetchone()["n"]
            remaining = item["quantity"] - already
            if quantity > remaining:
                raise SalesValidationError(
                    f"الكمية تتجاوز المتبقي القابل للإرجاع ({remaining}).")
            amount = quantity * item["unit_price_da"]
            original = db.execute(
                """SELECT payment_method FROM cash_sale_payments
                   WHERE sale_id=? ORDER BY id LIMIT 1""",
                (item["sale_id"],)).fetchone()
            original_method = original[0] if original else None
            differing = (
                amount > 0 and original_method is not None
                and refund_method != original_method)
            if differing and not (refund_override_confirmed and override_reason):
                raise SalesValidationError(
                    "طريقة رد المبلغ تختلف عن طريقة الدفع الأصلية للبيع. "
                    "أكّد الاستثناء صراحة ووثّق سببه، خصوصاً عند رد نقد "
                    "من الصندوق مقابل بيع مدفوع بنكياً.")
            session = None
            if refund_method == "cash" and amount > 0:
                session = db.execute(
                    "SELECT id FROM cash_sessions WHERE status='open' "
                    "ORDER BY id DESC LIMIT 1").fetchone()
                if session is None:
                    raise SalesValidationError("افتح الصندوق قبل رد مبلغ نقدي.")
            now = local_now_str()
            cur = db.execute(
                """INSERT INTO cash_sale_returns
                   (sale_id, cash_session_id, return_date, refund_amount_da,
                    refund_method, refund_override_reason, notes)
                   VALUES (?,?,?,?,?,?,?)""",
                (item["sale_id"], session["id"] if session else None, now,
                 amount, refund_method,
                 override_reason if differing else None, notes))
            return_id = int(cur.lastrowid)
            db.execute(
                """INSERT INTO cash_sale_return_items
                   (return_id, sale_item_id, quantity, amount_da)
                   VALUES (?,?,?,?)""",
                (return_id, sale_item_id, quantity, amount))
            db.execute(
                "UPDATE products SET quantity_on_hand=quantity_on_hand+? "
                "WHERE id=?", (quantity, item["product_id"]))
            db.execute(
                """INSERT INTO stock_movements
                   (product_id, movement_date, movement_type, quantity_change,
                    reference_type, reference_id, notes)
                   VALUES (?,?,'return',?,'cash_sale_return',?,?)""",
                (item["product_id"], now, quantity, return_id, "مرتجع بيع نقدي"))
            remaining_total = db.execute(
                """SELECT SUM(si.quantity - COALESCE(
                     (SELECT SUM(ri.quantity) FROM cash_sale_return_items ri
                      WHERE ri.sale_item_id=si.id),0)) AS n
                   FROM cash_sale_items si WHERE si.sale_id=?""",
                (item["sale_id"],)).fetchone()["n"]
            db.execute(
                "UPDATE cash_sales SET status=? WHERE id=?",
                ("returned" if remaining_total == 0 else "partially_returned",
                 item["sale_id"]))
            return return_id

    def sale_items(self, sale_id):
        require(self.actor, "sales.create")
        with connect(self.database_path) as db:
            return [dict(x) for x in db.execute(
                """SELECT si.*,
                   si.quantity - COALESCE(
                     (SELECT SUM(ri.quantity) FROM cash_sale_return_items ri
                      WHERE ri.sale_item_id=si.id),0) AS remaining_qty
                   FROM cash_sale_items si WHERE si.sale_id=?""",
                (sale_id,)).fetchall()]
