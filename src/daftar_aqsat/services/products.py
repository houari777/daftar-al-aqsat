"""Product catalog and auditable stock movements; prices use integer DZD."""
from __future__ import annotations
from pathlib import Path
import sqlite3

from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.core.local_time import local_now_str
from daftar_aqsat.core.pagination import DEFAULT_PAGE_SIZE, Page, normalize_page
from daftar_aqsat.database.connection import connect, write_transaction


class ProductValidationError(ValueError):
    pass


class ProductService:
    def __init__(self, database_path: str | Path, actor=None):
        self.actor = actor
        self.database_path = Path(database_path)

    @staticmethod
    def _validate(name, purchase_price_da, cash_price_da, installment_price_da, quantity, reorder_level):
        if not (name or "").strip():
            raise ProductValidationError("اسم المنتج إلزامي.")
        for label, value in (
            ("سعر الشراء", purchase_price_da), ("سعر البيع النقدي", cash_price_da),
            ("سعر البيع بالتقسيط", installment_price_da), ("الكمية", quantity),
            ("حد التنبيه", reorder_level),
        ):
            if not isinstance(value, int) or value < 0:
                raise ProductValidationError(f"{label} يجب أن يكون عدداً صحيحاً غير سالب.")

    def create(
        self, name: str, sku: str | None = None, category: str | None = None,
        purchase_price_da: int = 0, cash_price_da: int = 0,
        installment_price_da: int = 0, opening_quantity: int = 0,
        reorder_level: int = 0,
    ) -> int:
        require(self.actor, "products.manage")
        self._validate(name, purchase_price_da, cash_price_da, installment_price_da, opening_quantity, reorder_level)
        sku_value = (sku or "").strip() or None
        try:
            with connect(self.database_path) as db:
                cur = db.execute(
                    """INSERT INTO products
                    (sku, name, category, purchase_price_da, cash_price_da,
                     installment_price_da, quantity_on_hand, reorder_level)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (sku_value, name.strip(), (category or "").strip() or None,
                     purchase_price_da, cash_price_da, installment_price_da,
                     opening_quantity, reorder_level),
                )
                product_id = int(cur.lastrowid)
                if opening_quantity:
                    db.execute(
                        """INSERT INTO stock_movements
                        (product_id, movement_date, movement_type, quantity_change,
                         reference_type, notes)
                        VALUES (?, ?, 'adjustment', ?, 'opening_balance',
                                'الرصيد الافتتاحي')""",
                        (product_id, local_now_str(), opening_quantity),
                    )
                return product_id
        except sqlite3.IntegrityError as exc:
            raise ProductValidationError("رمز المنتج مستخدم من قبل أو توجد بيانات غير صحيحة.") from exc

    def update(
        self, product_id: int, name: str, sku: str | None = None,
        category: str | None = None, purchase_price_da: int = 0,
        cash_price_da: int = 0, installment_price_da: int = 0,
        reorder_level: int = 0,
    ) -> None:
        require(self.actor, "products.manage")
        self._validate(name, purchase_price_da, cash_price_da, installment_price_da, 0, reorder_level)
        try:
            with connect(self.database_path) as db:
                cur = db.execute(
                    """UPDATE products SET sku=?, name=?, category=?, purchase_price_da=?,
                    cash_price_da=?, installment_price_da=?, reorder_level=? WHERE id=?""",
                    ((sku or "").strip() or None, name.strip(), (category or "").strip() or None,
                     purchase_price_da, cash_price_da, installment_price_da, reorder_level, product_id),
                )
                if cur.rowcount == 0:
                    raise LookupError("المنتج غير موجود.")
        except sqlite3.IntegrityError as exc:
            raise ProductValidationError("رمز المنتج مستخدم من قبل.") from exc

    def get(self, product_id: int) -> dict | None:
        require(self.actor, "products.view")
        with connect(self.database_path) as db:
            row = db.execute(
                "SELECT * FROM products WHERE id=? AND active=1",
                (product_id,)).fetchone()
        return dict(row) if row else None

    _SEARCH_WHERE = """active=1 AND (?='%%' OR name LIKE ? OR COALESCE(sku,'') LIKE ? OR COALESCE(category,'') LIKE ?)
                  AND (?=0 OR quantity_on_hand <= reorder_level)"""

    def count(self, search: str = "", low_stock_only: bool = False) -> int:
        require(self.actor, "products.view")
        term = f"%{search.strip()}%"
        with connect(self.database_path) as db:
            return int(db.execute(
                f"SELECT COUNT(*) FROM products WHERE {self._SEARCH_WHERE}",
                (term, term, term, term, int(low_stock_only))).fetchone()[0])

    def list_page(self, search: str = "", low_stock_only: bool = False,
                  page: int = 1, page_size: int = DEFAULT_PAGE_SIZE) -> Page[dict]:
        total = self.count(search, low_stock_only)
        current, size, offset = normalize_page(page, page_size, total)
        return Page(self.list(search, low_stock_only, limit=size, offset=offset),
                    total, current, size)

    def list(self, search: str = "", low_stock_only: bool = False,
             limit: int = 500, offset: int = 0) -> list[dict]:
        require(self.actor, "products.view")
        term = f"%{search.strip()}%"
        with connect(self.database_path) as db:
            rows = db.execute(
                f"""SELECT * FROM products
                WHERE {self._SEARCH_WHERE}
                ORDER BY name COLLATE NOCASE LIMIT ? OFFSET ?""",
                (term, term, term, term, int(low_stock_only),
                 max(1, min(limit, 1000)), max(0, offset)),
            ).fetchall()
        return [dict(row) for row in rows]

    def adjust_stock(
        self, product_id: int, quantity_change: int, movement_type: str,
        notes: str | None = None, reference_type: str | None = None,
        reference_id: int | None = None,
    ) -> int:
        require(self.actor, "products.manage")
        if not isinstance(quantity_change, int) or quantity_change == 0:
            raise ProductValidationError("يجب أن تكون حركة المخزون كمية صحيحة غير صفرية.")
        if movement_type not in {"purchase", "sale", "return", "adjustment", "damage"}:
            raise ProductValidationError("نوع حركة المخزون غير صالح.")
        if movement_type in {"purchase", "return"} and quantity_change < 0:
            raise ProductValidationError("حركة الشراء أو المرتجع يجب أن تزيد المخزون.")
        if movement_type in {"sale", "damage"} and quantity_change > 0:
            raise ProductValidationError("حركة البيع أو التلف يجب أن تنقص المخزون.")
        with write_transaction(self.database_path) as db:
            row = db.execute(
                "SELECT quantity_on_hand FROM products WHERE id=? AND active=1", (product_id,)
            ).fetchone()
            if row is None:
                raise LookupError("المنتج غير موجود أو غير نشط.")
            new_quantity = row["quantity_on_hand"] + quantity_change
            if new_quantity < 0:
                raise ProductValidationError("الكمية المطلوبة أكبر من المخزون المتوفر.")
            db.execute(
                "UPDATE products SET quantity_on_hand=? WHERE id=?",
                (new_quantity, product_id),
            )
            cur = db.execute(
                """INSERT INTO stock_movements
                (product_id, movement_date, movement_type, quantity_change,
                 reference_type, reference_id, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (product_id, local_now_str(), movement_type, quantity_change,
                 reference_type, reference_id, notes),
            )
            return int(cur.lastrowid)

    def movements(self, product_id: int) -> list[dict]:
        require(self.actor, "products.view")
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT * FROM stock_movements WHERE product_id=?
                ORDER BY movement_date DESC, id DESC""", (product_id,)
            ).fetchall()
        return [dict(row) for row in rows]
