"""Arabic product and stock management screen."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QInputDialog,
)

from daftar_aqsat.core.permissions import can
from daftar_aqsat.services.products import ProductService, ProductValidationError
from daftar_aqsat.ui.components import PaginationBar, confirm_summary
from daftar_aqsat.ui.operations_dialogs import StockCountDialog


class ProductDialog(QDialog):
    def __init__(self, product=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("إضافة منتج" if product is None else "تعديل منتج")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumWidth(440)
        form = QFormLayout(self)
        self.name = QLineEdit(product["name"] if product else "")
        self.sku = QLineEdit((product["sku"] or "") if product else "")
        self.category = QLineEdit((product["category"] or "") if product else "")
        self.purchase = self._spin(product["purchase_price_da"] if product else 0, " دج")
        self.cash = self._spin(product["cash_price_da"] if product else 0, " دج")
        self.installment = self._spin(product["installment_price_da"] if product else 0, " دج")
        self.reorder = self._spin(product["reorder_level"] if product else 0, "")
        self.opening = self._spin(0, "")
        form.addRow("اسم المنتج *", self.name)
        form.addRow("رمز SKU", self.sku)
        form.addRow("الفئة", self.category)
        form.addRow("سعر الشراء", self.purchase)
        form.addRow("سعر البيع نقداً", self.cash)
        form.addRow("سعر البيع بالتقسيط", self.installment)
        form.addRow("حد التنبيه", self.reorder)
        if product is None:
            form.addRow("الكمية الافتتاحية", self.opening)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    @staticmethod
    def _spin(value, suffix):
        field = QSpinBox()
        field.setRange(0, 2_000_000_000)
        field.setValue(value)
        field.setSuffix(suffix)
        return field

    def values(self):
        return {
            "name": self.name.text(), "sku": self.sku.text(),
            "category": self.category.text(),
            "purchase_price_da": self.purchase.value(),
            "cash_price_da": self.cash.value(),
            "installment_price_da": self.installment.value(),
            "reorder_level": self.reorder.value(),
        }


class ProductsPage(QWidget):
    def __init__(self, database_path, actor=None, parent=None):
        super().__init__(parent)
        self.actor = actor
        self.database_path = Path(database_path)
        self.service = ProductService(Path(database_path), actor=actor)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root = QVBoxLayout(self)
        title = QLabel("المنتجات والمخزون")
        title.setObjectName("pageTitle")
        root.addWidget(title)
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("بحث باسم المنتج أو الرمز أو الفئة...")
        self._page = 1
        self.search.textChanged.connect(self._filter_changed)
        self.low_stock = QCheckBox("المخزون المنخفض فقط")
        self.low_stock.stateChanged.connect(self._filter_changed)
        add = QPushButton("＋ إضافة منتج")
        add.clicked.connect(self.add_product)
        edit = QPushButton("تعديل")
        edit.clicked.connect(self.edit_product)
        movement = QPushButton("حركة مخزون")
        movement.clicked.connect(self.stock_movement)
        stock_count = QPushButton("جرد المخزون")
        stock_count.clicked.connect(self.stock_count)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.low_stock)
        bar.addWidget(add)
        bar.addWidget(edit)
        bar.addWidget(movement)
        bar.addWidget(stock_count)
        for _btn in (add, edit, movement):
            _btn.setVisible(can(actor, "products.manage"))
        stock_count.setVisible(can(actor, "stock.count"))
        root.addLayout(bar)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["SKU", "المنتج", "الفئة", "سعر الشراء", "نقداً", "تقسيط", "الكمية"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(self.edit_product)
        root.addWidget(self.table, 1)
        self.pagination = PaginationBar()
        self.pagination.page_changed.connect(self._page_changed)
        root.addWidget(self.pagination)
        self.status = QLabel()
        root.addWidget(self.status)
        self.refresh()

    def _filter_changed(self, *_):
        self._page = 1
        self.refresh()

    def _page_changed(self, page):
        self._page = page
        self.refresh()

    def refresh(self, *_):
        result = self.service.list_page(
            self.search.text(), self.low_stock.isChecked(), self._page)
        self._page = result.page
        products = result.items
        self.pagination.set_page(result)
        self.table.setRowCount(len(products))
        for i, product in enumerate(products):
            values = (
                product["sku"] or "—", product["name"], product["category"] or "—",
                f'{product["purchase_price_da"]:,} دج',
                f'{product["cash_price_da"]:,} دج',
                f'{product["installment_price_da"]:,} دج',
                str(product["quantity_on_hand"]),
            )
            for j, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setData(Qt.ItemDataRole.UserRole, product["id"])
                self.table.setItem(i, j, cell)
        self.status.setText(f"إجمالي المنتجات: {result.total:,}")

    def selected_id(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, "اختيار منتج", "حدد منتجاً أولاً.")
            return None
        return self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def add_product(self):
        dialog = ProductDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            values = dialog.values()
            self.service.create(**values, opening_quantity=dialog.opening.value())
            self.refresh()
        except (ProductValidationError, ValueError) as exc:
            QMessageBox.warning(self, "بيانات غير صحيحة", str(exc))

    def edit_product(self):
        product_id = self.selected_id()
        if product_id is None:
            return
        product = self.service.get(product_id)
        if product is None:
            return
        dialog = ProductDialog(product, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.service.update(product_id, **dialog.values())
            self.refresh()
        except (ProductValidationError, ValueError, LookupError) as exc:
            QMessageBox.warning(self, "تعذر التعديل", str(exc))

    def stock_count(self):
        dialog = StockCountDialog(self.database_path, actor=self.actor,
                                  parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.refresh()

    def stock_movement(self):
        product_id = self.selected_id()
        if product_id is None:
            return
        product = self.service.get(product_id)
        if product is None:
            return
        amount, ok = QInputDialog.getInt(
            self, "حركة المخزون", "الكمية (موجب للإضافة وسالب للإخراج):", 1, -2_000_000_000, 2_000_000_000
        )
        if not ok or amount == 0:
            return
        options = ["شراء", "بيع", "مرتجع", "تسوية", "تلف"]
        label, ok = QInputDialog.getItem(self, "نوع الحركة", "اختر نوع الحركة:", options, 0, False)
        if not ok:
            return
        movement_type = {
            "شراء": "purchase", "بيع": "sale", "مرتجع": "return",
            "تسوية": "adjustment", "تلف": "damage",
        }[label]
        if not confirm_summary(
                self, "تأكيد حركة مخزون",
                f"المنتج: {product['name']}\n"
                f"النوع: {label}\n"
                f"الكمية: {amount:+,} — المخزون الحالي: "
                f"{product['quantity_on_hand']:,} ← "
                f"{product['quantity_on_hand'] + amount:,}",
                "تسجيل الحركة"):
            return
        try:
            self.service.adjust_stock(product_id, amount, movement_type)
            self.refresh()
        except (ProductValidationError, LookupError) as exc:
            QMessageBox.warning(self, "تعذر تسجيل الحركة", str(exc))
