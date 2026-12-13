"""Customer profile dialog: local documents and salary review."""
from pathlib import Path

import threading

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QFileDialog, QHBoxLayout, QLabel,
    QMessageBox, QProgressDialog, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QInputDialog,
)

from daftar_aqsat.core.labels import document_type_label, status_label

from daftar_aqsat.core.local_time import local_today
from daftar_aqsat.services.documents import DocumentService, DocumentStorageError
from daftar_aqsat.services.operations import OperationsService
from daftar_aqsat.services.salaries import SalaryService, SalaryValidationError
from daftar_aqsat.services.ocr import LocalOCR, OCRError
from daftar_aqsat.services.scanner import ScannerService, ScannerUnavailableError
from daftar_aqsat.services.settings import SettingsService


class _OcrWorker(QThread):
    """Runs OCR off the UI thread; cancellation is cooperative."""

    progressed = Signal(int, int)
    succeeded = Signal(str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, source, tesseract_cmd, parent=None):
        super().__init__(parent)
        self._source = source
        self._tesseract_cmd = tesseract_cmd
        self.cancel_event = threading.Event()

    def run(self):
        try:
            text = LocalOCR(tesseract_cmd=self._tesseract_cmd).extract(
                self._source,
                progress=lambda done, total: self.progressed.emit(done, total),
                cancel_event=self.cancel_event)
        except Exception as exc:
            from daftar_aqsat.services.ocr import OCRCancelled
            if isinstance(exc, OCRCancelled):
                self.cancelled.emit()
            else:
                self.failed.emit(str(exc))
            return
        self.succeeded.emit(text)


