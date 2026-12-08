"""Daily cash drawer management page."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox,
    QLineEdit, QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QInputDialog,
)
from daftar_aqsat.services.cashbox import CashboxService, CashboxError
from daftar_aqsat.services.payments import PaymentService


class CashboxPage(QWidget):
    def __init__(self, database_path, parent=None):
        super().__init__(parent)
        self.cash = CashboxService(database_path)
        self.payments = PaymentService(database_path)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root = QVBoxLayout(self)
        title = QLabel("الصندوق والمصاريف")
        title.setObjectName("pageTitle")
        root.addWidget(title)
        actions = QHBoxLayout()
        self.opening = QSpinBox()
        self.opening.setRange(0, 2_000_000_000)
        self.opening.setSuffix(" دج")
        open_btn = QPushButton("فتح الصندوق")
        open_btn.clicked.connect(self.open_session)
        expense_btn = QPushButton("تسجيل مصروف")
        expense_btn.clicked.connect(self.add_expense)
        close_btn = QPushButton("إغلاق الصندوق")
        close_btn.clicked.connect(self.close_session)
        refresh_btn = QPushButton("تحديث")
        refresh_btn.clicked.connect(self.refresh)
        actions.addWidget(QLabel("رصيد الافتتاح:"))
        actions.addWidget(self.opening)
        actions.addWidget(open_btn)
        actions.addWidget(expense_btn)
        actions.addWidget(close_btn)
        actions.addWidget(refresh_btn)
        root.addLayout(actions)
        self.summary_label = QLabel()
        self.summary_label.setObjectName("pageTitle")
        root.addWidget(self.summary_label)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["التاريخ", "نوع الحركة", "المرجع", "الطرف / التفاصيل", "المبلغ", "تأثير الصندوق"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table)
        self.refresh()

    def open_session(self):
        try:
            self.cash.open_session(self.opening.value())
            self.refresh()
        except CashboxError as exc:
            QMessageBox.warning(self, "الصندوق", str(exc))

    def add_expense(self):
        category, ok = QInputDialog.getText(self, "مصروف جديد", "تصنيف المصروف:")
        if not ok:
            return
        amount, ok = QInputDialog.getInt(self, "مصروف جديد", "المبلغ بالدينار:", 1, 1, 2_000_000_000)
        if not ok:
            return
        description, _ = QInputDialog.getText(self, "مصروف جديد", "التفاصيل:")
        try:
            self.cash.add_expense(amount, category, description)
            self.refresh()
        except CashboxError as exc:
            QMessageBox.warning(self, "الصندوق", str(exc))

    def close_session(self):
        session = self.cash.current_session()
        if not session:
            QMessageBox.information(self, "الصندوق", "لا توجد جلسة مفتوحة.")
            return
        summary = self.cash.summary(session["id"])
        actual, ok = QInputDialog.getInt(
            self, "إغلاق الصندوق", "عدّ النقود فعلياً وأدخل الرصيد بالدينار:",
            summary["expected_balance_da"], 0, 2_000_000_000
        )
        if not ok:
            return
        result = self.cash.close_session(actual)
        QMessageBox.information(
            self, "نتيجة الإغلاق",
            f"الرصيد النظري: {result['expected_balance_da']:,} دج\n"
            f"الرصيد الفعلي: {result['actual_balance_da']:,} دج\n"
            f"الفرق: {result['difference_da']:,} دج"
        )
        self.refresh()

    def refresh(self):
        session = self.cash.current_session()
        if not session:
            self.summary_label.setText("الصندوق مغلق — افتح جلسة جديدة لبدء تسجيل العمليات النقدية.")
            self.table.setRowCount(0)
            return
        summary = self.cash.summary(session["id"])
        self.summary_label.setText(
            f"الصندوق مفتوح | الافتتاح: {session['opening_balance_da']:,} دج | "
            f"مقبوض نقدي: {summary['cash_in_da']:,} دج | "
            f"المصاريف: {summary['expenses_da']:,} دج | "
            f"تسديد الموردين: {summary.get('supplier_payments_da', 0):,} دج | "
            f"الرصيد المتوقع: {summary['expected_balance_da']:,} دج"
        )
        from daftar_aqsat.database.connection import connect
        with connect(self.cash.database_path) as db:
            rows = db.execute(
                """SELECT p.payment_date AS movement_date, 'قبض زبون' AS movement_type,
                p.receipt_number AS reference, cu.full_name AS party, p.amount_da AS amount,
                p.amount_da AS cash_effect FROM payments p JOIN customers cu ON cu.id=p.customer_id
                WHERE p.cash_session_id=? AND p.payment_method='cash'
                UNION ALL
                SELECT e.expense_date, 'مصروف', e.category, COALESCE(e.description,''),
                e.amount_da, -e.amount_da FROM expenses e WHERE e.cash_session_id=?
                UNION ALL
                SELECT sp.payment_date, 'تسديد مورد', sp.receipt_number, s.name,
                sp.amount_da, -sp.amount_da FROM supplier_payments sp
                JOIN suppliers s ON s.id=sp.supplier_id
                WHERE sp.cash_session_id=? AND sp.payment_method='cash'
                UNION ALL
                SELECT cp.payment_date, 'بيع نقدي', cp.receipt_number, cu.full_name,
                cp.amount_da, cp.amount_da FROM cash_sale_payments cp JOIN customers cu ON cu.id=cp.customer_id
                WHERE cp.cash_session_id=? AND cp.payment_method='cash'
                UNION ALL
                SELECT cr.return_date, 'استرداد نقدي', CAST(cr.id AS TEXT), cs.sale_number,
                cr.refund_amount_da, -cr.refund_amount_da FROM cash_sale_returns cr
                JOIN cash_sales cs ON cs.id=cr.sale_id
                WHERE cr.cash_session_id=? AND cr.refund_method='cash'
                ORDER BY movement_date DESC""",
                (session["id"], session["id"], session["id"], session["id"], session["id"])
            ).fetchall()
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            values = tuple(row)
            for j, value in enumerate(values):
                display = f"{value:,} دج" if j in (4, 5) else str(value)
                self.table.setItem(i, j, QTableWidgetItem(display))
