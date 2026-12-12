"""Daily cash drawer management page."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox,
    QLineEdit, QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QInputDialog,
)
from daftar_aqsat.services.cashbox import (
    CashboxService, CashboxError, blind_count_difference,
    blind_count_needs_confirmation)
from daftar_aqsat.core.permissions import can
from daftar_aqsat.services.payments import PaymentService
from daftar_aqsat.services.reversals import ReversalService
from daftar_aqsat.ui.components import confirm_summary
from daftar_aqsat.ui.reversal_dialog import ask_reversal_reason


class CashboxPage(QWidget):
    def __init__(self, database_path, actor=None, parent=None):
        super().__init__(parent); self.actor=actor
        self.cash = CashboxService(database_path, actor=actor)
        self.payments = PaymentService(database_path, actor=actor)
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
        reverse_btn = QPushButton("عكس الحركة المحددة")
        reverse_btn.clicked.connect(self.reverse_movement)
        reverse_btn.setVisible(can(actor, "reversals.create"))
        actions.addWidget(reverse_btn)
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
        if not confirm_summary(
                self, "تأكيد فتح الصندوق",
                f"رصيد الافتتاح المعدود: {self.opening.value():,} دج",
                "فتح الصندوق"):
            return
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
        description, ok = QInputDialog.getText(self, "مصروف جديد", "التفاصيل:")
        if not ok:
            return
        if not confirm_summary(
                self, "تأكيد المصروف",
                f"التصنيف: {category}\nالمبلغ: {amount:,} دج\n"
                f"التفاصيل: {description or '—'}",
                "تسجيل المصروف"):
            return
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
        # Blind count: the expected figure is deliberately NOT pre-filled
        # or shown here, so the count is the cashier's own.
        actual, ok = QInputDialog.getInt(
            self, "إغلاق الصندوق — عدّ أعمى",
            "عدّ النقود فعليًا دون النظر إلى الرصيد المتوقع، "
            "ثم أدخل المبلغ المعدود بالدينار:",
            0, 0, 2_000_000_000
        )
        if not ok:
            return
        difference = blind_count_difference(actual, summary["expected_balance_da"])
        if blind_count_needs_confirmation(
                actual, summary["expected_balance_da"]) and not confirm_summary(
                self, "⚠ فرق في الصندوق",
                f"المعدود فعليًا: {actual:,} دج\n"
                f"الرصيد النظري: {summary['expected_balance_da']:,} دج\n"
                f"الفرق: {difference:+,} دج\n\n"
                "أعد العدّ أولًا. الإغلاق مع فرق يوثّقه في سجل الإغلاقات.",
                "إغلاق رغم الفرق"):
            return
        result = self.cash.close_session(actual)
        QMessageBox.information(
            self, "نتيجة الإغلاق",
            f"الرصيد النظري: {result['expected_balance_da']:,} دج\n"
            f"الرصيد الفعلي: {result['actual_balance_da']:,} دج\n"
            f"الفرق: {result['difference_da']:,} دج"
        )
        self.refresh()

    def reverse_movement(self):
        row = self.table.currentRow()
        if row < 0 or self.table.item(row, 0) is None:
            QMessageBox.information(self, "اختيار حركة", "حدد حركة من الجدول.")
            return
        entity_type, entity_id = self.table.item(row, 0).data(
            Qt.ItemDataRole.UserRole)
        reason = ask_reversal_reason(
            self, "عكس حركة صندوق",
            f"عكس {self.table.item(row, 1).text()} "
            f"{self.table.item(row, 2).text()} "
            f"بقيمة {self.table.item(row, 4).text()}")
        if reason is None:
            return
        service = ReversalService(self.cash.database_path, actor=self.actor)
        actions = {
            "payment": service.reverse_payment,
            "expense": service.reverse_expense,
            "supplier_payment": service.reverse_supplier_payment,
            "cash_sale": service.reverse_cash_sale,
            "cash_sale_return": service.reverse_cash_sale_return,
        }
        try:
            actions[entity_type](entity_id, reason)
            self.refresh()
            QMessageBox.information(
                self, "تم العكس", "سُجّل قيد مقابل موثق في جلسة اليوم.")
        except Exception as exc:
            QMessageBox.warning(self, "تعذر العكس", str(exc))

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
                p.amount_da AS cash_effect, 'payment' AS entity_type, p.id AS entity_id FROM payments p JOIN customers cu ON cu.id=p.customer_id
                WHERE p.cash_session_id=? AND p.payment_method='cash'
                UNION ALL
                SELECT e.expense_date, 'مصروف', e.category, COALESCE(e.description,''),
                e.amount_da, -e.amount_da, 'expense', e.id FROM expenses e WHERE e.cash_session_id=?
                UNION ALL
                SELECT sp.payment_date, 'تسديد مورد', sp.receipt_number, s.name,
                sp.amount_da, -sp.amount_da, 'supplier_payment', sp.id FROM supplier_payments sp
                JOIN suppliers s ON s.id=sp.supplier_id
                WHERE sp.cash_session_id=? AND sp.payment_method='cash'
                UNION ALL
                SELECT cp.payment_date, 'بيع نقدي', cp.receipt_number, cu.full_name,
                cp.amount_da, cp.amount_da, 'cash_sale', cp.sale_id FROM cash_sale_payments cp JOIN customers cu ON cu.id=cp.customer_id
                WHERE cp.cash_session_id=? AND cp.payment_method='cash'
                UNION ALL
                SELECT cr.return_date, 'استرداد نقدي', CAST(cr.id AS TEXT), cs.sale_number,
                cr.refund_amount_da, -cr.refund_amount_da, 'cash_sale_return', cr.id FROM cash_sale_returns cr
                JOIN cash_sales cs ON cs.id=cr.sale_id
                WHERE cr.cash_session_id=? AND cr.refund_method='cash'
                ORDER BY movement_date DESC""",
                (session["id"], session["id"], session["id"], session["id"], session["id"])
            ).fetchall()
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            values = tuple(row)[:6]
            for j, value in enumerate(values):
                display = f"{value:,} دج" if j in (4, 5) else str(value)
                cell = QTableWidgetItem(display)
                cell.setData(Qt.ItemDataRole.UserRole,
                             (row["entity_type"], row["entity_id"]))
                self.table.setItem(i, j, cell)
