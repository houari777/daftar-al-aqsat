"""Specialised operation dialogs wired to ``OperationsService``.

Each dialog loads real data, shows a live preview computed by the service
layer (allocation, schedule, difference, returnable quantities), asks for
a summary confirmation, then calls the mutating service method — which
re-checks permissions and validation inside its transaction.  Nothing
here writes to the database directly.
"""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog,
    QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from daftar_aqsat.core.local_time import local_today
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.operations import OperationsService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.ui.components import SearchableComboBox, confirm_summary
from daftar_aqsat.ui.theme import TOKENS

PAYMENT_METHODS = [("نقداً", "cash"), ("تحويل بنكي", "bank_transfer"),
                   ("صك", "cheque"), ("أخرى", "other")]
MAINTENANCE_STATUSES = [
    ("مستلم", "received"), ("تشخيص", "diagnosing"),
    ("بانتظار القطع", "waiting_parts"), ("قيد الإصلاح", "repairing"),
    ("جاهز", "ready"), ("سُلّم للزبون", "delivered"), ("ملغي", "cancelled"),
]


def money(value):
    return f"{int(value or 0):,} دج"


def _spin(value=0, maximum=2_000_000_000, suffix=""):
    field = QSpinBox()
    field.setRange(0, maximum)
    field.setValue(int(value or 0))
    if suffix:
        field.setSuffix(suffix)
    return field


def _method_combo(include_credit=False):
    combo = QComboBox()
    if include_credit:
        combo.addItem("خصم من دين المورد (آجل)", "credit")
    for label, key in PAYMENT_METHODS:
        combo.addItem(label, key)
    return combo


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setProperty("editableTable", True)
    table.setHorizontalHeaderLabels(headers)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    return table


def _cell(text, color=None):
    item = QTableWidgetItem(str(text))
    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    if color:
        item.setForeground(QColor(color))
    return item


def _set_combo_data(combo, value):
    if value is None:
        return
    index = combo.findData(value)
    if index >= 0:
        combo.setCurrentIndex(index)


class _BaseDialog(QDialog):
    def __init__(self, database_path, actor, title, parent=None):
        super().__init__(parent)
        self.db = Path(database_path)
        self.actor = actor
        self.ops = OperationsService(self.db, actor=actor)
        self.customers = CustomerService(self.db, actor=actor)
        self.products = ProductService(self.db, actor=actor)
        self.setWindowTitle(title)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumWidth(640)

    def customer_combo(self, customer_id=None):
        combo = SearchableComboBox(
            lambda q: [(f"{c.full_name} — {c.customer_code}", c.id)
                       for c in self.customers.list(q, limit=100)],
            "ابحث بالاسم أو الرمز أو الهاتف...")
        _set_combo_data(combo, customer_id)
        return combo

    def product_combo(self, product_id=None, optional=False):
        def loader(query):
            items = [(f'{p["name"]} — متوفر: {p["quantity_on_hand"]}', p["id"])
                     for p in self.products.list(query, limit=100)]
            return ([("— بدون منتج —", None)] + items) if optional else items
        combo = SearchableComboBox(loader, "ابحث باسم المنتج أو رمزه...")
        _set_combo_data(combo, product_id)
        return combo

    def warn(self, title, exc):
        QMessageBox.warning(self, title, str(exc))

    def action_row(self, save_text, on_save):
        row = QHBoxLayout()
        self.save_button = QPushButton(save_text)
        self.save_button.setObjectName("primaryButton")
        self.save_button.clicked.connect(on_save)
        cancel = QPushButton("إغلاق")
        cancel.clicked.connect(self.reject)
        row.addWidget(self.save_button)
        row.addWidget(cancel)
        row.addStretch(1)
        return row


