"""Cash point-of-sale, receipts and controlled merchandise returns."""
from datetime import datetime
from pathlib import Path
import sqlite3
from daftar_aqsat.database.connection import connect


class SalesValidationError(ValueError): pass


class SalesService:
    def __init__(self,database_path): self.database_path=Path(database_path)

    def create_sale(self,customer_id:int,items:list[dict],payment_method="cash"):
        if not items: raise SalesValidationError("أضف سلعة واحدة على الأقل.")
        if payment_method not in {"cash","bank_transfer","cheque","other"}: raise SalesValidationError("طريقة الدفع غير صالحة.")
        normalized=[]; total=0
        for x in items:
            pid,qty,price=x.get("product_id"),x.get("quantity"),x.get("unit_price_da")
            if not all(isinstance(v,int) for v in (pid,qty,price)) or pid<=0 or qty<=0 or price<0: raise SalesValidationError("بيانات السلعة غير صحيحة.")
            normalized.append((pid,qty,price)); total+=qty*price
        if total<=0: raise SalesValidationError("إجمالي البيع يجب أن يكون أكبر من صفر.")
        with connect(self.database_path) as db:
            if db.execute("SELECT id FROM customers WHERE id=?",(customer_id,)).fetchone() is None: raise SalesValidationError("الزبون غير موجود.")
            session=None
            if payment_method=="cash":
                session=db.execute("SELECT id FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1").fetchone()
                if session is None: raise SalesValidationError("افتح الصندوق قبل البيع النقدي.")
            seq=db.execute("SELECT COUNT(*)+1 n FROM cash_sales").fetchone()["n"]
            sale_number=f"POS-{datetime.now():%Y%m%d}-{seq:06d}"
            cur=db.execute("INSERT INTO cash_sales(sale_number,customer_id,total_da) VALUES(?,?,?)",(sale_number,customer_id,total))
            sale_id=int(cur.lastrowid)
            for pid,qty,price in normalized:
                product=db.execute("SELECT * FROM products WHERE id=? AND active=1",(pid,)).fetchone()
                if product is None: raise SalesValidationError("أحد المنتجات غير موجود أو غير نشط.")
                if product["quantity_on_hand"]<qty: raise SalesValidationError(f"المخزون غير كافٍ للمنتج: {product['name']}.")
                db.execute("INSERT INTO cash_sale_items(sale_id,product_id,description,quantity,unit_price_da,unit_cost_da) VALUES(?,?,?,?,?,?)",
                    (sale_id,pid,product["name"],qty,price,product["purchase_price_da"]))
                db.execute("UPDATE products SET quantity_on_hand=quantity_on_hand-? WHERE id=?",(qty,pid))
                db.execute("INSERT INTO stock_movements(product_id,movement_type,quantity_change,reference_type,reference_id,notes) VALUES(?,'sale',?,'cash_sale',?,?)",
                    (pid,-qty,sale_id,sale_number))
            payseq=db.execute("SELECT COUNT(*)+1 n FROM cash_sale_payments").fetchone()["n"]
            receipt=f"POSR-{datetime.now():%Y%m%d}-{payseq:06d}"
            db.execute("INSERT INTO cash_sale_payments(sale_id,customer_id,cash_session_id,amount_da,payment_method,receipt_number) VALUES(?,?,?,?,?,?)",
                (sale_id,customer_id,session["id"] if session else None,total,payment_method,receipt))
            return sale_id

    def list_sales(self):
        with connect(self.database_path) as db:
            rows=db.execute("""SELECT s.*,c.full_name,
                COALESCE((SELECT SUM(r.refund_amount_da) FROM cash_sale_returns r WHERE r.sale_id=s.id),0) refunded_da
                FROM cash_sales s JOIN customers c ON c.id=s.customer_id ORDER BY s.id DESC""").fetchall()
        return [dict(x) for x in rows]

    def return_item(self,sale_item_id:int,quantity:int,refund_method="cash",notes=""):
        if not isinstance(quantity,int) or quantity<=0: raise SalesValidationError("كمية الإرجاع غير صالحة.")
        if refund_method not in {"cash","bank_transfer","cheque","other"}: raise SalesValidationError("طريقة رد المبلغ غير صالحة.")
        with connect(self.database_path) as db:
            item=db.execute("""SELECT si.*,s.id sale_id FROM cash_sale_items si JOIN cash_sales s ON s.id=si.sale_id WHERE si.id=?""",(sale_item_id,)).fetchone()
            if item is None: raise SalesValidationError("بند البيع غير موجود.")
            already=db.execute("SELECT COALESCE(SUM(quantity),0) n FROM cash_sale_return_items WHERE sale_item_id=?",(sale_item_id,)).fetchone()["n"]
            remaining=item["quantity"]-already
            if quantity>remaining: raise SalesValidationError(f"الكمية تتجاوز المتبقي القابل للإرجاع ({remaining}).")
            amount=quantity*item["unit_price_da"]
            session=None
            if refund_method=="cash":
                session=db.execute("SELECT id FROM cash_sessions WHERE status='open' ORDER BY id DESC LIMIT 1").fetchone()
                if session is None: raise SalesValidationError("افتح الصندوق قبل رد مبلغ نقدي.")
            cur=db.execute("INSERT INTO cash_sale_returns(sale_id,cash_session_id,refund_amount_da,refund_method,notes) VALUES(?,?,?,?,?)",
                (item["sale_id"],session["id"] if session else None,amount,refund_method,notes))
            return_id=int(cur.lastrowid)
            db.execute("INSERT INTO cash_sale_return_items(return_id,sale_item_id,quantity,amount_da) VALUES(?,?,?,?)",(return_id,sale_item_id,quantity,amount))
            db.execute("UPDATE products SET quantity_on_hand=quantity_on_hand+? WHERE id=?",(quantity,item["product_id"]))
            db.execute("INSERT INTO stock_movements(product_id,movement_type,quantity_change,reference_type,reference_id,notes) VALUES(?,'return',?,'cash_sale_return',?,?)",
                (item["product_id"],quantity,return_id,"مرتجع بيع نقدي"))
            remaining_total=db.execute("""SELECT SUM(si.quantity-COALESCE((SELECT SUM(ri.quantity) FROM cash_sale_return_items ri WHERE ri.sale_item_id=si.id),0)) n
                FROM cash_sale_items si WHERE si.sale_id=?""",(item["sale_id"],)).fetchone()["n"]
            db.execute("UPDATE cash_sales SET status=? WHERE id=?",("returned" if remaining_total==0 else "partially_returned",item["sale_id"]))
            return return_id

    def sale_items(self,sale_id):
        with connect(self.database_path) as db:
            return [dict(x) for x in db.execute("""SELECT si.*,
                si.quantity-COALESCE((SELECT SUM(ri.quantity) FROM cash_sale_return_items ri WHERE ri.sale_item_id=si.id),0) remaining_qty
                FROM cash_sale_items si WHERE si.sale_id=?""",(sale_id,)).fetchall()]
