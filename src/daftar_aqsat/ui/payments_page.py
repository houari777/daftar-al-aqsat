"""Payment ledger, receipt reprint, legacy import and CCP pointage."""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from daftar_aqsat.core.labels import payment_method_label
from daftar_aqsat.core.permissions import can
from daftar_aqsat.services.imports import CATEGORY_LABELS, ImportService
from daftar_aqsat.services.payments import PaymentService
from daftar_aqsat.services.receipts import ReceiptService
from daftar_aqsat.services.reversals import ReversalService
from daftar_aqsat.ui.components import PaginationBar
from daftar_aqsat.ui.reversal_dialog import ask_reversal_reason


def _fill_table(table, headers, rows):
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setRowCount(len(rows))
    table.horizontalHeader().setSectionResizeMode(
        QHeaderView.ResizeMode.Stretch)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            table.setItem(i, j, QTableWidgetItem(str(value)))


class _PreviewDialog(QDialog):
    """Preview table + summary; nothing is written until «تأكيد»."""

    def __init__(self, title, summary_text, headers, rows, confirm_text,
                 can_confirm, parent=None, extra_button=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.resize(920, 560)
        root = QVBoxLayout(self)
        summary = QLabel(summary_text)
        summary.setWordWrap(True)
        root.addWidget(summary)
        table = QTableWidget()
        _fill_table(table, headers, rows)
        root.addWidget(table)
        buttons = QHBoxLayout()
        if extra_button is not None:
            buttons.addWidget(extra_button)
        buttons.addStretch(1)
        cancel = QPushButton("إلغاء")
        cancel.clicked.connect(self.reject)
        confirm = QPushButton(confirm_text)
        confirm.setEnabled(can_confirm)
        confirm.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(confirm)
        root.addLayout(buttons)


class PaymentsPage(QWidget):
    def __init__(self, database_path, actor=None, parent=None):
        super().__init__(parent)
        self.actor = actor
        self.database_path = database_path
        self.payments = PaymentService(database_path, actor=actor)
        self.receipts = ReceiptService(database_path, actor=actor)
        self.imports = ImportService(database_path, actor=actor)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root = QVBoxLayout(self)
        title = QLabel("سجل التحصيلات والوصولات")
        title.setObjectName("pageTitle")
        root.addWidget(title)
        bar = QHBoxLayout()
        self._page = 1
        self.search = QLineEdit()
        self.search.setPlaceholderText("بحث برقم الوصل أو الزبون أو العقد...")
        self.search.textChanged.connect(self._search_changed)
        refresh = QPushButton("تحديث")
        refresh.clicked.connect(self.refresh)
        export = QPushButton("طباعة / حفظ الوصل المحدد")
        export.clicked.connect(self.export_receipt)
        reverse = QPushButton("عكس التحصيل المحدد")
        reverse.clicked.connect(self.reverse_payment)
        reverse.setVisible(can(actor, "reversals.create"))
        bar.addWidget(self.search, 1)
        bar.addWidget(refresh)
        bar.addWidget(export)
        bar.addWidget(reverse)
        root.addLayout(bar)
        if can(actor, "imports.manage"):
            import_bar = QHBoxLayout()
            template = QPushButton("قالب Excel")
            template.clicked.connect(self.save_template)
            legacy = QPushButton("استيراد القوائم القديمة")
            legacy.clicked.connect(self.import_legacy)
            pointage = QPushButton("مطابقة اقتطاعات البريد (بالياج)")
            pointage.clicked.connect(self.pointage)
            import_bar.addWidget(template)
            import_bar.addWidget(legacy)
            import_bar.addWidget(pointage)
            import_bar.addStretch(1)
            root.addLayout(import_bar)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["رقم الوصل", "التاريخ", "الزبون", "العقد", "القسط",
             "طريقة الدفع", "المبلغ"])
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        root.addWidget(self.table)
        self.pagination = PaginationBar()
        self.pagination.page_changed.connect(self._page_changed)
        root.addWidget(self.pagination)
        self.refresh()

    def _search_changed(self, *_):
        self._page = 1
        self.refresh()

    def _page_changed(self, page):
        self._page = page
        self.refresh()

    def refresh(self, *_):
        result = self.payments.list_page(self.search.text(), self._page)
        self._page = result.page
        rows = result.items
        self.pagination.set_page(result)
        self.table.setRowCount(len(rows))
        for i, p in enumerate(rows):
            vals = [p["receipt_number"], p["payment_date"], p["full_name"],
                    p.get("contract_number") or "—",
                    p.get("installment_no") or "مقدم",
                    payment_method_label(p["payment_method"]),
                    f'{p["amount_da"]:,} دج']
            for j, v in enumerate(vals):
                cell = QTableWidgetItem(str(v))
                cell.setData(Qt.ItemDataRole.UserRole, p["id"])
                self.table.setItem(i, j, cell)

    def reverse_payment(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, "اختيار تحصيل",
                                    "حدد عملية قبض من الجدول.")
            return
        payment_id = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        reason = ask_reversal_reason(
            self, "عكس تحصيل",
            f"عكس الوصل {self.table.item(row, 0).text()} "
            f"بقيمة {self.table.item(row, 6).text()}")
        if reason is None:
            return
        try:
            ReversalService(self.payments.database_path,
                            actor=self.actor).reverse_payment(payment_id, reason)
            self.refresh()
            QMessageBox.information(self, "تم العكس",
                                    "سُجّل قيد مقابل موثق وبقي السجل الأصلي.")
        except Exception as exc:
            QMessageBox.warning(self, "تعذر العكس", str(exc))

    def export_receipt(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, "اختيار وصل",
                                    "حدد عملية قبض من الجدول.")
            return
        payment_id = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        receipt = self.receipts.get_payment(payment_id)
        path, _ = QFileDialog.getSaveFileName(
            self, "حفظ وصل القبض", receipt["receipt_number"] + ".pdf",
            "PDF (*.pdf)")
        if not path:
            return
        try:
            output = self.receipts.export_pdf(payment_id, path)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(output.resolve())))
        except Exception as exc:
            QMessageBox.critical(self, "تعذر إنشاء الوصل", str(exc))

    # -- legacy import + postal pointage -----------------------------------
    def save_template(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "حفظ قالب Excel", "قالب-القوائم-القديمة-واقتطاعات-البريد.xlsx",
            "Excel (*.xlsx)")
        if not path:
            return
        try:
            output = self.imports.create_template(path)
            QMessageBox.information(
                self, "تم حفظ القالب",
                "املأ ورقة «القوائم القديمة» بعقودك القديمة، وورقة "
                "«اقتطاعات البريد» عند وصول اقتطاعات CCP، ثم استوردهما "
                f"من هنا.\n{output}")
        except Exception as exc:
            QMessageBox.warning(self, "تعذر حفظ القالب", str(exc))

    def _open_import_file(self, title):
        path, _ = QFileDialog.getOpenFileName(
            self, title, "", "Excel / CSV (*.xlsx *.xlsm *.csv *.txt)")
        return path or None

    def import_legacy(self):
        path = self._open_import_file("اختر ملف القوائم القديمة")
        if not path:
            return
        try:
            preview = self.imports.preview_legacy(path)
        except Exception as exc:
            QMessageBox.warning(self, "تعذر قراءة الملف", str(exc))
            return
        summary = preview["summary"]
        rows = []
        for r in preview["rows"]:
            status = {"ready": "جاهز", "duplicate": "مكرر — يُتخطى",
                      "error": "خطأ"}[r["status"]]
            detail = " ".join(r["errors"] + r["warnings"])
            rows.append([r["row"], r["full_name"], r["contract_number"],
                         f'{r["monthly_da"]:,} دج', r["remaining_count"],
                         r["first_due_date"] or "—",
                         "زبون جديد" if r["customer_match"] == "new"
                         else "زبون موجود", status, detail])
        dialog = _PreviewDialog(
            "معاينة استيراد القوائم القديمة",
            f"الأسطر: {summary['total']} — جاهز: {summary['ready']} "
            f"(زبائن جدد: {summary['new_customers']})، "
            f"مكرر يُتخطى: {summary['duplicates']}، "
            f"أخطاء: {summary['errors']}، "
            f"إجمالي المتبقي: {summary['financed_da']:,} دج. "
            "لن يُحفظ شيء قبل التأكيد، والمقدم المدفوع سابقًا لا يُحسب "
            "تحصيلًا جديدًا ولا يُخصم من المخزون.",
            ["السطر", "الزبون", "رقم العقد", "القسط الشهري",
             "الأقساط المتبقية", "أول استحقاق", "الزبون", "الحالة", "ملاحظة"],
            rows, "تأكيد الاستيراد", summary["ready"] > 0, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            result = self.imports.apply_legacy(path)
        except Exception as exc:
            QMessageBox.warning(self, "تعذر الاستيراد", str(exc))
            return
        self.refresh()
        QMessageBox.information(
            self, "تم الاستيراد",
            f"أُنشئ {result['created_contracts']} عقدًا و"
            f"{result['created_customers']} زبونًا جديدًا، وتُخطي "
            f"{result['duplicates']} مكرر و{result['errors']} سطر خاطئ.")

    def pointage(self):
        path = self._open_import_file("اختر ملف اقتطاعات البريد")
        if not path:
            return
        try:
            preview = self.imports.preview_pointage(path)
        except Exception as exc:
            QMessageBox.warning(self, "تعذر قراءة الملف", str(exc))
            return
        summary = preview["summary"]
        rows = []
        for r in preview["rows"]:
            detail = " ".join(r["errors"] + r["warnings"])
            if r["allocations"]:
                detail = (detail + " " if detail else "") + "؛ ".join(
                    f"{a['contract_number']} قسط {a['installment_no']}: "
                    f"{a['amount_da']:,} دج" for a in r["allocations"])
            rows.append([r["row"],
                         r.get("customer_name") or r.get("full_name") or "—",
                         r.get("ccp_account") or "—",
                         f'{r["amount_da"]:,} دج',
                         r.get("deduction_date") or "—",
                         CATEGORY_LABELS[r["category"]], detail])
        for item in preview["unpaid"]:
            rows.append(["—", item["customer_name"],
                         item["ccp_account"] or "—",
                         f'{item["due_da"]:,} دج مستحق',
                         item["oldest_due_date"],
                         CATEGORY_LABELS["unpaid"],
                         f"{item['installments']} قسط مستحق بلا اقتطاع"])
        export_button = QPushButton("تصدير تقرير البالياج Excel")

        def export_report():
            target, _ = QFileDialog.getSaveFileName(
                self, "حفظ تقرير البالياج", "تقرير-بالياج-اقتطاعات-البريد.xlsx",
                "Excel (*.xlsx)")
            if not target:
                return
            try:
                self.imports.export_pointage_report(preview, target)
                QMessageBox.information(self, "تم التصدير",
                                        f"حُفظ التقرير:\n{target}")
            except Exception as exc:
                QMessageBox.warning(self, "تعذر التصدير", str(exc))

        export_button.clicked.connect(export_report)
        applicable = summary["paid"] + summary["partial"]
        dialog = _PreviewDialog(
            "معاينة مطابقة اقتطاعات البريد (بالياج)",
            f"سدد: {summary['paid']}، سدد جزئيًا/مبلغ مختلف: "
            f"{summary['partial']}، لم يسدد: {summary['unpaid']}، "
            f"غير معروف: {summary['unknown']}، مكرر: {summary['duplicates']}، "
            f"أخطاء: {summary['errors']}. سيُسجَّل عند التأكيد "
            f"{summary['allocated_da']:,} دج كاقتطاع بريدي دون الحاجة لفتح "
            "الصندوق، ولن يدخل نقدًا في درج الصندوق. المكرر وغير المعروف "
            "لا يُسجَّلان.",
            ["السطر", "الزبون", "حساب CCP", "المبلغ", "التاريخ", "الحالة",
             "التفاصيل"],
            rows, "تأكيد تسجيل الاقتطاعات", applicable > 0, parent=self,
            extra_button=export_button)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            result = self.imports.apply_pointage(path)
        except Exception as exc:
            QMessageBox.warning(self, "تعذر تسجيل الاقتطاعات", str(exc))
            return
        self.refresh()
        QMessageBox.information(
            self, "تمت المطابقة",
            f"سُجّل {result['posted_payments']} تحصيلًا بمبلغ "
            f"{result['posted_da']:,} دج. لم يسدد: {result['unpaid']}، "
            f"غير معروف: {result['unknown']}، مكرر متخطى: "
            f"{result['duplicates']}.")