class StockCountDialog(_BaseDialog):
    """Create/edit a draft stock count, review differences, approve it."""

    def __init__(self, database_path, actor=None, parent=None):
        super().__init__(database_path, actor, "جرد المخزون", parent)
        self.setMinimumSize(820, 560)
        self.count_id = None
        self._dirty = False
        self._rows = []  # dicts: product_id, name, sku, expected, current, widgets
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("محضر الجرد:"))
        self.draft_combo = QComboBox()
        self._load_draft_options()
        self.draft_combo.currentIndexChanged.connect(self._draft_chosen)
        top.addWidget(self.draft_combo, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("بحث في المنتجات...")
        self.search.textChanged.connect(self._filter_rows)
        top.addWidget(self.search, 1)
        root.addLayout(top)
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("ملاحظات الجرد (اختياري)")
        self.notes.textChanged.connect(lambda *_: self._mark_dirty())
        root.addWidget(self.notes)
        self.table = _table(["تضمين", "المنتج", "المتوقع عند بدء الجرد",
                             "المخزون الحالي", "الكمية المعدودة", "الفرق"])
        root.addWidget(self.table, 1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        actions = QHBoxLayout()
        self.save_button = QPushButton("حفظ مسودة الجرد")
        self.save_button.setObjectName("primaryButton")
        self.save_button.clicked.connect(self.save_draft)
        self.approve_button = QPushButton("اعتماد وتسوية المخزون")
        self.approve_button.clicked.connect(self.approve)
        self.cancel_button = QPushButton("إلغاء المسودة")
        self.cancel_button.clicked.connect(self.cancel_draft)
        close = QPushButton("إغلاق")
        close.clicked.connect(self.reject)
        for button in (self.save_button, self.approve_button,
                       self.cancel_button, close):
            actions.addWidget(button)
        actions.addStretch(1)
        root.addLayout(actions)
        self._load_new_count()

    # -- data loading -------------------------------------------------
    def _load_draft_options(self, select_id=None):
        self.draft_combo.blockSignals(True)
        try:
            self.draft_combo.clear()
            self.draft_combo.addItem("جرد جديد", None)
            for draft in self.ops.stock_counts(status="draft"):
                self.draft_combo.addItem(
                    f"مسودة #{draft['id']} — {draft['count_date']} — "
                    f"{draft['item_count']} منتجًا، "
                    f"{draft['differing_items']} بفرق", draft["id"])
            _set_combo_data(self.draft_combo, select_id)
        finally:
            self.draft_combo.blockSignals(False)

    def _draft_chosen(self, *_):
        count_id = self.draft_combo.currentData()
        if count_id is None:
            self._load_new_count()
        else:
            self._load_draft(count_id)

    def _load_new_count(self):
        self.count_id = None
        self.notes.clear()
        products = self.products.list(limit=1000)
        total = self.products.count()
        self._fill_rows([{
            "product_id": p["id"], "name": p["name"], "sku": p["sku"] or "",
            "expected": p["quantity_on_hand"],
            "current": p["quantity_on_hand"],
            "counted": p["quantity_on_hand"], "included": True,
            "lock_include": False,
        } for p in products])
        if total > len(products):
            self.summary.setText(
                f"تنبيه: يُعرض أول {len(products):,} منتج من {total:,}؛ "
                "الجرد الجزئي لا يشمل الباقي.")
        self._dirty = False
        self._refresh_summary()

    def _load_draft(self, count_id):
        try:
            details = self.ops.stock_count_details(count_id)
        except Exception as exc:
            self.warn("تعذر فتح المسودة", exc)
            return
        self.count_id = count_id
        self.notes.setText(details.get("notes") or "")
        self._fill_rows([{
            "product_id": item["product_id"], "name": item["product_name"],
            "sku": item["sku"] or "", "expected": item["expected_quantity"],
            "current": item["current_quantity"],
            "counted": item["counted_quantity"], "included": True,
            "lock_include": True,
        } for item in details["items"]])
        self._dirty = False
        self._refresh_summary()

    def _fill_rows(self, rows):
        self._rows = rows
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            include = QCheckBox()
            include.setChecked(row["included"])
            include.setEnabled(not row["lock_include"])
            include.stateChanged.connect(lambda *_: self._mark_dirty())
            row["include_widget"] = include
            self.table.setCellWidget(index, 0, include)
            self.table.setItem(index, 1, _cell(
                row["name"] + (f" ({row['sku']})" if row["sku"] else "")))
            self.table.setItem(index, 2, _cell(row["expected"]))
            changed = row["current"] != row["expected"]
            self.table.setItem(index, 3, _cell(
                row["current"], TOKENS["danger"] if changed else None))
            counted = _spin(row["counted"], maximum=1_000_000_000)
            counted.valueChanged.connect(lambda *_: self._mark_dirty())
            row["counted_widget"] = counted
            self.table.setCellWidget(index, 4, counted)
            row["diff_item"] = _cell("")
            self.table.setItem(index, 5, row["diff_item"])
        self._filter_rows()

    def _filter_rows(self, *_):
        term = self.search.text().strip().lower()
        for index, row in enumerate(self._rows):
            visible = not term or term in row["name"].lower() \
                or term in row["sku"].lower()
            self.table.setRowHidden(index, not visible)

    # -- state ---------------------------------------------------------
    def _counted(self):
        return {row["product_id"]: row["counted_widget"].value()
                for row in self._rows if row["include_widget"].isChecked()}

    def _mark_dirty(self):
        self._dirty = True
        self._refresh_summary()

    def _refresh_summary(self):
        differing, net, included = 0, 0, 0
        for row in self._rows:
            diff = row["counted_widget"].value() - row["expected"]
            row["diff_item"].setText(f"{diff:+,}" if diff else "0")
            row["diff_item"].setForeground(QColor(
                TOKENS["danger"] if diff < 0
                else TOKENS["success"] if diff > 0 else TOKENS["ink_2"]))
            if row["include_widget"].isChecked():
                included += 1
                net += diff
                differing += bool(diff)
        state = ("مسودة محفوظة" if self.count_id and not self._dirty
                 else "تعديلات غير محفوظة" if self.count_id
                 else "جرد جديد غير محفوظ")
        self.summary.setText(
            f"{state} — منتجات مضمّنة: {included:,}، بفروق: {differing:,}، "
            f"صافي الفرق: {net:+,} وحدة."
            + (" احفظ المسودة قبل الاعتماد." if self._dirty or not self.count_id
               else " الاعتماد يعدّل المخزون إلى الكميات المعدودة بحركة تسوية موثقة."))
        self.approve_button.setEnabled(bool(self.count_id) and not self._dirty)
        self.cancel_button.setEnabled(bool(self.count_id))

    # -- actions -------------------------------------------------------
    def save_draft(self):
        counted = self._counted()
        if not counted:
            QMessageBox.information(
                self, "جرد فارغ", "ضمّن منتجًا واحدًا على الأقل في الجرد.")
            return
        try:
            if self.count_id is None:
                self.count_id = self.ops.create_stock_count(
                    counted, self.notes.text())
            else:
                self.ops.update_stock_count_draft(
                    self.count_id, counted, self.notes.text())
        except Exception as exc:
            self.warn("تعذر حفظ المسودة", exc)
            return
        self._load_draft_options(select_id=self.count_id)
        self._load_draft(self.count_id)
        QMessageBox.information(
            self, "حُفظت المسودة",
            f"مسودة الجرد #{self.count_id} محفوظة. راجع الفروق ثم اعتمدها "
            "لتسوية المخزون، أو أغلق واستكملها لاحقًا من قائمة المسودات.")

    def approve(self):
        if not self.count_id or self._dirty:
            return
        details = self.ops.stock_count_details(self.count_id)
        lines = [f"مسودة الجرد #{self.count_id} — "
                 f"{len(details['items'])} منتجًا، "
                 f"{details['differing_items']} بفرق، "
                 f"صافي الفرق {details['net_difference']:+,} وحدة."]
        for item in details["items"]:
            if item["difference_quantity"]:
                lines.append(
                    f"• {item['product_name']}: متوقع "
                    f"{item['expected_quantity']:,} ← معدود "
                    f"{item['counted_quantity']:,} "
                    f"({item['difference_quantity']:+,})")
        lines.append("سيُعدَّل المخزون إلى المعدود بحركات تسوية موثقة.")
        if not confirm_summary(self, "اعتماد الجرد", "\n".join(lines),
                               "اعتماد وتسوية"):
            return
        try:
            self.ops.approve_stock_count(self.count_id)
        except Exception as exc:
            self.warn("تعذر اعتماد الجرد", exc)
            self._load_draft(self.count_id)
            return
        QMessageBox.information(
            self, "تم اعتماد الجرد",
            "سُوّي المخزون إلى الكميات المعدودة وسُجلت حركات التسوية.")
        self.accept()

    def cancel_draft(self):
        if not self.count_id:
            return
        if not confirm_summary(
                self, "إلغاء مسودة الجرد",
                f"إلغاء مسودة الجرد #{self.count_id} دون أي تعديل على المخزون؟",
                "إلغاء المسودة"):
            return
        try:
            self.ops.cancel_stock_count(self.count_id)
        except Exception as exc:
            self.warn("تعذر إلغاء المسودة", exc)
            return
        self.accept()


class ExchangeDialog(_BaseDialog):
    """Product exchange with price-difference settlement."""

    def __init__(self, database_path, actor=None, parent=None,
                 customer_id=None, sale_id=None, contract_id=None):
        super().__init__(database_path, actor, "استبدال منتج", parent)
        self.sale_id = sale_id
        self.contract_id = contract_id
        root = QVBoxLayout(self)
        if sale_id or contract_id:
            origin = QLabel(
                f"مرتبط بـ{'بيع نقدي #' + str(sale_id) if sale_id else 'عقد #' + str(contract_id)}")
            origin.setObjectName("muted")
            root.addWidget(origin)
        form = QFormLayout()
        self.customer = self.customer_combo(customer_id)
        self.returned_product = self.product_combo()
        self.returned_qty = _spin(1, maximum=1_000_000)
        self.returned_qty.setMinimum(1)
        self.returned_value = _spin(0, suffix=" دج")
        self.replacement_product = self.product_combo()
        self.replacement_qty = _spin(1, maximum=1_000_000)
        self.replacement_qty.setMinimum(1)
        self.replacement_value = _spin(0, suffix=" دج")
        self.method = _method_combo()
        self.notes = QLineEdit()
        form.addRow("الزبون", self.customer)
        form.addRow("المنتج المُرجع", self.returned_product)
        form.addRow("كمية المُرجع", self.returned_qty)
        form.addRow("قيمة المُرجع الإجمالية", self.returned_value)
        form.addRow("المنتج البديل", self.replacement_product)
        form.addRow("كمية البديل", self.replacement_qty)
        form.addRow("قيمة البديل الإجمالية", self.replacement_value)
        form.addRow("طريقة تسوية فرق السعر", self.method)
        form.addRow("ملاحظات", self.notes)
        root.addLayout(form)
        self.preview_label = QLabel()
        self.preview_label.setWordWrap(True)
        self.preview_label.setObjectName("previewSummary")
        root.addWidget(self.preview_label)
        root.addLayout(self.action_row("تسجيل الاستبدال", self.save))
        self.returned_product.currentIndexChanged.connect(
            lambda *_: self._fill_value(self.returned_product,
                                        self.returned_qty, self.returned_value))
        self.replacement_product.currentIndexChanged.connect(
            lambda *_: self._fill_value(self.replacement_product,
                                        self.replacement_qty,
                                        self.replacement_value))
        for widget in (self.customer, self.returned_product,
                       self.replacement_product, self.method):
            widget.currentIndexChanged.connect(self._refresh_preview)
        for widget in (self.returned_qty, self.returned_value,
                       self.replacement_qty, self.replacement_value):
            widget.valueChanged.connect(self._refresh_preview)
        self._fill_value(self.returned_product, self.returned_qty,
                         self.returned_value)
        self._fill_value(self.replacement_product, self.replacement_qty,
                         self.replacement_value)
        self._refresh_preview()

    def _fill_value(self, combo, qty, value):
        product_id = combo.currentData()
        if product_id is None:
            return
        product = self.products.get(product_id)
        if product:
            value.setValue(product["cash_price_da"] * qty.value())

    def _values(self):
        return dict(
            customer_id=self.customer.currentData(),
            returned_product_id=self.returned_product.currentData(),
            returned_quantity=self.returned_qty.value(),
            returned_value_da=self.returned_value.value(),
            replacement_product_id=self.replacement_product.currentData(),
            replacement_quantity=self.replacement_qty.value(),
            replacement_value_da=self.replacement_value.value())

    def _refresh_preview(self, *_):
        values = self._values()
        if None in (values["customer_id"], values["returned_product_id"],
                    values["replacement_product_id"]):
            self.preview_label.setText("اختر الزبون والمنتجين لعرض المعاينة.")
            self.save_button.setEnabled(False)
            return
        try:
            preview = self.ops.exchange_preview(**values)
        except Exception as exc:
            self.preview_label.setText(f"⚠ {exc}")
            self.save_button.setEnabled(False)
            return
        difference = preview["price_difference_da"]
        if difference > 0:
            settlement = f"الزبون يدفع فرقًا قدره {money(difference)}"
        elif difference < 0:
            settlement = f"المحل يرد للزبون {money(-difference)}"
        else:
            settlement = "لا فرق سعر — استبدال متعادل"
        lines = [
            f"فرق السعر: {settlement} ({self.method.currentText()}).",
            f"مخزون البديل: {preview['replacement_stock_on_hand']:,} "
            f"— بعد الاستبدال يتبقى "
            f"{preview['replacement_available'] - values['replacement_quantity']:,}.",
        ]
        if not preview["stock_sufficient"]:
            lines.append("⚠ مخزون المنتج البديل لا يكفي للكمية المطلوبة.")
        if difference and self.method.currentData() == "cash":
            lines.append("التسوية النقدية تتطلب صندوقًا مفتوحًا.")
        self.preview_label.setText("\n".join(lines))
        self.save_button.setEnabled(preview["stock_sufficient"])

    def save(self):
        values = self._values()
        try:
            preview = self.ops.exchange_preview(**values)
        except Exception as exc:
            self.warn("راجع بيانات الاستبدال", exc)
            return
        difference = preview["price_difference_da"]
        if not confirm_summary(
                self, "تأكيد الاستبدال",
                f"الزبون: {preview['customer_name']}\n"
                f"يُرجع: {preview['returned_product_name']} × "
                f"{values['returned_quantity']} بقيمة "
                f"{money(values['returned_value_da'])}\n"
                f"يأخذ: {preview['replacement_product_name']} × "
                f"{values['replacement_quantity']} بقيمة "
                f"{money(values['replacement_value_da'])}\n"
                f"فرق السعر: {money(abs(difference))} "
                f"({'يدفعه الزبون' if difference > 0 else 'يرده المحل' if difference < 0 else 'متعادل'})"
                f" — {self.method.currentText()}\n"
                "سيُعدَّل مخزون الطرفين ويُوثَّق الفرق في الدفتر.",
                "تسجيل الاستبدال"):
            return
        try:
            exchange_id = self.ops.exchange_product(
                **values, settlement_method=self.method.currentData(),
                sale_id=self.sale_id, contract_id=self.contract_id,
                notes=self.notes.text())
        except Exception as exc:
            self.warn("تعذر تسجيل الاستبدال", exc)
            return
        QMessageBox.information(
            self, "تم الاستبدال",
            f"سُجل الاستبدال #{exchange_id} وسُوّي فرق السعر والمخزون.")
        self.accept()


class PurchaseReturnDialog(_BaseDialog):
    """Return purchased lines to the supplier from one purchase invoice."""

    def __init__(self, database_path, actor=None, purchase_id=None, parent=None):
        super().__init__(database_path, actor, "مرتجع مشتريات للمورد", parent)
        self.setMinimumSize(860, 520)
        self.purchase_id = purchase_id
        self.details = self.ops.purchase_return_items(purchase_id)
        self._rows = []
        root = QVBoxLayout(self)
        invoice = self.details.get("invoice_number") or f"#{purchase_id}"
        root.addWidget(QLabel(
            f"فاتورة الشراء {invoice} — المورد: {self.details['supplier_name']} "
            f"— إجماليها {money(self.details['total_da'])}"))
        self.table = _table(["المنتج", "المشترى", "أُرجع سابقًا",
                             "المخزون الحالي", "تكلفة الوحدة",
                             "كمية المرتجع", "قيمة المرتجع"])
        root.addWidget(self.table, 1)
        form = QFormLayout()
        self.method = _method_combo(include_credit=True)
        self.notes = QLineEdit()
        form.addRow("طريقة التسوية", self.method)
        form.addRow("ملاحظات", self.notes)
        root.addLayout(form)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        root.addLayout(self.action_row("تسجيل مرتجع الشراء", self.save))
        self._fill_rows()

    def _fill_rows(self):
        items = self.details["items"]
        self.table.setRowCount(len(items))
        for index, item in enumerate(items):
            self.table.setItem(index, 0, _cell(item["product_name"]))
            self.table.setItem(index, 1, _cell(item["quantity"]))
            self.table.setItem(index, 2, _cell(item["returned_quantity"]))
            self.table.setItem(index, 3, _cell(item["quantity_on_hand"]))
            self.table.setItem(index, 4, _cell(money(item["unit_cost_da"])))
            qty = _spin(0, maximum=item["max_returnable"])
            qty.valueChanged.connect(self._refresh_summary)
            qty.setEnabled(item["max_returnable"] > 0)
            self.table.setCellWidget(index, 5, qty)
            total_item = _cell(money(0))
            self.table.setItem(index, 6, total_item)
            self._rows.append({**item, "qty_widget": qty,
                               "total_item": total_item})
        self._refresh_summary()

    def _selected(self):
        return [{"purchase_item_id": row["purchase_item_id"],
                 "quantity": row["qty_widget"].value()}
                for row in self._rows if row["qty_widget"].value() > 0]

    def _total(self):
        return sum(row["qty_widget"].value() * row["unit_cost_da"]
                   for row in self._rows)

    def _refresh_summary(self, *_):
        for row in self._rows:
            row["total_item"].setText(money(
                row["qty_widget"].value() * row["unit_cost_da"]))
        total = self._total()
        returnable = sum(row["max_returnable"] for row in self._rows)
        if not returnable:
            text = ("لا شيء قابلًا للإرجاع من هذه الفاتورة: إما أُرجع الكل "
                    "سابقًا أو المخزون الحالي لا يغطي أي كمية.")
        elif total:
            text = (f"إجمالي المرتجع: {money(total)} — سيُخصم من المخزون "
                    "ويُوثَّق في حساب المورد.")
        else:
            text = "حدد كمية مرتجع واحدة على الأقل."
        self.summary.setText(text)
        self.save_button.setEnabled(bool(self._selected()) and total > 0)

    def save(self):
        items = self._selected()
        total = self._total()
        if not items or total <= 0:
            QMessageBox.information(
                self, "مرتجع فارغ",
                "حدد كمية مرتجع بقيمة أكبر من صفر؛ مرتجع بتكلفة صفر لا "
                "يمكن توثيقه ماليًا.")
            return
        lines = [f"المورد: {self.details['supplier_name']}"]
        for row in self._rows:
            if row["qty_widget"].value():
                lines.append(
                    f"• {row['product_name']} × {row['qty_widget'].value()} "
                    f"= {money(row['qty_widget'].value() * row['unit_cost_da'])}")
        lines.append(f"الإجمالي: {money(total)} — التسوية: "
                     f"{self.method.currentText()}")
        if self.method.currentData() == "cash":
            lines.append("التسوية النقدية تتطلب صندوقًا مفتوحًا.")
        if not confirm_summary(self, "تأكيد مرتجع الشراء",
                               "\n".join(lines), "تسجيل المرتجع"):
            return
        try:
            return_id = self.ops.return_purchase(
                self.purchase_id, items,
                settlement_method=self.method.currentData(),
                notes=self.notes.text())
        except Exception as exc:
            self.warn("تعذر تسجيل مرتجع الشراء", exc)
            return
        QMessageBox.information(
            self, "تم مرتجع الشراء",
            f"سُجل المرتجع #{return_id} بقيمة {money(total)} "
            "وخُصم من المخزون وحساب المورد.")
        self.accept()


class PrepayDialog(_BaseDialog):
    """Early settlement allocated across the earliest open installments."""

    def __init__(self, database_path, actor=None, contract_id=None, parent=None):
        super().__init__(database_path, actor, "تسديد مسبق", parent)
        self.setMinimumSize(820, 540)
        self.contract_id = contract_id
        self.preview = self.ops.prepay_preview(contract_id)
        root = QVBoxLayout(self)
        root.addWidget(QLabel(
            f"العقد {self.preview['contract_number']} — "
            f"{self.preview['customer_name']} — الرصيد المتبقي: "
            f"{money(self.preview['balance_da'])}"))
        form = QFormLayout()
        self.amount = _spin(0, maximum=max(0, self.preview["balance_da"]),
                            suffix=" دج")
        self.method = _method_combo()
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("تسديد مسبق")
        form.addRow("مبلغ التسديد المسبق", self.amount)
        form.addRow("طريقة الدفع", self.method)
        form.addRow("ملاحظات", self.notes)
        root.addLayout(form)
        root.addWidget(QLabel("توزيع المبلغ على الأقساط الأقدم أولًا:"))
        self.table = _table(["القسط", "الاستحقاق", "المطلوب", "المدفوع",
                             "المتبقي قبلًا", "يُطبق منه", "المتبقي بعدًا"])
        root.addWidget(self.table, 1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        root.addLayout(self.action_row("تسجيل التسديد المسبق", self.save))
        self.amount.valueChanged.connect(self._refresh)
        self.method.currentIndexChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self, *_):
        amount = self.amount.value()
        try:
            preview = self.ops.prepay_preview(
                self.contract_id, amount if amount else None)
        except Exception as exc:
            self.summary.setText(f"⚠ {exc}")
            self.save_button.setEnabled(False)
            return
        self.preview = preview
        rows = preview["allocation"]
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            values = [row["installment_no"], row["due_date"],
                      money(row["amount_due_da"]), money(row["paid_da"]),
                      money(row["balance_da"]), money(row["applied_da"]),
                      money(row["remaining_after_da"])]
            for col, value in enumerate(values):
                color = TOKENS["success"] if col == 5 and row["applied_da"] else None
                self.table.setItem(index, col, _cell(value, color))
        if preview["balance_da"] <= 0:
            text = "لا رصيد متبقيًا على هذا العقد؛ التسديد المسبق غير ممكن."
        elif not amount:
            text = "أدخل مبلغًا لعرض كيفية توزيعه على الأقساط."
        else:
            covered = sum(1 for r in rows
                          if r["applied_da"] and not r["remaining_after_da"])
            text = (f"سيُوزع {money(amount)} على الأقساط الأقدم، "
                    f"فيُسدد {covered} قسطًا كاملًا، ويبقى من العقد "
                    f"{money(preview['balance_da'] - amount)}.")
            if self.method.currentData() == "cash":
                text += " الدفع النقدي يتطلب صندوقًا مفتوحًا."
        self.summary.setText(text)
        self.save_button.setEnabled(bool(amount) and preview["balance_da"] > 0)

    def save(self):
        amount = self.amount.value()
        if not amount:
            return
        if not confirm_summary(
                self, "تأكيد التسديد المسبق",
                f"العقد {self.preview['contract_number']} — "
                f"{self.preview['customer_name']}\n"
                f"المبلغ: {money(amount)} ({self.method.currentText()}) "
                "موزعًا على الأقساط الأقدم أولًا\n"
                f"المتبقي بعدها: {money(self.preview['balance_da'] - amount)}",
                "تسجيل التسديد"):
            return
        try:
            payment_ids = self.ops.prepay_contract(
                self.contract_id, amount,
                payment_method=self.method.currentData(),
                notes=self.notes.text())
        except Exception as exc:
            self.warn("تعذر التسديد المسبق", exc)
            return
        QMessageBox.information(
            self, "تم التسديد المسبق",
            f"سُجل {money(amount)} في {len(payment_ids)} دفعة موزعة "
            "على الأقساط الأقدم، ولكل دفعة وصلها.")
        self.accept()


class RescheduleDialog(_BaseDialog):
    """Documented rescheduling of the unpaid contract balance."""

    def __init__(self, database_path, actor=None, contract_id=None, parent=None):
        super().__init__(database_path, actor, "إعادة جدولة العقد", parent)
        self.setMinimumSize(720, 540)
        self.contract_id = contract_id
        root = QVBoxLayout(self)
        self.info = QLabel()
        self.info.setWordWrap(True)
        root.addWidget(self.info)
        form = QFormLayout()
        self.count = _spin(6, maximum=120)
        self.count.setMinimum(1)
        self.first_due = QDateEdit()
        self.first_due.setCalendarPopup(True)
        self.first_due.setDisplayFormat("yyyy-MM-dd")
        self.first_due.setDate(local_today())
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("سبب إعادة الجدولة (إلزامي وموثق)")
        form.addRow("عدد الأقساط الجديد", self.count)
        form.addRow("تاريخ أول استحقاق", self.first_due)
        form.addRow("السبب", self.reason)
        root.addLayout(form)
        root.addWidget(QLabel("الجدولة الجديدة المقترحة:"))
        self.table = _table(["القسط", "تاريخ الاستحقاق", "المبلغ"])
        root.addWidget(self.table, 1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        root.addLayout(self.action_row("اعتماد إعادة الجدولة", self.save))
        self.preview = None
        # Default to the current unpaid count when the contract allows it.
        try:
            initial = self.ops.reschedule_preview(
                contract_id, 1, local_today().isoformat())
            self.count.setValue(max(1, initial["current_unpaid_count"]))
        except Exception:
            pass
        self.count.valueChanged.connect(self._refresh)
        self.first_due.dateChanged.connect(self._refresh)
        self.reason.textChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self, *_):
        try:
            preview = self.ops.reschedule_preview(
                self.contract_id, self.count.value(),
                self.first_due.date().toString("yyyy-MM-dd"))
        except Exception as exc:
            self.preview = None
            self.info.setText(f"⚠ {exc}")
            self.table.setRowCount(0)
            self.summary.setText(
                "عالج السبب أعلاه أولًا؛ إعادة الجدولة تحفظ الأقساط "
                "المدفوعة كما هي وتعيد توزيع الرصيد غير المدفوع فقط.")
            self.save_button.setEnabled(False)
            return
        self.preview = preview
        self.info.setText(
            f"العقد {preview['contract_number']} — {preview['customer_name']} "
            f"— الرصيد القابل لإعادة الجدولة: {money(preview['balance_da'])} "
            f"على {preview['current_unpaid_count']} قسطًا غير مدفوع حاليًا.")
        schedule = preview["schedule"]
        self.table.setRowCount(len(schedule))
        for index, row in enumerate(schedule):
            for col, value in enumerate(
                    (row["installment_no"], row["due_date"],
                     money(row["amount_due_da"]))):
                self.table.setItem(index, col, _cell(value))
        reason_ok = bool(self.reason.text().strip())
        self.summary.setText(
            f"سيُعاد توزيع {money(preview['balance_da'])} على "
            f"{len(schedule)} قسطًا من {schedule[0]['due_date']} إلى "
            f"{schedule[-1]['due_date']}، مع حفظ الجدولة السابقة والسبب "
            "في سجل موثق."
            + ("" if reason_ok else " أدخل سبب إعادة الجدولة للمتابعة."))
        self.save_button.setEnabled(reason_ok)

    def save(self):
        if self.preview is None or not self.reason.text().strip():
            return
        preview = self.preview
        if not confirm_summary(
                self, "تأكيد إعادة الجدولة",
                f"العقد {preview['contract_number']} — "
                f"{preview['customer_name']}\n"
                f"الرصيد {money(preview['balance_da'])} على "
                f"{len(preview['schedule'])} قسطًا، الأول "
                f"{money(preview['schedule'][0]['amount_due_da'])} بتاريخ "
                f"{preview['schedule'][0]['due_date']}\n"
                f"السبب: {self.reason.text().strip()}",
                "اعتماد إعادة الجدولة"):
            return
        try:
            self.ops.reschedule_contract(
                self.contract_id, self.count.value(),
                self.first_due.date().toString("yyyy-MM-dd"),
                self.reason.text())
        except Exception as exc:
            self.warn("تعذرت إعادة الجدولة", exc)
            self._refresh()
            return
        QMessageBox.information(
            self, "تمت إعادة الجدولة",
            "حُفظت الجدولة السابقة والجديدة مع السبب في سجل العقد.")
        self.accept()


class MaintenanceCreateDialog(_BaseDialog):
    """Open a maintenance order, optionally tied to product/warranty."""

    def __init__(self, database_path, actor=None, parent=None, warranties=None):
        super().__init__(database_path, actor, "طلب صيانة جديد", parent)
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.customer = self.customer_combo()
        self.product = self.product_combo(optional=True)
        self.warranty = QComboBox()
        self.warranty.addItem("— بدون ضمان مرتبط —", None)
        for warranty in warranties or []:
            self.warranty.addItem(
                f"{warranty['contract_number']} — {warranty['full_name']} — "
                f"{warranty['description']} (ينتهي {warranty['end_date']})",
                warranty["id"])
        self.serial = QLineEdit()
        self.fault = QLineEdit()
        self.fault.setPlaceholderText("وصف العطل كما أبلغ عنه الزبون *")
        self.use_promised = QCheckBox("تحديد تاريخ وعد بالتسليم")
        self.promised = QDateEdit()
        self.promised.setCalendarPopup(True)
        self.promised.setDisplayFormat("yyyy-MM-dd")
        self.promised.setDate(local_today())
        self.promised.setEnabled(False)
        self.use_promised.stateChanged.connect(
            lambda state: self.promised.setEnabled(bool(state)))
        self.covered = QCheckBox("مشمول بالضمان")
        self.notes = QLineEdit()
        form.addRow("الزبون", self.customer)
        form.addRow("المنتج (اختياري)", self.product)
        form.addRow("الضمان المرتبط (اختياري)", self.warranty)
        form.addRow("الرقم التسلسلي", self.serial)
        form.addRow("وصف العطل *", self.fault)
        form.addRow(self.use_promised, self.promised)
        form.addRow(self.covered)
        form.addRow("ملاحظات", self.notes)
        root.addLayout(form)
        root.addLayout(self.action_row("فتح طلب الصيانة", self.save))

    def save(self):
        if self.customer.currentData() is None:
            QMessageBox.information(self, "طلب الصيانة", "اختر الزبون أولًا.")
            return
        if len(self.fault.text().strip()) < 3:
            QMessageBox.information(
                self, "طلب الصيانة", "وصف العطل إلزامي.")
            return
        try:
            order_id = self.ops.create_maintenance(
                self.customer.currentData(), self.fault.text(),
                warranty_id=self.warranty.currentData(),
                product_id=self.product.currentData(),
                serial_number=self.serial.text(),
                promised_at=(self.promised.date().toString("yyyy-MM-dd")
                             if self.use_promised.isChecked() else None),
                covered_by_warranty=self.covered.isChecked(),
                notes=self.notes.text())
        except Exception as exc:
            self.warn("تعذر فتح طلب الصيانة", exc)
            return
        order = self.ops.maintenance_order(order_id)
        QMessageBox.information(
            self, "فُتح طلب الصيانة",
            f"رقم الطلب: {order['order_number']} — الحالة: مستلم.")
        self.accept()


class MaintenanceUpdateDialog(_BaseDialog):
    """Order details, parts, status and costs in one place."""

    def __init__(self, database_path, actor=None, order_id=None, parent=None):
        super().__init__(database_path, actor, "تفاصيل طلب الصيانة", parent)
        self.setMinimumSize(760, 560)
        self.order_id = order_id
        self.order = self.ops.maintenance_order(order_id)
        order = self.order
        root = QVBoxLayout(self)
        root.addWidget(QLabel(
            f"الطلب {order['order_number']} — {order['full_name']} — "
            f"{order.get('product_name') or 'منتج غير محدد'}"
            + (f" — تسلسلي {order['serial_number']}"
               if order.get("serial_number") else "")
            + (" — مشمول بالضمان" if order["covered_by_warranty"] else "")))
        root.addWidget(QLabel(f"العطل: {order['fault_description']}"))
        if order.get("promised_at"):
            root.addWidget(QLabel(f"الوعد بالتسليم: {order['promised_at']}"))
        root.addWidget(QLabel("قطع الغيار المستخدمة:"))
        self.parts_table = _table(["القطعة", "المنتج", "الكمية",
                                   "تكلفة الوحدة", "الإجمالي"])
        parts = order["parts"]
        self.parts_table.setRowCount(len(parts))
        for index, part in enumerate(parts):
            values = [part["description"], part.get("product_name") or "—",
                      part["quantity"], money(part["unit_cost_da"]),
                      money(part["quantity"] * part["unit_cost_da"])]
            for col, value in enumerate(values):
                self.parts_table.setItem(index, col, _cell(value))
        if not parts:
            self.parts_table.setRowCount(1)
            self.parts_table.setItem(0, 0, _cell("لا قطع غيار مسجلة بعد"))
        root.addWidget(self.parts_table, 1)
        form = QFormLayout()
        self.status = QComboBox()
        for label, key in MAINTENANCE_STATUSES:
            self.status.addItem(label, key)
        _set_combo_data(self.status, order["status"])
        self.labor = _spin(order["labor_cost_da"], suffix=" دج")
        self.charged = _spin(order["charged_da"], suffix=" دج")
        self.notes = QLineEdit(order.get("notes") or "")
        form.addRow("الحالة", self.status)
        form.addRow("تكلفة اليد العاملة", self.labor)
        form.addRow("المبلغ المحصل من الزبون (توثيق)", self.charged)
        form.addRow("ملاحظات", self.notes)
        root.addLayout(form)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        root.addLayout(self.action_row("حفظ تحديث الصيانة", self.save))
        self.labor.valueChanged.connect(self._refresh_summary)
        self.charged.valueChanged.connect(self._refresh_summary)
        self._refresh_summary()

    def _refresh_summary(self, *_):
        parts_cost = int(self.order["parts_cost_da"])
        total = parts_cost + self.labor.value()
        self.summary.setText(
            f"قطع الغيار: {money(parts_cost)} + يد عاملة: "
            f"{money(self.labor.value())} = التكلفة الكلية {money(total)}؛ "
            f"المحصل الموثق: {money(self.charged.value())}.")

    def save(self):
        try:
            self.ops.update_maintenance(
                self.order_id, status=self.status.currentData(),
                labor_cost_da=self.labor.value(),
                charged_da=self.charged.value(), notes=self.notes.text())
        except Exception as exc:
            self.warn("تعذر تحديث الصيانة", exc)
            return
        QMessageBox.information(
            self, "حُدث طلب الصيانة",
            f"الحالة الآن: {self.status.currentText()}.")
        self.accept()


class MaintenancePartDialog(_BaseDialog):
    """Add a spare part, optionally deducting it from stock."""

    def __init__(self, database_path, actor=None, order_id=None, parent=None):
        super().__init__(database_path, actor, "إضافة قطعة غيار", parent)
        self.order_id = order_id
        order = self.ops.maintenance_order(order_id)
        root = QVBoxLayout(self)
        root.addWidget(QLabel(
            f"طلب الصيانة {order['order_number']} — {order['full_name']}"))
        form = QFormLayout()
        self.product = self.product_combo(optional=True)
        self.description = QLineEdit()
        self.description.setPlaceholderText("وصف القطعة *")
        self.quantity = _spin(1, maximum=1_000_000)
        self.quantity.setMinimum(1)
        self.unit_cost = _spin(0, suffix=" دج")
        self.deduct = QCheckBox("خصم القطعة من المخزون")
        self.deduct.setEnabled(False)
        form.addRow("منتج من المخزون (اختياري)", self.product)
        form.addRow("وصف القطعة *", self.description)
        form.addRow("الكمية", self.quantity)
        form.addRow("تكلفة الوحدة", self.unit_cost)
        form.addRow(self.deduct)
        root.addLayout(form)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        root.addLayout(self.action_row("إضافة القطعة", self.save))
        self.product.currentIndexChanged.connect(self._product_chosen)
        self.quantity.valueChanged.connect(self._refresh_summary)
        self.unit_cost.valueChanged.connect(self._refresh_summary)
        self.deduct.stateChanged.connect(self._refresh_summary)
        self._refresh_summary()

    def _product_chosen(self, *_):
        product_id = self.product.currentData()
        self.deduct.setEnabled(product_id is not None)
        if product_id is None:
            self.deduct.setChecked(False)
            return
        product = self.products.get(product_id)
        if product:
            if not self.description.text().strip():
                self.description.setText(product["name"])
            self.unit_cost.setValue(product["purchase_price_da"])
            self.deduct.setChecked(True)
        self._refresh_summary()

    def _refresh_summary(self, *_):
        total = self.quantity.value() * self.unit_cost.value()
        text = f"إجمالي القطعة: {money(total)} يضاف إلى تكلفة الطلب."
        if self.deduct.isChecked():
            text += " وستُخصم الكمية من المخزون بحركة موثقة."
        self.summary.setText(text)

    def save(self):
        if not self.description.text().strip():
            QMessageBox.information(
                self, "قطعة الغيار", "وصف القطعة إلزامي.")
            return
        try:
            self.ops.add_maintenance_part(
                self.order_id, self.description.text(), self.quantity.value(),
                self.unit_cost.value(), product_id=self.product.currentData(),
                deduct_stock=self.deduct.isChecked())
        except Exception as exc:
            self.warn("تعذرت إضافة القطعة", exc)
            return
        QMessageBox.information(
            self, "أُضيفت القطعة",
            "سُجلت قطعة الغيار على طلب الصيانة"
            + (" وخُصمت من المخزون." if self.deduct.isChecked() else "."))
        self.accept()
