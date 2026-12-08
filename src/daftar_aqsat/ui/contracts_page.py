"""Installment contracts and collections screen."""
from datetime import date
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

from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.contracts import ContractService, ContractValidationError
from daftar_aqsat.services.payments import PaymentService, PaymentValidationError
from daftar_aqsat.services.receipts import ReceiptService


class NewContractDialog(QDialog):
    def __init__(self, customers, products, parent=None):
        super().__init__(parent)
        self.setWindowTitle("إنشاء عقد تقسيط")
        self.setMinimumWidth(480)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        form = QFormLayout(self)
        self.customer = QComboBox()
        for customer in customers:
            self.customer.addItem(
                f"{customer.full_name} — {customer.customer_code}", customer.id
            )
        self.product = QComboBox()
        for product in products:
            self.product.addItem(
                f'{product["name"]} — {product["installment_price_da"]:,} دج — متوفر: {product["quantity_on_hand"]}',
                product["id"],
            )
        self.quantity = QSpinBox()
        self.quantity.setRange(1, 10000)
        self.down = QSpinBox()
        self.down.setRange(0, 2_000_000_000)
        self.down.setSuffix(" دج")
        self.count = QSpinBox()
        self.count.setRange(1, 120)
        self.count.setValue(12)
        self.first_due = QDateEdit()
        self.first_due.setCalendarPopup(True)
        self.first_due.setDisplayFormat("yyyy-MM-dd")
        self.first_due.setDate(date.today())
        form.addRow("الزبون", self.customer)
        form.addRow("المنتج", self.product)
        form.addRow("الكمية", self.quantity)
        form.addRow("المقدم", self.down)
        form.addRow("عدد الأقساط", self.count)
        form.addRow("تاريخ أول قسط", self.first_due)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)


class ContractsPage(QWidget):
    def __init__(self, database_path, parent=None):
        super().__init__(parent)
        self.database_path = Path(database_path)
        self.customers = CustomerService(database_path)
        self.products = ProductService(database_path)
        self.contracts = ContractService(database_path)
        self.payments = PaymentService(database_path)
        self.receipts = ReceiptService(database_path)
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
        self.search.currentTextChanged.connect(self.refresh_contracts)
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
        root.addLayout(action)
        self.status = QLabel("اختر عقداً لعرض الأقساط.")
        root.addWidget(self.status)
        self.refresh_all()

    def refresh_all(self):
        self.refresh_contracts()
        self.installment_table.setRowCount(0)

    def refresh_contracts(self, *_):
        rows = self.contracts.list(self.search.currentText())
        self.contract_table.setRowCount(len(rows))
        for i, item in enumerate(rows):
            values = (
                item["contract_number"], item["full_name"], item["contract_date"],
                f'{item["total_price_da"]:,} دج', f'{item["down_payment_da"]:,} دج',
                f'{item["paid_da"]:,} دج', item["status"],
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
                f'{remaining:,} دج', item["status"], item["id"],
            )
            for j, value in enumerate(values):
                self.installment_table.setItem(i, j, QTableWidgetItem(str(value)))
        self.status.setText(f"عدد الأقساط: {len(rows)}")

    def create_contract(self):
        customers = self.customers.list()
        products = self.products.list()
        if not customers:
            QMessageBox.information(self, "لا يوجد زبائن", "أضف زبوناً قبل إنشاء العقد.")
            return
        if not products:
            QMessageBox.information(self, "لا توجد منتجات", "أضف منتجاً قبل إنشاء العقد.")
            return
        dialog = NewContractDialog(customers, products, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            contract_id = self.contracts.create(
                customer_id=dialog.customer.currentData(),
                product_id=dialog.product.currentData(),
                quantity=dialog.quantity.value(),
                down_payment_da=dialog.down.value(),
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
