"""Functional Arabic customer management screen."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from pathlib import Path
from daftar_aqsat.ui.customer_profile import CustomerProfileDialog
from daftar_aqsat.ui.components import PaginationBar
from daftar_aqsat.core.permissions import can
from daftar_aqsat.services.customers import (
    CustomerService, CustomerValidationError, DuplicateNationalIdError,
)


class CustomerDialog(QDialog):
    def __init__(self, parent=None, customer=None):
        super().__init__(parent)
        self.setWindowTitle("إضافة زبون" if customer is None else "تعديل بيانات الزبون")
        self.setMinimumWidth(440)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        form = QFormLayout(self)
        self.name_input = QLineEdit(customer.full_name if customer else "")
        self.identity_input = QLineEdit(customer.national_id or "" if customer else "")
        self.phone_input = QLineEdit(customer.phone or "" if customer else "")
        self.ccp_input = QLineEdit(customer.ccp_account or "" if customer else "")
        self.address_input = QLineEdit(customer.address or "" if customer else "")
        self.employment_input = QLineEdit(customer.employment or "" if customer else "")
        self.notes_input = QLineEdit(customer.notes or "" if customer else "")
        self.name_input.setPlaceholderText("الاسم واللقب")
        self.identity_input.setPlaceholderText("الأرقام فقط")
        self.phone_input.setPlaceholderText("رقم الهاتف")
        self.ccp_input.setPlaceholderText("رقم الحساب البريدي CCP لمطابقة الاقتطاعات")
        for label, field in (
            ("الاسم واللقب *", self.name_input),
            ("رقم التعريف", self.identity_input),
            ("الهاتف", self.phone_input),
            ("الحساب البريدي CCP", self.ccp_input),
            ("العنوان", self.address_input),
            ("المهنة / مكان العمل", self.employment_input),
            ("ملاحظات", self.notes_input),
        ):
            form.addRow(label, field)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {
            "full_name": self.name_input.text(),
            "national_id": self.identity_input.text(),
            "phone": self.phone_input.text(),
            "ccp_account": self.ccp_input.text(),
            "address": self.address_input.text(),
            "employment": self.employment_input.text(),
            "notes": self.notes_input.text(),
        }


class CustomersPage(QWidget):
    def __init__(self, database_path, actor=None, parent=None):
        super().__init__(parent)
        self.actor = actor
        self.database_path = Path(database_path)
        self.data_directory = self.database_path.parent
        self.service = CustomerService(database_path, actor=actor)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        layout = QVBoxLayout(self)
        heading = QLabel("إدارة الزبائن")
        heading.setObjectName("pageTitle")
        layout.addWidget(heading)
        layout.addWidget(QLabel("سجّل بيانات الزبائن وابحث بالاسم أو رقم التعريف أو الهاتف أو حساب CCP."))

        toolbar = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("بحث عن زبون...")
        self._page = 1
        self.search_input.textChanged.connect(self._search_changed)
        add_button = QPushButton("＋ زبون جديد")
        add_button.clicked.connect(self.add_customer)
        edit_button = QPushButton("تعديل")
        edit_button.clicked.connect(self.edit_selected)
        delete_button = QPushButton("حذف")
        delete_button.clicked.connect(self.delete_selected)
        profile_button = QPushButton("الملف والوثائق والراتب")
        profile_button.clicked.connect(self.open_profile)
        toolbar.addWidget(self.search_input, 1)
        toolbar.addWidget(add_button)
        toolbar.addWidget(edit_button)
        toolbar.addWidget(delete_button)
        toolbar.addWidget(profile_button)
        edit_button.setVisible(can(actor, "customers.update"))
        delete_button.setVisible(can(actor, "customers.delete"))
        profile_button.setVisible(can(actor, "documents.manage"))
        layout.addLayout(toolbar)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["الرمز", "الاسم واللقب", "رقم التعريف", "الهاتف", "حساب CCP", "العنوان", "المهنة"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(self.edit_selected)
        layout.addWidget(self.table, 1)
        self.pagination = PaginationBar()
        self.pagination.page_changed.connect(self._page_changed)
        layout.addWidget(self.pagination)
        self.status_label = QLabel()
        layout.addWidget(self.status_label)
        self.refresh()

    def _search_changed(self, *_):
        self._page = 1
        self.refresh()

    def _page_changed(self, page):
        self._page = page
        self.refresh()

    def refresh(self, *_):
        try:
            result = self.service.list_page(self.search_input.text(), self._page)
            self._page = result.page
            customers = result.items
            self.pagination.set_page(result)
            self.table.setRowCount(len(customers))
            for row_index, customer in enumerate(customers):
                values = (
                    customer.customer_code, customer.full_name,
                    (customer.national_id or "—") if can(self.actor, "documents.manage") else "•••",
                    customer.phone or "—", customer.ccp_account or "—", customer.address or "—", customer.employment or "—",
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    item.setData(Qt.ItemDataRole.UserRole, customer.id)
                    self.table.setItem(row_index, column, item)
            self.status_label.setText(f"إجمالي النتائج: {result.total:,}")
        except Exception as exc:
            QMessageBox.critical(self, "خطأ", f"تعذر تحميل قائمة الزبائن.\n{exc}")

    def _selected_customer_id(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, "اختيار زبون", "يرجى تحديد زبون من الجدول أولاً.")
            return None
        return self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def add_customer(self):
        dialog = CustomerDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.service.create(**dialog.values())
            self.refresh()
        except (CustomerValidationError, DuplicateNationalIdError) as exc:
            QMessageBox.warning(self, "تحقق من البيانات", str(exc))
        except Exception as exc:
            QMessageBox.critical(self, "خطأ", f"تعذر حفظ الزبون.\n{exc}")

    def edit_selected(self):
        customer_id = self._selected_customer_id()
        if customer_id is None:
            return
        customer = self.service.get(customer_id)
        dialog = CustomerDialog(self, customer)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.service.update(customer_id, **dialog.values())
            self.refresh()
        except CustomerValidationError as exc:
            QMessageBox.warning(self, "تحقق من البيانات", str(exc))
        except Exception as exc:
            QMessageBox.critical(self, "خطأ", f"تعذر تعديل بيانات الزبون.\n{exc}")

    def delete_selected(self):
        customer_id = self._selected_customer_id()
        if customer_id is None:
            return
        answer = QMessageBox.question(
            self, "تأكيد الحذف", "هل تريد حذف سجل هذا الزبون؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.service.delete(customer_id)
            self.refresh()
        except CustomerValidationError as exc:
            QMessageBox.warning(self, "لا يمكن الحذف", str(exc))
        except Exception as exc:
            QMessageBox.critical(self, "خطأ", f"تعذر حذف الزبون.\n{exc}")

    def open_profile(self):
        customer_id = self._selected_customer_id()
        if customer_id is None:
            return
        customer = self.service.get(customer_id)
        dialog = CustomerProfileDialog(
            customer, self.database_path, self.data_directory,
            actor=self.actor, parent=self
        )
        dialog.exec()
