"""Arabic RTL dashboard in the Mizan design system, with live metrics."""
from datetime import date
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QFrame,
    QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QSizePolicy,
    QScrollArea,
)
from daftar_aqsat.core.local_time import local_now, local_today
from daftar_aqsat.database.connection import connect
from daftar_aqsat.ui.components import (
    EmptyState, KpiCard, PageHeader, StatusBadge, add_card_shadow,
    primary_button, style_table,
)
from daftar_aqsat.ui.theme import TOKENS


def money(value):
    return f"{int(value or 0):,} دج"


class CollectionChart(QWidget):
    """Small dependency-free monthly collection bar chart (Mizan colours)."""
    def __init__(self, values=None, parent=None):
        super().__init__(parent)
        self.values = values or []
        self.setMinimumHeight(220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_values(self, values):
        self.values = values
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        left, right, top, bottom = 48, 18, 18, 38
        chart = QRectF(left, top, max(1, w-left-right), max(1, h-top-bottom))
        painter.setPen(QPen(QColor(TOKENS["line"]), 1))
        for i in range(4):
            y = chart.bottom() - i * chart.height() / 3
            painter.drawLine(int(chart.left()), int(y), int(chart.right()), int(y))
        values = self.values[-6:]
        max_value = max([v for _, v in values] + [1])
        if not values:
            painter.setPen(QColor(TOKENS["ink_2"]))
            painter.setFont(QFont("Segoe UI", 11))
            painter.drawText(chart, Qt.AlignmentFlag.AlignCenter,
                             "ستظهر التحصيلات هنا بعد تسجيل العمليات")
            return
        slot = chart.width() / len(values)
        for i, (label, value) in enumerate(values):
            bar_w = min(48, slot * .55)
            bar_h = chart.height() * (value / max_value)
            x = chart.left() + i * slot + (slot-bar_w)/2
            y = chart.bottom() - bar_h
            painter.setPen(Qt.PenStyle.NoPen)
            # Latest month in gold, the rest in identity teal (as the mockup).
            painter.setBrush(QColor(
                TOKENS["gold"] if i == len(values) - 1 else TOKENS["primary"]))
            painter.drawRoundedRect(QRectF(x, y, bar_w, max(3, bar_h)), 6, 6)
            painter.setPen(QColor(TOKENS["ink_2"]))
            painter.setFont(QFont("Segoe UI", 9))
            painter.drawText(QRectF(x-slot*.25, chart.bottom()+7, slot*1.5, 24),
                             Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, label)


class InstallmentDonut(QWidget):
    def __init__(self, paid=0, pending=0, late=0, parent=None):
        super().__init__(parent)
        self.values = (paid, pending, late)
        self.setMinimumSize(210, 210)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_values(self, paid, pending, late):
        self.values = (paid, pending, late)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        total = sum(self.values)
        side = min(self.width()-24, self.height()-24, 170)
        rect = QRectF((self.width()-side)/2, (self.height()-side)/2, side, side)
        colors = [QColor(TOKENS["success"]), QColor(TOKENS["gold"]),
                  QColor(TOKENS["danger"])]
        if total:
            start = 90 * 16
            for value, color in zip(self.values, colors):
                span = round(-360 * 16 * value / total)
                painter.setPen(QPen(color, 18, Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.FlatCap))
                painter.drawArc(rect.adjusted(12, 12, -12, -12), start, span)
                start += span
            pct = round(self.values[0] * 100 / total)
            painter.setPen(QColor(TOKENS["ink"]))
            painter.setFont(QFont("Segoe UI", 19, QFont.Weight.Bold))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{pct}%")
            painter.setPen(QColor(TOKENS["ink_2"]))
            painter.setFont(QFont("Segoe UI", 9))
            painter.drawText(QRectF(rect.left(), rect.center().y()+22,
                                    rect.width(), 24),
                             Qt.AlignmentFlag.AlignCenter, "مدفوعة")
        else:
            painter.setPen(QPen(QColor(TOKENS["line"]), 18))
            painter.drawEllipse(rect.adjusted(12, 12, -12, -12))
            painter.setPen(QColor(TOKENS["ink_2"]))
            painter.setFont(QFont("Segoe UI", 11))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "لا توجد أقساط")


def _panel(title):
    panel = QFrame()
    panel.setObjectName("panel")
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(20, 16, 20, 16)
    layout.setSpacing(12)
    heading = QLabel(title)
    heading.setObjectName("panelTitle")
    layout.addWidget(heading)
    add_card_shadow(panel)
    return panel, layout


