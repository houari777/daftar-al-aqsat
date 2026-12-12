"""Reports export screen and unified financial ledger."""
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt, QDate
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFileDialog,
    QMessageBox, QDateEdit, QTableWidget, QTableWidgetItem, QHeaderView, QComboBox,
)

from daftar_aqsat.core.permissions import can
from daftar_aqsat.services.reports import ReportService
from daftar_aqsat.services.finance import FinanceService


class ReportsPage(QWidget):
    def __init__(self, database_path, actor=None, parent=None):
        super().__init__(parent); self.actor=actor
        self.service = ReportService(database_path, actor=actor)
        self.finance = FinanceService(database_path, actor=actor)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

        root = QVBoxLayout(self)
        title = QLabel("التقارير والتصدير")
        title.setObjectName("pageTitle")
        root.addWidget(title)

        finance_title = QLabel("الدفتر المالي الموحد")
        finance_title.setObjectName("sectionTitle")
        root.addWidget(finance_title)
        info = QLabel(
            "يعرض المقبوضات والمدفوعات حسب الفترة، ويفصل تحصيل الأقساط السابقة "
            "عن مبيعات الفترة. صافي الربح المعروض تقديري وفق العقود والمبيعات "
            "والمصاريف المسجلة في النظام."
        )
        info.setWordWrap(True)
        root.addWidget(info)

        date_row = QHBoxLayout()
        self.start_date = QDateEdit()
        self.start_date.setCalendarPopup(True)
        self.start_date.setDisplayFormat("yyyy-MM-dd")
        today = QDate.currentDate()
        self.start_date.setDate(QDate(today.year(), today.month(), 1))
        self.end_date = QDateEdit()
        self.end_date.setCalendarPopup(True)
        self.end_date.setDisplayFormat("yyyy-MM-dd")
        self.end_date.setDate(today)
        date_row.addWidget(QLabel("من:"))
        date_row.addWidget(self.start_date)
        date_row.addWidget(QLabel("إلى:"))
        date_row.addWidget(self.end_date)
        refresh = QPushButton("تحديث الملخص")
        refresh.clicked.connect(self.refresh_finance)
        date_row.addWidget(refresh)
        export_finance = QPushButton("تصدير الدفتر المالي Excel")
        export_finance.clicked.connect(self.export_finance)
        export_finance.setVisible(can(actor, "finance.export"))
        date_row.addWidget(export_finance)
        root.addLayout(date_row)

        self.finance_summary = QLabel("اختر الفترة ثم حدّث الملخص.")
        self.finance_summary.setWordWrap(True)
        self.finance_summary.setObjectName("financeSummary")
        root.addWidget(self.finance_summary)

        self.finance_table = QTableWidget(0, 6)
        self.finance_table.setHorizontalHeaderLabels(
            ["التاريخ", "نوع الحركة", "الطرف", "طريقة الدفع", "المقبوض (دج)", "المدفوع (دج)"]
        )
        self.finance_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.finance_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.finance_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.finance_table.setMaximumHeight(250)
        root.addWidget(self.finance_table)
        self.refresh_finance()

        exports_title = QLabel("تقارير التشغيل")
        exports_title.setObjectName("sectionTitle")
        root.addWidget(exports_title)
        info = QLabel("صدّر تقارير Excel محلية للمخزون والأقساط والمتأخرات وأرصدة الموردين.")
        info.setWordWrap(True)
        root.addWidget(info)

        for label, fn in [
            ("تقرير المخزون", self.service.inventory),
            ("تقرير جميع الأقساط غير المسددة", lambda p: self.service.installments(p, False)),
            ("تقرير الأقساط المتأخرة", lambda p: self.service.installments(p, True)),
            ("تقرير ديون الموردين", self.service.supplier_balances),
            ("تقرير المبيعات النقدية والمرتجعات", self.service.cash_sales),
            ("تقرير إغلاقات الصندوق والفروقات", self.service.cash_sessions),
        ]:
            btn = QPushButton(label)
            btn.clicked.connect(lambda checked=False, f=fn, n=label: self.export(f, n))
            btn.setVisible(can(actor, "reports.export"))
            root.addWidget(btn)
        filtered_title = QLabel("تقارير مفلترة بالفترة (PDF / Excel)")
        filtered_title.setObjectName("sectionTitle"); root.addWidget(filtered_title)
        row = QHBoxLayout(); self.report_kind = QComboBox()
        for label, kind in [("المبيعات","sales"),("التحصيلات","collections"),
                            ("المتأخرات","overdue"),("ديون الزبائن","customer_debts"),
                            ("المصاريف","expenses"),("المخزون","stock"),
                            ("الأكثر مبيعًا","best_sellers"),("نشاط الموظفين","employee_activity"),
                            ("الصيانة","maintenance")]:
            self.report_kind.addItem(label, kind)
        row.addWidget(self.report_kind, 1)
        for label, pdf in [("تصدير Excel مفلتر", False), ("تصدير PDF مفلتر", True)]:
            btn = QPushButton(label); btn.setVisible(can(actor, "reports.export"))
            btn.clicked.connect(lambda checked=False, p=pdf: self.export_filtered(p))
            row.addWidget(btn)
        root.addLayout(row)
        root.addStretch(1)

    def _period_values(self):
        return (
            self.start_date.date().toString("yyyy-MM-dd"),
            self.end_date.date().toString("yyyy-MM-dd"),
        )

    def refresh_finance(self):
        try:
            start, end = self._period_values()
            summary = self.finance.summary(start, end)
            self.finance_summary.setText(
                f"المقبوض من أقساط سابقة: {summary['installment_collections_da']:,} دج"
                f"    |    مقدمات العقود: {summary['contract_down_payments_da']:,} دج\n"
                f"تحصيلات البيع النقدي: {summary['pos_collections_da']:,} دج"
                f"    |    المصاريف: {summary['expenses_da']:,} دج"
                f"    |    تسديد الموردين: {summary['supplier_payments_da']:,} دج\n"
                f"صافي حركة الصندوق: {summary['net_cash_movement_da']:,} دج"
                f"    |    صافي المبيعات: {summary['sales_net_da']:,} دج"
                f"    |    الربح التشغيلي التقديري: {summary['net_profit_da']:,} دج"
            )
            rows = self.finance.movements(start, end)
            self.finance_table.setRowCount(len(rows))
            for row_index, row in enumerate(rows):
                values = [
                    row["movement_date"], row["movement_type"], row["party"],
                    row["payment_method_label"], f"{row['incoming_da']:,}",
                    f"{row['outgoing_da']:,}",
                ]
                for column, value in enumerate(values):
                    self.finance_table.setItem(
                        row_index, column, QTableWidgetItem(str(value))
                    )
        except Exception as exc:
            QMessageBox.warning(self, "الدفتر المالي", str(exc))

    def export_finance(self):
        start, end = self._period_values()
        default_name = f"الدفتر_المالي_{start}_{end}.xlsx"
        path, _ = QFileDialog.getSaveFileName(
            self, "حفظ الدفتر المالي", default_name, "Excel (*.xlsx)"
        )
        if not path:
            return
        try:
            result = self.finance.export_excel(path, start, end)
            QMessageBox.information(
                self, "تم التصدير", f"تم حفظ الدفتر المالي:\n{result}"
            )
        except Exception as exc:
            QMessageBox.critical(self, "فشل التصدير", str(exc))

    def export(self, fn, title):
        path, _ = QFileDialog.getSaveFileName(
            self, "حفظ التقرير", title + ".xlsx", "Excel (*.xlsx)"
        )
        if not path:
            return
        try:
            result = fn(path)
            QMessageBox.information(
                self, "تم التصدير", f"تم حفظ التقرير:\n{result}"
            )
        except Exception as exc:
            QMessageBox.critical(self, "فشل التصدير", str(exc))


    def export_filtered(self, pdf):
        start, end = self._period_values()
        kind = self.report_kind.currentData()
        ext = "pdf" if pdf else "xlsx"
        path, _ = QFileDialog.getSaveFileName(
            self, "حفظ التقرير المفلتر", f"تقرير_{kind}.{ext}",
            "PDF (*.pdf)" if pdf else "Excel (*.xlsx)")
        if not path:
            return
        try:
            fn = self.service.export_filtered_pdf if pdf else self.service.export_filtered_excel
            result = fn(path, kind, start_date=start, end_date=end)
            QMessageBox.information(self, "تم التصدير", f"تم حفظ التقرير:\n{result}")
        except Exception as exc:
            QMessageBox.critical(self, "فشل التصدير", str(exc))
