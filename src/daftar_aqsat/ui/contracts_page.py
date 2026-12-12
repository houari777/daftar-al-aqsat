"""Installment contracts and collections screen."""
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
    QInputDialog, QAbstractItemView,
)

from daftar_aqsat.core.local_time import local_today
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.contracts import ContractService, ContractValidationError
from daftar_aqsat.services.payments import PaymentService, PaymentValidationError
from daftar_aqsat.core.permissions import can
from daftar_aqsat.services.receipts import ReceiptService
from daftar_aqsat.services.reversals import ReversalService
from daftar_aqsat.core.labels import payment_method_label, status_label
from daftar_aqsat.ui.components import PaginationBar, SearchableComboBox, confirm_summary
from daftar_aqsat.ui.reversal_dialog import ask_reversal_reason
from daftar_aqsat.ui.operations_dialogs import (
    ExchangeDialog, PrepayDialog, RescheduleDialog,
)


class NewContractDialog(QDialog):
    def __init__(self, customers, products, parent=None,
                 customer_loader=None, product_loader=None,
                 preview_callback=None):
        super().__init__(parent)
        self.setWindowTitle("إنشاء عقد تقسيط")
        self.setMinimumWidth(560)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self._preview_callback = preview_callback
        self.preview = None
        form = QFormLayout(self)
        if customer_loader is not None:
            self.customer = SearchableComboBox(
                customer_loader, "ابحث بالاسم أو الرمز أو الهاتف...")
        else:
            self.customer = QComboBox()
            for customer in customers:
                self.customer.addItem(
                    f"{customer.full_name} — {customer.customer_code}",
                    customer.id)
        if product_loader is not None:
            self.product = SearchableComboBox(
                product_loader, "ابحث باسم المنتج أو رمزه...")
        else:
            self.product = QComboBox()
            for product in products:
                self.product.addItem(
                    f'{product["name"]} — {product["installment_price_da"]:,} دج — متوفر: {product["quantity_on_hand"]}',
                    product["id"])
        self.quantity = QSpinBox()
        self.quantity.setRange(1, 10000)
        self.down = QSpinBox()
        self.down.setRange(0, 2_000_000_000)
        self.down.setSuffix(" دج")
        self.down_method = QComboBox()
        for label, key in [("نقداً", "cash"), ("تحويل بنكي", "bank_transfer"),
                           ("صك", "cheque"), ("أخرى", "other")]:
            self.down_method.addItem(label, key)
        self.count = QSpinBox()
        self.count.setRange(1, 120)
        self.count.setValue(12)
        self.first_due = QDateEdit()
        self.first_due.setCalendarPopup(True)
        self.first_due.setDisplayFormat("yyyy-MM-dd")
        self.first_due.setDate(local_today())
        form.addRow("الزبون", self.customer)
        form.addRow("المنتج", self.product)
        form.addRow("الكمية", self.quantity)
        form.addRow("المقدم", self.down)
        form.addRow("طريقة دفع المقدم", self.down_method)
        form.addRow("عدد الأقساط", self.count)
        form.addRow("تاريخ أول قسط", self.first_due)
        self.preview_label = QLabel("معاينة العقد ستظهر هنا.")
        self.preview_label.setObjectName("previewSummary")
        self.preview_label.setWordWrap(True)
        form.addRow("المعاينة", self.preview_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        for widget in (self.customer, self.product):
            widget.currentIndexChanged.connect(self.update_preview)
        for widget in (self.quantity, self.down, self.count):
            widget.valueChanged.connect(self.update_preview)
        self.first_due.dateChanged.connect(self.update_preview)
        self.update_preview()

    def _preview_args(self):
        return dict(
            customer_id=self.customer.currentData(),
            product_id=self.product.currentData(),
            quantity=self.quantity.value(),
            down_payment_da=self.down.value(),
            installment_count=self.count.value(),
            first_due_date=self.first_due.date().toString("yyyy-MM-dd"))

    def update_preview(self, *_):
        if self._preview_callback is None:
            return
        if self.customer.currentData() is None or self.product.currentData() is None:
            self.preview = None
            self.preview_label.setText("اختر زبونًا ومنتجًا لعرض معاينة العقد.")
            return
        try:
            p = self._preview_callback(**self._preview_args())
        except Exception as exc:
            self.preview = None
            self.preview_label.setText(f"⚠ {exc}")
            return
        self.preview = p
        lines = [
            f"الإجمالي: {p['total_da']:,} دج — المقدم: {p['down_payment_da']:,} دج "
            f"— المموّل: {p['financed_da']:,} دج",
            f"{p['installment_count']} قسطًا: الأول {p['first_installment_da']:,} دج، "
            f"الأخير {p['last_installment_da']:,} دج، "
            f"من {p['first_due_date']} إلى {p['last_due_date']}",
            f"المخزون المتوفر: {p['stock_on_hand']:,}"
            + ("" if p["stock_sufficient"] else " — ⚠ لا يكفي للكمية المطلوبة"),
        ]
        if p["affordability"] is not None:
            a = p["affordability"]
            lines.append(
                f"القدرة: متوسط الراتب {a.average_net_salary_da:,} دج، "
                f"الالتزامات القائمة {a.existing_commitments_da:,} دج، "
                f"المتبقي بعد هذا القسط {a.remaining_capacity_da:,} دج"
                + (f" — ⚠ تجاوز سقف الثلث بـ{a.warning_da:,} دج"
                   if a.exceeds_one_third else " — ضمن سقف الثلث الإرشادي"))
        elif p["affordability_note"]:
            lines.append(f"القدرة على التسديد: {p['affordability_note']}")
        self.preview_label.setText("\n".join(lines))

    def accept(self):
        # Never close on an invalid contract: preview is the validation.
        self.update_preview()
        if self._preview_callback is not None and self.preview is None:
            QMessageBox.warning(
                self, "راجع بيانات العقد",
                self.preview_label.text().lstrip("⚠ "))
            return
        if self.preview is not None and not self.preview["stock_sufficient"]:
            QMessageBox.warning(
                self, "المخزون لا يكفي",
                "الكمية المطلوبة أكبر من المخزون المتوفر.")
            return
        super().accept()


class ContractsPage(QWidget):
    def __init__(self, database_path, actor=None, parent=None):
        super().__init__(parent)
        self.actor = actor
        self.database_path = Path(database_path)
        self.customers = CustomerService(database_path, actor=actor)
        self.products = ProductService(database_path, actor=actor)
        self.contracts = ContractService(database_path, actor=actor)
        self.payments = PaymentService(database_path, actor=actor)
        self.receipts = ReceiptService(database_path, actor=actor)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root = QVBoxLayout(self)
        title = QLabel("عقود التقسيط والتحصيل")
        title.setObjectName("pageTitle")
        root.addWidget(title)
        bar = QHBoxLayout()
        self.search = QComboBox()
        self.search.setEditable(True)
        self.search.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.search.setPlaceholderText("بحث برقم العقد أو اسم الزبون")
        self._page = 1
        self.search.currentTextChanged.connect(self._search_changed)
        add = QPushButton("＋ عقد جديد")
        add.clicked.connect(self.create_contract)
        refresh = QPushButton("تحديث")
        refresh.clicked.connect(self.refresh_all)
        bar.addWidget(self.search, 1)
        bar.addWidget(add)
        bar.addWidget(refresh)
        root.addLayout(bar)
        self.contract_table = QTableWidget(0, 7)
        self.contract_table.setHorizontalHeaderLabels(
            ["رقم العقد", "الزبون", "التاريخ", "الإجمالي", "المقدم", "المحصل", "الحالة"]
        )
        self.contract_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.contract_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.contract_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.contract_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.contract_table.itemSelectionChanged.connect(self.refresh_installments)
        root.addWidget(self.contract_table, 2)
        self.pagination = PaginationBar()
        self.pagination.page_changed.connect(self._page_changed)
        root.addWidget(self.pagination)

        heading = QLabel("جدول الأقساط للعقد المحدد")
        heading.setObjectName("pageTitle")
        root.addWidget(heading)
        self.installment_table = QTableWidget(0, 7)
        self.installment_table.setHorizontalHeaderLabels(
            ["رقم القسط", "تاريخ الاستحقاق", "المطلوب", "المدفوع", "المتبقي", "الحالة", "المعرف"]
        )
        self.installment_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.installment_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.installment_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.installment_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.installment_table.setColumnHidden(6, True)
        root.addWidget(self.installment_table, 2)

        action = QHBoxLayout()
        collect = QPushButton("تسجيل تحصيل للقسط المحدد")
        collect.clicked.connect(self.collect_payment)
        receipt = QPushButton("طباعة آخر وصل للزبون")
        receipt.clicked.connect(self.export_latest_receipt)
        action.addWidget(collect)
        action.addWidget(receipt)
        for label, handler in [
            ("إعفاء القسط المحدد", self.waive_installment),
            ("تعثر العقد", lambda: self.contract_transition(True)),
            ("إعادة تفعيل العقد", lambda: self.contract_transition(False)),
            ("إلغاء العقد", self.cancel_contract),
        ]:
            btn = QPushButton(label)
            btn.clicked.connect(handler)
            btn.setVisible(can(actor, "contracts.transition"))
            action.addWidget(btn)
        add.setVisible(can(actor, "contracts.create"))
        for label, handler, permission in [
            ("تسديد مسبق", self.prepay_contract, "payments.collect"),
            ("إعادة جدولة", self.reschedule_contract, "contracts.update"),
            ("استبدال منتج العقد", self.exchange_contract_product,
             "exchanges.create"),
        ]:
            btn = QPushButton(label)
            btn.clicked.connect(handler)
            btn.setVisible(can(actor, permission))
            action.addWidget(btn)
        root.addLayout(action)
        self.status = QLabel("اختر عقداً لعرض الأقساط.")
        root.addWidget(self.status)
        self.refresh_all()

    def refresh_all(self):
        self.refresh_contracts()

    def _search_changed(self, *_):
        self._page = 1
        self.refresh_contracts()

    def _page_changed(self, page):
        self._page = page
        self.refresh_contracts()

    def refresh_contracts(self, *_):
        result = self.contracts.list_page(
            self.search.currentText(), page=self._page)
        self._page = result.page
        rows = result.items
        self.pagination.set_page(result)
        self.contract_table.setRowCount(len(rows))
        for i, item in enumerate(rows):
            values = (
                item["contract_number"], item["full_name"], item["contract_date"],
                f'{item["total_price_da"]:,} دج', f'{item["down_payment_da"]:,} دج',
                f'{item["paid_da"]:,} دج', status_label(item["status"]),
            )
            for j, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setData(Qt.ItemDataRole.UserRole, item["id"])
                self.contract_table.setItem(i, j, cell)

    def selected_contract_id(self):
        row = self.contract_table.currentRow()
        if row < 0:
            return None
        return self.contract_table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def refresh_installments(self):
        contract_id = self.selected_contract_id()
        if contract_id is None:
            self.installment_table.setRowCount(0)
            return
        rows = self.contracts.installments(contract_id)
        self.installment_table.setRowCount(len(rows))
        for i, item in enumerate(rows):
            remaining = item["amount_due_da"] - item["paid_da"]
            values = (
                item["installment_no"], item["due_date"],
                f'{item["amount_due_da"]:,} دج', f'{item["paid_da"]:,} دج',
                f'{remaining:,} دج', status_label(item["status"]), item["id"],
            )
            for j, value in enumerate(values):
                self.installment_table.setItem(i, j, QTableWidgetItem(str(value)))
        self.status.setText(f"عدد الأقساط: {len(rows)}")

    def _reversals(self):
        return ReversalService(self.database_path, actor=self.actor)

    def waive_installment(self):
        row = self.installment_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "اختيار قسط", "حدد قسطاً من الجدول.")
            return
        installment_id = int(self.installment_table.item(row, 6).text())
        reason = ask_reversal_reason(
            self, "إعفاء قسط",
            f"إعفاء القسط رقم {self.installment_table.item(row, 0).text()} "
            f"المتبقي {self.installment_table.item(row, 4).text()}")
        if reason is None:
            return
        try:
            self._reversals().waive_installment(installment_id, reason)
            self.refresh_all()
            QMessageBox.information(self, "تم الإعفاء", "أُعفي القسط بتوثيق كامل.")
        except Exception as exc:
            QMessageBox.warning(self, "تعذر الإعفاء", str(exc))

    def contract_transition(self, defaulted):
        contract_id = self.selected_contract_id()
        if contract_id is None:
            QMessageBox.information(self, "اختيار عقد", "حدد عقداً من الجدول.")
            return
        title = "تعثر العقد" if defaulted else "إعادة تفعيل العقد"
        reason = ask_reversal_reason(self, title, title + " للعقد المحدد")
        if reason is None:
            return
        try:
            self._reversals().set_contract_defaulted(
                contract_id, reason, defaulted=defaulted)
            self.refresh_all()
        except Exception as exc:
            QMessageBox.warning(self, "تعذر الانتقال", str(exc))

    def cancel_contract(self):
        contract_id = self.selected_contract_id()
        if contract_id is None:
            QMessageBox.information(self, "اختيار عقد", "حدد عقداً من الجدول.")
            return
        reason = ask_reversal_reason(
            self, "إلغاء عقد",
            "إلغاء العقد المحدد وإعادة المخزون (يلزم عكس أي مقبوض قائم أولًا)")
        if reason is None:
            return
        try:
            self._reversals().cancel_contract(contract_id, reason)
            self.refresh_all()
            QMessageBox.information(self, "تم الإلغاء", "أُلغي العقد وعاد المخزون.")
        except Exception as exc:
            QMessageBox.warning(self, "تعذر الإلغاء", str(exc))

    def _selected_contract_or_warn(self):
        contract_id = self.selected_contract_id()
        if contract_id is None:
            QMessageBox.information(self, "اختيار عقد", "حدد عقداً من الجدول أولاً.")
        return contract_id

    def prepay_contract(self):
        contract_id = self._selected_contract_or_warn()
        if contract_id is None:
            return
        dialog = PrepayDialog(self.database_path, actor=self.actor,
                              contract_id=contract_id, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.refresh_contracts()
            self.refresh_installments()

    def reschedule_contract(self):
        contract_id = self._selected_contract_or_warn()
        if contract_id is None:
            return
        dialog = RescheduleDialog(self.database_path, actor=self.actor,
                                  contract_id=contract_id, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.refresh_contracts()
            self.refresh_installments()

    def exchange_contract_product(self):
        contract_id = self._selected_contract_or_warn()
        if contract_id is None:
            return
        from daftar_aqsat.database.connection import connect
        with connect(self.database_path) as db:
            row = db.execute("SELECT customer_id FROM contracts WHERE id=?",
                             (contract_id,)).fetchone()
        dialog = ExchangeDialog(
            self.database_path, actor=self.actor, parent=self,
            customer_id=row[0] if row else None, contract_id=contract_id)
        dialog.exec()

    def create_contract(self):
        if not self.customers.count():
            QMessageBox.information(self, "لا يوجد زبائن", "أضف زبوناً قبل إنشاء العقد.")
            return
        if not self.products.count():
            QMessageBox.information(self, "لا توجد منتجات", "أضف منتجاً قبل إنشاء العقد.")
            return
        dialog = NewContractDialog(
            [], [], self,
            customer_loader=lambda q: [
                (f"{c.full_name} — {c.customer_code}", c.id)
                for c in self.customers.list(q, limit=100)],
            product_loader=lambda q: [
                (f'{p["name"]} — {p["installment_price_da"]:,} دج — متوفر: {p["quantity_on_hand"]}',
                 p["id"])
                for p in self.products.list(q, limit=100)],
            preview_callback=self.contracts.preview)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        p = dialog.preview
        if p is not None and not confirm_summary(
                self, "تأكيد إنشاء العقد",
                f"الزبون: {p['customer_name']}\n"
                f"المنتج: {p['product_name']} × {p['quantity']}\n"
                f"الإجمالي: {p['total_da']:,} دج — المقدم: "
                f"{p['down_payment_da']:,} دج "
                f"({payment_method_label(dialog.down_method.currentData())})\n"
                f"المموّل: {p['financed_da']:,} دج على "
                f"{p['installment_count']} قسطًا، الأول "
                f"{p['first_installment_da']:,} دج بتاريخ {p['first_due_date']}\n"
                "سيُحجز المخزون وتُجدول الأقساط فور التأكيد.",
                "إنشاء العقد"):
            return
        try:
            contract_id = self.contracts.create(
                customer_id=dialog.customer.currentData(),
                product_id=dialog.product.currentData(),
                quantity=dialog.quantity.value(),
                down_payment_da=dialog.down.value(),
                down_payment_method=dialog.down_method.currentData(),
                installment_count=dialog.count.value(),
                first_due_date=dialog.first_due.date().toString("yyyy-MM-dd"),
            )
            self.refresh_contracts()
            for row in range(self.contract_table.rowCount()):
                if self.contract_table.item(row, 0).data(Qt.ItemDataRole.UserRole) == contract_id:
                    self.contract_table.selectRow(row)
                    break
            QMessageBox.information(self, "تم إنشاء العقد", "تم إنشاء العقد وجدولة الأقساط وحجز الكمية من المخزون.")
        except (ContractValidationError, ValueError) as exc:
            QMessageBox.warning(self, "تعذر إنشاء العقد", str(exc))

    def export_latest_receipt(self):
        contract_id = self.selected_contract_id()
        if contract_id is None:
            QMessageBox.information(self, 'اختر عقداً', 'حدد العقد أولاً.')
            return
        rows = [p for p in self.payments.list() if p.get('contract_id') == contract_id]
        if not rows:
            QMessageBox.information(self, 'لا توجد وصولات', 'لا توجد دفعات مسجلة لهذا العقد.')
            return
        payment = rows[0]
        default_name = payment['receipt_number'] + '.pdf'
        path, _ = QFileDialog.getSaveFileName(self, 'حفظ وصل القبض', default_name, 'PDF (*.pdf)')
        if not path:
            return
        try:
            output = self.receipts.export_pdf(payment['id'], path)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(output.resolve())))
        except Exception as exc:
            QMessageBox.warning(self, 'تعذر إنشاء الوصل', str(exc))

    def collect_payment(self):
        row = self.installment_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "اختر قسطاً", "حدد القسط المراد تحصيله.")
            return
        installment_id = int(self.installment_table.item(row, 6).text())
        remaining_text = self.installment_table.item(row, 4).text().split()[0].replace(",", "")
        remaining = int(remaining_text)
        if remaining <= 0:
            QMessageBox.information(self, "قسط مسدد", "هذا القسط مسدد بالكامل.")
            return
        amount, ok = QInputDialog.getInt(
            self, "تسجيل تحصيل", "مبلغ الدفعة بالدينار:", remaining, 1, remaining
        )
        if not ok:
            return
        methods = ["نقداً", "تحويل بنكي", "صك", "أخرى"]
        method, ok = QInputDialog.getItem(self, "طريقة الدفع", "اختر طريقة الدفع:", methods, 0, False)
        if not ok:
            return
        method_key = {"نقداً": "cash", "تحويل بنكي": "bank_transfer", "صك": "cheque", "أخرى": "other"}[method]
        if not confirm_summary(
                self, "تأكيد التحصيل",
                f"مبلغ الدفعة: {amount:,} دج\nطريقة الدفع: {method}\n"
                f"المتبقي على القسط بعدها: {remaining - amount:,} دج",
                "تسجيل التحصيل"):
            return
        try:
            payment_id = self.payments.collect(installment_id, amount, method_key)
            self.refresh_installments()
            self.refresh_contracts()
            receipt = next((p for p in self.payments.list() if p["id"] == payment_id), None)
            if receipt:
                QMessageBox.information(
                    self, "تم التحصيل",
                    f"تم تسجيل الدفعة بنجاح.\nرقم الوصل: {receipt['receipt_number']}\nالمبلغ: {amount:,} دج",
                )
        except (PaymentValidationError, ValueError) as exc:
            QMessageBox.warning(self, "تعذر تسجيل التحصيل", str(exc))