class CustomerProfileDialog(QDialog):
    def __init__(self, customer, database_path, data_directory, actor=None, parent=None):
        super().__init__(parent)
        self.actor = actor
        self.customer = customer
        self.documents = DocumentService(database_path, data_directory, actor=actor)
        self.salaries = SalaryService(database_path, actor=actor)
        self.setWindowTitle(f"ملف الزبون — {customer.full_name}")
        self.setMinimumSize(760, 620)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root = QVBoxLayout(self)
        root.addWidget(QLabel(f"{customer.full_name} — {customer.customer_code}"))
        self.ops = OperationsService(database_path, actor=actor)
        self.summary_label = QLabel(""); self.summary_label.setWordWrap(True); root.addWidget(self.summary_label)
        ref_btn = QPushButton("إضافة شخص مرجعي"); ref_btn.clicked.connect(self.add_reference); root.addWidget(ref_btn)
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
        self.ocr_btn = QPushButton("استخراج النص OCR")
        self.ocr_btn.clicked.connect(self.run_ocr)
        ocr_btn = self.ocr_btn
        doc_bar.addWidget(self.doc_type, 1)
        doc_bar.addWidget(add_doc)
        doc_bar.addWidget(ocr_btn)
        root.addLayout(doc_bar)
        # Direct scanning (WIA/TWAIN on Windows).  Discovery is manual:
        # probing COM on dialog open could stall the UI.  With no device
        # selected the Windows scan dialog is used as the picker.
        self.scanner = ScannerService(actor=actor)
        scan_bar = QHBoxLayout()
        self.scanner_device = QComboBox()
        self.scanner_device.addItem("الماسح: اضغط «اكتشاف» أو امسح بحوار Windows", None)
        discover_btn = QPushButton("اكتشاف الماسح")
        discover_btn.clicked.connect(self.discover_scanners)
        self.scan_dpi = QComboBox()
        for dpi in (150, 200, 300, 600):
            self.scan_dpi.addItem(f"{dpi} dpi", dpi)
        self.scan_dpi.setCurrentIndex(2)
        self.scan_color = QComboBox()
        for label, key in [("ملوّن", "color"), ("رمادي", "grayscale"),
                           ("أبيض وأسود", "black_white")]:
            self.scan_color.addItem(label, key)
        self.scan_format = QComboBox()
        for label, key in [("PNG", "png"), ("JPG", "jpg"),
                           ("TIFF", "tiff"), ("PDF", "pdf")]:
            self.scan_format.addItem(label, key)
        scan_btn = QPushButton("مسح وثيقة بالماسح")
        scan_btn.clicked.connect(self.scan_document)
        scan_bar.addWidget(self.scanner_device, 2)
        scan_bar.addWidget(discover_btn)
        scan_bar.addWidget(self.scan_dpi)
        scan_bar.addWidget(self.scan_color)
        scan_bar.addWidget(self.scan_format)
        scan_bar.addWidget(scan_btn)
        root.addLayout(scan_bar)
        self.docs_table = QTableWidget(0, 3)
        self.docs_table.setHorizontalHeaderLabels(["نوع الوثيقة", "اسم الملف", "حالة OCR"])
        self.docs_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.docs_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.docs_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.docs_table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.docs_table, 1)

        root.addWidget(QLabel("كشوف الراتب — أدخل القيم بعد مراجعة الوثيقة"))
        salary_bar = QHBoxLayout()
        self.month = QDateEdit()
        self.month.setCalendarPopup(True)
        self.month.setDisplayFormat("yyyy-MM")
        self.month.setDate(local_today().replace(day=1))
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
        self.salary_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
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
        self.refresh_summary()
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

    def discover_scanners(self):
        try:
            status = self.scanner.discover()
        except Exception as exc:
            QMessageBox.warning(self, "الماسح", str(exc))
            return
        self.scanner_device.clear()
        for device in status["devices"]:
            label = f"{device['name']} ({device['backend'].upper()})"
            self.scanner_device.addItem(
                label, (device["backend"], device["id"]))
        if not status["devices"]:
            self.scanner_device.addItem(
                "لا ماسح مكتشف — استورد ملفًا ممسوحًا", None)
            QMessageBox.information(self, "الماسح", status["message"])

    def scan_document(self):
        import tempfile
        from PySide6.QtCore import Qt as _Qt
        from PySide6.QtWidgets import QApplication
        selection = self.scanner_device.currentData()
        backend, device_id = selection if selection else ("auto", None)
        fmt = self.scan_format.currentData()
        suffix = {"png": ".png", "jpg": ".jpg",
                  "tiff": ".tiff", "pdf": ".pdf"}[fmt]
        handle, temp_name = tempfile.mkstemp(
            prefix="daftar-scan-", suffix=suffix)
        import os
        os.close(handle)
        temp_path = Path(temp_name)
        QApplication.setOverrideCursor(_Qt.CursorShape.WaitCursor)
        try:
            self.scanner.scan_to_file(
                temp_path, device_id=device_id, backend=backend,
                dpi=self.scan_dpi.currentData(),
                color_mode=self.scan_color.currentData(),
                image_format=fmt,
                # No explicit device -> let Windows show its picker.
                use_dialog=device_id is None)
            self.documents.add(
                self.customer.id, self.doc_type.currentData(), temp_path)
        except (ScannerUnavailableError, DocumentStorageError,
                OSError) as exc:
            QMessageBox.warning(self, "تعذر المسح", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
            temp_path.unlink(missing_ok=True)
        self.refresh_documents()
        self.refresh_summary()
        message = "تم مسح الوثيقة وأرشفتها محليًا."
        if self.scanner.last_warnings:
            message += "\n" + "\n".join(self.scanner.last_warnings)
        QMessageBox.information(self, "تم المسح", message)

    def run_ocr(self):
        if getattr(self, "_ocr_worker", None) is not None:
            return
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
            tesseract_cmd = SettingsService(
                self.salaries.database_path, actor=self.actor).get(
                    'tesseract_cmd') or None
        except Exception as exc:
            QMessageBox.warning(self, "تعذر تشغيل OCR", str(exc))
            return
        self._ocr_document_id = document_id
        worker = _OcrWorker(source, tesseract_cmd, self)
        self._ocr_worker = worker
        progress = QProgressDialog(
            "جارٍ استخراج النص محليًا…", "إلغاء", 0, 1, self)
        progress.setWindowTitle("استخراج النص OCR")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        self._ocr_progress = progress
        worker.progressed.connect(self._ocr_progressed)
        worker.succeeded.connect(self._ocr_succeeded)
        worker.failed.connect(self._ocr_failed)
        worker.cancelled.connect(self._ocr_cancelled)
        worker.finished.connect(self._ocr_finished)
        progress.canceled.connect(worker.cancel_event.set)
        self.ocr_btn.setEnabled(False)
        worker.start()
        progress.show()

    def _ocr_progressed(self, done, total):
        progress = getattr(self, "_ocr_progress", None)
        if progress is not None:
            progress.setMaximum(max(1, total))
            progress.setValue(done)
            progress.setLabelText(
                f"جارٍ استخراج النص محليًا… صفحة {min(done + 1, total)} من {total}")

    def _ocr_cleanup(self):
        progress = getattr(self, "_ocr_progress", None)
        if progress is not None:
            progress.close()
            self._ocr_progress = None
        self.ocr_btn.setEnabled(True)

    def _ocr_finished(self):
        self._ocr_worker = None

    def _ocr_cancelled(self):
        self._ocr_cleanup()
        QMessageBox.information(
            self, "أُلغي OCR", "أُلغي استخراج النص ولم يُحفظ أي نص جزئي.")

    def _ocr_failed(self, message):
        self._ocr_cleanup()
        QMessageBox.warning(self, "تعذر تشغيل OCR", message)

    def _ocr_succeeded(self, extracted):
        self._ocr_cleanup()
        document_id = self._ocr_document_id
        try:
            edited, ok = QInputDialog.getMultiLineText(
                self, "مراجعة نص OCR",
                "راجع النص المستخرج وصحح الأخطاء قبل تأكيده:",
                extracted
            )
            if not ok:
                self.documents.save_ocr_result(document_id, extracted, reviewed=False)
                self.refresh_documents()
                return
            self.documents.save_ocr_result(document_id, edited, reviewed=True)
            self.refresh_documents()
            QMessageBox.information(self, "تمت المراجعة", "تم حفظ النص بعد تأكيد المراجعة البشرية.")
        except Exception as exc:
            QMessageBox.warning(self, "خطأ", str(exc))

    def refresh_documents(self):
        rows = self.documents.list_for_customer(self.customer.id)
        self.docs_table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            values = (document_type_label(row["document_type"]), row["original_name"] or "—", status_label(row["ocr_status"]))
            for j, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setData(Qt.ItemDataRole.UserRole, row["id"])
                self.docs_table.setItem(i, j, cell)

    def save_salary(self):
        try:
            # Slip and manual commitment are saved in one transaction.
            self.salaries.save_slip(
                self.customer.id, self.month.date().toString("yyyy-MM"),
                self.net.value(), confirmed=self.confirm_salary.isChecked(),
                manual_commitment_da=self.commitment.value(),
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
                f"الالتزامات الشهرية القائمة (تشمل أقساط العقود النشطة): {result.existing_commitments_da:,} دج\n"
                f"القسط المقترح: {result.proposed_installment_da:,} دج\n"
                f"القدرة المتبقية بعد القسط المقترح: {result.remaining_capacity_da:,} دج\n"
                f"نسبة المديونية: {result.debt_ratio_percent:.1f}% | التقييم: {result.assessment_label_ar}\n"
                + (f"تحذير: التجاوز {result.warning_da:,} دج."
                   if result.exceeds_one_third else "لا يوجد تجاوز للسقف الإرشادي.")
                + "\nهذا تقييم مساعد وليس قرار قبول أو رفض."
            )
        except ValueError as exc:
            QMessageBox.warning(self, "لا يمكن التقييم", str(exc))


    def refresh_summary(self):
        try:
            cls = self.ops.customer_classification(self.customer.id)
            missing = self.ops.missing_documents(self.customer.id)
            refs = self.ops.references(self.customer.id)
            missing_text = "، ".join(m["label_ar"] for m in missing) if missing else "لا نقص"
            self.summary_label.setText(
                f"تصنيف السداد: {cls['label_ar']} | الرصيد: {cls['balance_da']:,} دج | "
                f"المتأخر: {cls['overdue_da']:,} دج | وثائق ناقصة: {missing_text} | "
                f"الأشخاص المرجعيون: {len(refs)}")
        except Exception:
            self.summary_label.setText("")

    def add_reference(self):
        from PySide6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "شخص مرجعي", "الاسم واللقب:")
        if not ok or not name.strip():
            return
        relation, ok = QInputDialog.getText(self, "شخص مرجعي", "صلة القرابة:")
        if not ok:
            return
        phone, ok = QInputDialog.getText(self, "شخص مرجعي", "رقم الهاتف:")
        if not ok:
            return
        try:
            self.ops.add_reference(self.customer.id, name, relation, phone)
            self.refresh_summary()
        except Exception as exc:
            QMessageBox.warning(self, "شخص مرجعي", str(exc))
