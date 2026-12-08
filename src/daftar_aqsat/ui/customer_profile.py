"""Customer profile dialog: local documents and salary review."""
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QFileDialog, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QInputDialog,
)

from daftar_aqsat.services.documents import DocumentService, DocumentStorageError
from daftar_aqsat.services.salaries import SalaryService, SalaryValidationError
from daftar_aqsat.services.ocr import LocalOCR, OCRError
from daftar_aqsat.services.settings import SettingsService


class CustomerProfileDialog(QDialog):
    def __init__(self, customer, database_path, data_directory, parent=None):
        super().__init__(parent)
        self.customer = customer
        self.documents = DocumentService(database_path, data_directory)
        self.salaries = SalaryService(database_path)
        self.setWindowTitle(f"ملف الزبون — {customer.full_name}")
        self.setMinimumSize(760, 620)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root = QVBoxLayout(self)
        root.addWidget(QLabel(f"{customer.full_name} — {customer.customer_code}"))
        root.addWidget(QLabel("وثائق الزبون"))
        doc_bar = QHBoxLayout()
        self.doc_type = QComboBox()
        for label, key in [
            ("بطاقة التعريف", "national_id"),
            ("شهادة الإقامة", "residence_certificate"),
            ("صك مشطوب", "crossed_cheque"),
            ("كشف راتب", "salary_slip"),
            ("وثيقة أخرى", "other"),
        ]:
            self.doc_type.addItem(label, key)
        add_doc = QPushButton("إضافة وثيقة من الجهاز")
        add_doc.clicked.connect(self.add_document)
        ocr_btn = QPushButton("استخراج النص OCR")
        ocr_btn.clicked.connect(self.run_ocr)
        doc_bar.addWidget(self.doc_type, 1)
        doc_bar.addWidget(add_doc)
        doc_bar.addWidget(ocr_btn)
        root.addLayout(doc_bar)
        self.docs_table = QTableWidget(0, 3)
        self.docs_table.setHorizontalHeaderLabels(["نوع الوثيقة", "اسم الملف", "حالة OCR"])
        self.docs_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.docs_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.docs_table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.docs_table, 1)

        root.addWidget(QLabel("كشوف الراتب — أدخل القيم بعد مراجعة الوثيقة"))
        salary_bar = QHBoxLayout()
        self.month = QDateEdit()
        self.month.setCalendarPopup(True)
        self.month.setDisplayFormat("yyyy-MM")
        self.month.setDate(date.today().replace(day=1))
        self.net = QSpinBox()
        self.net.setRange(0, 2_000_000_000)
        self.net.setPrefix("صافي الراتب: ")
        self.net.setSuffix(" دج")
        self.commitment = QSpinBox()
        self.commitment.setRange(0, 2_000_000_000)
        self.commitment.setPrefix("التزام شهري: ")
        self.commitment.setSuffix(" دج")
        self.confirm_salary = QCheckBox("راجعت كشف الراتب وأؤكد صحة البيانات المدخلة")
        root.addWidget(self.confirm_salary)
        save = QPushButton("حفظ كشف الراتب")
        save.clicked.connect(self.save_salary)
        salary_bar.addWidget(self.month)
        salary_bar.addWidget(self.net, 1)
        salary_bar.addWidget(self.commitment, 1)
        salary_bar.addWidget(save)
        root.addLayout(salary_bar)
        self.salary_table = QTableWidget(0, 3)
        self.salary_table.setHorizontalHeaderLabels(["الشهر", "صافي الراتب", "الحالة"])
        self.salary_table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.salary_table, 1)

        assess_bar = QHBoxLayout()
        self.proposed = QSpinBox()
        self.proposed.setRange(0, 2_000_000_000)
        self.proposed.setPrefix("القسط المقترح: ")
        self.proposed.setSuffix(" دج")
        assess = QPushButton("تحليل القدرة على التسديد")
        assess.clicked.connect(self.assess_salary)
        assess_bar.addWidget(self.proposed, 1)
        assess_bar.addWidget(assess)
        root.addLayout(assess_bar)
        self.result = QLabel("يلزم تأكيد ثلاثة كشوف راتب قبل إجراء التقييم.")
        self.result.setWordWrap(True)
        root.addWidget(self.result)
        self.refresh_documents()
        self.refresh_salaries()

    def add_document(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "اختيار وثيقة", "",
            "Documents (*.pdf *.png *.jpg *.jpeg *.tif *.tiff)",
        )
        if not path:
            return
        try:
            self.documents.add(self.customer.id, self.doc_type.currentData(), path)
            self.refresh_documents()
            QMessageBox.information(self, "تم الحفظ", "تمت أرشفة نسخة محلية من الوثيقة.")
        except (DocumentStorageError, OSError) as exc:
            QMessageBox.warning(self, "تعذر حفظ الوثيقة", str(exc))

    def run_ocr(self):
        row_index = self.docs_table.currentRow()
        if row_index < 0:
            QMessageBox.information(self, "اختيار وثيقة", "حدد الوثيقة المراد تحليلها.")
            return
        document_id = self.docs_table.item(row_index, 0).data(Qt.ItemDataRole.UserRole)
        document = next((x for x in self.documents.list_for_customer(self.customer.id) if x["id"] == document_id), None)
        if document is None:
            return
        try:
            source = self.documents.resolve(document["relative_path"])
            tesseract_cmd = SettingsService(self.salaries.database_path).get('tesseract_cmd') or None
            extracted = LocalOCR(tesseract_cmd=tesseract_cmd).extract(source)
            edited, ok = QInputDialog.getMultiLineText(
                self, "مراجعة نص OCR",
                "راجع النص المستخرج وصحح الأخطاء قبل تأكيده:",
                extracted
            )
            if not ok:
                self.documents.save_ocr_result(document_id, extracted, reviewed=False)
                return
            self.documents.save_ocr_result(document_id, edited, reviewed=True)
            self.refresh_documents()
            QMessageBox.information(self, "تمت المراجعة", "تم حفظ النص بعد تأكيد المراجعة البشرية.")
        except OCRError as exc:
            QMessageBox.warning(self, "تعذر تشغيل OCR", str(exc))
        except Exception as exc:
            QMessageBox.warning(self, "خطأ", str(exc))

    def refresh_documents(self):
        rows = self.documents.list_for_customer(self.customer.id)
        self.docs_table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            values = (row["document_type"], row["original_name"] or "—", row["ocr_status"])
            for j, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setData(Qt.ItemDataRole.UserRole, row["id"])
                self.docs_table.setItem(i, j, cell)

    def save_salary(self):
        try:
            slip_id = self.salaries.save_slip(
                self.customer.id, self.month.date().toString("yyyy-MM"),
                self.net.value(), confirmed=self.confirm_salary.isChecked(),
            )
            from daftar_aqsat.database.connection import connect
            with connect(self.salaries.database_path) as db:
                db.execute("DELETE FROM salary_deductions WHERE salary_slip_id=? AND description=?", (slip_id, "التزام شهري مدخل يدوياً"))
            if self.commitment.value():
                self.salaries.add_deduction(
                    slip_id, "التزام شهري مدخل يدوياً", self.commitment.value(),
                    is_monthly_commitment=True, confirmed=self.confirm_salary.isChecked(),
                )
            QMessageBox.information(
                self, "تم الحفظ",
                "تم حفظ الكشف بعد المراجعة والتأكيد." if self.confirm_salary.isChecked() else "حُفظ الكشف كمسودة غير مؤكدة. يجب مراجعته وتأكيده قبل التقييم.",
            )
            self.refresh_salaries()
        except (SalaryValidationError, ValueError) as exc:
            QMessageBox.warning(self, "بيانات غير صحيحة", str(exc))

    def refresh_salaries(self):
        rows = self.salaries.list_slips(self.customer.id)
        self.salary_table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            values = (
                row["salary_month"], f'{row["net_salary_da"]:,} دج',
                "مؤكد" if row["confirmed"] else "غير مؤكد",
            )
            for j, value in enumerate(values):
                self.salary_table.setItem(i, j, QTableWidgetItem(str(value)))

    def assess_salary(self):
        try:
            result = self.salaries.assess(self.customer.id, self.proposed.value())
            self.result.setText(
                f"متوسط صافي الراتب: {result.average_net_salary_da:,} دج\n"
                f"سقف الثلث: {result.one_third_limit_da:,} دج\n"
                f"الالتزامات الشهرية المؤكدة: {result.existing_commitments_da:,} دج\n"
                f"القسط المقترح: {result.proposed_installment_da:,} دج\n"
                f"القدرة المتبقية: {result.remaining_capacity_da:,} دج\n"
                + (f"تحذير: التجاوز {result.warning_da:,} دج."
                   if result.exceeds_one_third else "لا يوجد تجاوز للسقف الإرشادي.")
                + "\nهذا تقييم مساعد وليس قرار قبول أو رفض."
            )
        except ValueError as exc:
            QMessageBox.warning(self, "لا يمكن التقييم", str(exc))