class DashboardPage(QWidget):
    def __init__(self, database_path, actor=None, parent=None):
        super().__init__(parent)
        self.actor = actor
        self.db = database_path
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        outer = QVBoxLayout(body)
        outer.setContentsMargins(2, 2, 2, 2)
        outer.setSpacing(16)
        scroll.setWidget(body)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)

        refresh = primary_button("↻ تحديث المؤشرات")
        refresh.clicked.connect(self.refresh)
        self.shop_label = QLabel("دفتر الأقساط  |  نظام تسيير المحل")
        self.shop_label.setObjectName("muted")
        header_actions = QHBoxLayout()
        header_actions.setSpacing(12)
        header_actions.addWidget(self.shop_label)
        header_actions.addWidget(refresh)
        actions_widget = QWidget()
        actions_widget.setLayout(header_actions)
        outer.addWidget(PageHeader(
            "أهلًا بك، يومك منظم من أول نظرة",
            "نظرة شاملة على نشاط المحل والتحصيلات والتنبيهات",
            action=actions_widget,
        ))

        self.metric_grid = QGridLayout()
        self.metric_grid.setSpacing(16)
        outer.addLayout(self.metric_grid)

        middle = QGridLayout()
        middle.setSpacing(16)
        chart_panel, chart_layout = _panel("ملخص التحصيلات الشهرية")
        self.collection_chart = CollectionChart()
        chart_layout.addWidget(self.collection_chart)
        donut_panel, donut_layout = _panel("حالة الأقساط")
        self.donut = InstallmentDonut()
        donut_layout.addWidget(self.donut)
        legend = QLabel(
            f'<span style="color:{TOKENS["success"]}">●</span> مدفوعة'
            f'&nbsp;&nbsp;&nbsp;<span style="color:{TOKENS["gold_strong"]}">●</span> مستحقة'
            f'&nbsp;&nbsp;&nbsp;<span style="color:{TOKENS["danger"]}">●</span> متأخرة'
        )
        legend.setObjectName("muted")
        legend.setAlignment(Qt.AlignmentFlag.AlignCenter)
        donut_layout.addWidget(legend)
        middle.addWidget(chart_panel, 0, 0, 1, 3)
        middle.addWidget(donut_panel, 0, 3, 1, 2)
        outer.addLayout(middle, 1)

        activity, activity_layout = _panel("آخر العمليات")
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["الزبون", "العملية", "التاريخ", "المبلغ", "الحالة"])
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows)
        self.table.setMaximumHeight(260)
        style_table(self.table)
        activity_layout.addWidget(self.table)
        self.empty_state = EmptyState(
            "لا عمليات بعد", "ستظهر آخر التحصيلات والمبيعات هنا فور تسجيلها.")
        self.empty_state.setVisible(False)
        activity_layout.addWidget(self.empty_state)
        outer.addWidget(activity)

        self.status_label = QLabel("● قاعدة البيانات المحلية جاهزة")
        self.status_label.setObjectName("alertSuccess")
        outer.addWidget(self.status_label)
        self.refresh()

    def refresh(self):
        try:
            today = local_today().isoformat()
            month_start = local_today().replace(day=1)
            # First day of the month five months ago, in Algiers time.
            y, m = month_start.year, month_start.month - 5
            while m <= 0:
                m += 12
                y -= 1
            window_start = date(y, m, 1).isoformat()
            with connect(self.db) as db:
                active_contracts = db.execute(
                    "SELECT COUNT(*) FROM contracts WHERE status='active'"
                ).fetchone()[0]
                today_collections = db.execute(
                    "SELECT (SELECT COALESCE(SUM(amount_da),0) FROM payments "
                    "WHERE date(payment_date)=?) + "
                    "(SELECT COALESCE(SUM(amount_da),0) FROM cash_sale_payments "
                    "WHERE date(payment_date)=?)", (today, today)
                ).fetchone()[0]
                late_count = db.execute(
                    "SELECT COUNT(*) FROM installments i "
                    "JOIN contracts c ON c.id=i.contract_id "
                    "WHERE c.status='active' AND i.status NOT IN ('paid','waived') "
                    "AND i.due_date<?", (today,)
                ).fetchone()[0]
                customers_count = db.execute(
                    "SELECT COUNT(*) FROM customers").fetchone()[0]
                installment_counts = db.execute("""
                    SELECT
                      SUM(CASE WHEN i.status='paid' THEN 1 ELSE 0 END),
                      SUM(CASE WHEN i.status IN ('pending','partial') AND i.due_date>=? THEN 1 ELSE 0 END),
                      SUM(CASE WHEN i.status='late' OR (i.status NOT IN ('paid','waived') AND i.due_date<?) THEN 1 ELSE 0 END)
                    FROM installments i JOIN contracts c ON c.id=i.contract_id
                    WHERE c.status='active'
                """, (today, today)).fetchone()
                monthly = db.execute("""
                    SELECT strftime('%Y-%m', payment_date) AS month,
                           SUM(amount_da) AS total
                    FROM (
                      SELECT payment_date, amount_da FROM payments
                      UNION ALL
                      SELECT payment_date, amount_da FROM cash_sale_payments
                    )
                    WHERE date(payment_date)>=?
                    GROUP BY strftime('%Y-%m', payment_date)
                    ORDER BY month
                """, (window_start,)).fetchall()
                recent = db.execute("""
                    SELECT customer, operation, operation_date, amount, status FROM (
                      SELECT c.full_name AS customer, 'تحصيل قسط' AS operation,
                             p.payment_date AS operation_date, p.amount_da AS amount,
                             'مكتملة' AS status
                      FROM payments p JOIN customers c ON c.id=p.customer_id
                      UNION ALL
                      SELECT c.full_name, 'بيع نقدي', p.payment_date, p.amount_da, 'مكتملة'
                      FROM cash_sale_payments p JOIN customers c ON c.id=p.customer_id
                    ) ORDER BY operation_date DESC LIMIT 8
                """).fetchall()
                shop = db.execute(
                    "SELECT setting_value FROM app_settings "
                    "WHERE setting_key='shop_name'").fetchone()
            self.shop_label.setText(
                (shop[0] if shop and shop[0] else "دفتر الأقساط")
                + "  |  نظام تسيير المحل")
            cards = [
                KpiCard("تحصيلات اليوم", money(today_collections),
                        "أقساط ومبيعات نقدية مسجلة اليوم", hero=True),
                KpiCard("العقود النشطة", active_contracts,
                        "عقود تقسيط قيد التسديد", accent="primary"),
                KpiCard("الأقساط المتأخرة", late_count,
                        "تحتاج متابعة مع الزبائن" if late_count
                        else "لا متأخرات — كل شيء على ما يرام",
                        accent="danger" if late_count else "success"),
                KpiCard("عدد الزبائن", customers_count,
                        "زبون مسجل في الدفتر", accent="gold"),
            ]
            while self.metric_grid.count():
                item = self.metric_grid.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            for col, card in enumerate(cards):
                self.metric_grid.addWidget(card, 0, col)
            self.donut.set_values(*(int(x or 0) for x in installment_counts))
            month_names = {"01": "جانفي", "02": "فيفري", "03": "مارس",
                           "04": "أفريل", "05": "ماي", "06": "جوان",
                           "07": "جويلية", "08": "أوت", "09": "سبتمبر",
                           "10": "أكتوبر", "11": "نوفمبر", "12": "ديسمبر"}
            chart_values = [
                (month_names.get(row["month"][-2:], row["month"]),
                 int(row["total"] or 0)) for row in monthly]
            self.collection_chart.set_values(chart_values)
            self.table.setRowCount(len(recent))
            self.table.setVisible(bool(recent))
            self.empty_state.setVisible(not recent)
            for row_index, row in enumerate(recent):
                values = [row["customer"], row["operation"],
                          row["operation_date"], money(row["amount"])]
                for col, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.table.setItem(row_index, col, item)
                self.table.setCellWidget(
                    row_index, 4, StatusBadge(row["status"]))
            self.status_label.setObjectName("alertSuccess")
            self.status_label.setText(
                "● قاعدة البيانات المحلية متصلة — آخر تحديث: "
                + local_now().strftime("%H:%M"))
            self.status_label.style().unpolish(self.status_label)
            self.status_label.style().polish(self.status_label)
        except Exception as exc:
            self.status_label.setObjectName("alertDanger")
            self.status_label.setText("تعذر تحديث المؤشرات: " + str(exc))
            self.status_label.style().unpolish(self.status_label)
            self.status_label.style().polish(self.status_label)
