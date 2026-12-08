"""Polished Arabic RTL dashboard with live store metrics and charts."""
from datetime import datetime
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QFrame,
    QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QSizePolicy,
    QScrollArea,
)
from daftar_aqsat.database.connection import connect


BG = "#081426"
CARD = "#102744"
BORDER = "#1d4972"
TEXT = "#edf6ff"
MUTED = "#9bb3cc"
CYAN = "#12c8e8"
GREEN = "#16c784"
ORANGE = "#ff9f1c"
RED = "#f05252"


def money(value):
    return f"{int(value or 0):,} دج"


def make_card(title, value, accent=CYAN, hint=""):
    card = QFrame()
    card.setObjectName("dashCard")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(18, 14, 18, 14)
    layout.setSpacing(7)
    name = QLabel(title)
    name.setObjectName("dashMuted")
    number = QLabel(str(value))
    number.setObjectName("dashValue")
    number.setStyleSheet(f"color: {accent};")
    layout.addWidget(name)
    layout.addWidget(number)
    if hint:
        detail = QLabel(hint)
        detail.setObjectName("dashHint")
        layout.addWidget(detail)
    return card


class CollectionChart(QWidget):
    """Small dependency-free monthly collection bar chart."""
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
        painter.fillRect(self.rect(), QColor(CARD))
        w, h = self.width(), self.height()
        left, right, top, bottom = 48, 18, 18, 38
        chart = QRectF(left, top, max(1, w-left-right), max(1, h-top-bottom))
        painter.setPen(QPen(QColor("#294766"), 1))
        for i in range(4):
            y = chart.bottom() - i * chart.height() / 3
            painter.drawLine(int(chart.left()), int(y), int(chart.right()), int(y))
        values = self.values[-6:]
        max_value = max([v for _, v in values] + [1])
        if not values:
            painter.setPen(QColor(MUTED))
            painter.drawText(chart, Qt.AlignmentFlag.AlignCenter, "ستظهر التحصيلات هنا بعد تسجيل العمليات")
            return
        slot = chart.width() / len(values)
        for i, (label, value) in enumerate(values):
            bar_w = min(48, slot * .55)
            bar_h = chart.height() * (value / max_value)
            x = chart.left() + i * slot + (slot-bar_w)/2
            y = chart.bottom() - bar_h
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(CYAN))
            painter.drawRoundedRect(QRectF(x, y, bar_w, max(3, bar_h)), 5, 5)
            painter.setPen(QColor(TEXT))
            painter.setFont(QFont("Segoe UI", 8))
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
        painter.fillRect(self.rect(), QColor(CARD))
        total = sum(self.values)
        side = min(self.width()-24, self.height()-24, 170)
        rect = QRectF((self.width()-side)/2, (self.height()-side)/2, side, side)
        colors = [QColor(GREEN), QColor(ORANGE), QColor(RED)]
        if total:
            start = 90 * 16
            for value, color in zip(self.values, colors):
                span = round(-360 * 16 * value / total)
                painter.setPen(QPen(color, 18, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
                painter.drawArc(rect.adjusted(12,12,-12,-12), start, span)
                start += span
            pct = round(self.values[0] * 100 / total)
            painter.setPen(QColor(TEXT))
            painter.setFont(QFont("Segoe UI", 19, QFont.Weight.Bold))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{pct}%")
            painter.setFont(QFont("Segoe UI", 9))
            painter.drawText(QRectF(rect.left(), rect.center().y()+22, rect.width(), 24),
                             Qt.AlignmentFlag.AlignCenter, "مدفوعة")
        else:
            painter.setPen(QPen(QColor("#294766"), 18))
            painter.drawEllipse(rect.adjusted(12,12,-12,-12))
            painter.setPen(QColor(MUTED))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "لا توجد أقساط")


class DashboardPage(QWidget):
    def __init__(self, database_path, parent=None):
        super().__init__(parent)
        self.db = database_path
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setStyleSheet(f"""
            QWidget {{ color: {TEXT}; font-family: 'Segoe UI'; }}
            #dashCard, #dashPanel {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 13px; }}
            #dashMuted {{ color: {MUTED}; font-size: 13px; }}
            #dashValue {{ color: {TEXT}; font-size: 23px; font-weight: 700; }}
            #dashHint {{ color: {MUTED}; font-size: 11px; }}
            #dashTitle {{ color: {TEXT}; font-size: 25px; font-weight: 800; }}
            #panelTitle {{ color: {TEXT}; font-size: 16px; font-weight: 700; }}
            QPushButton {{ background: #0c789b; color: white; border: 0; border-radius: 8px; padding: 9px 15px; }}
            QPushButton:hover {{ background: #0e9fc5; }}
            QTableWidget {{ background: {CARD}; alternate-background-color: #0d2038; border: 0; gridline-color: #203b59; }}
            QHeaderView::section {{ background: #163657; color: {TEXT}; padding: 9px; border: 0; font-weight: 700; }}
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(2, 2, 2, 2)
        outer.setSpacing(12)

        header = QFrame()
        header.setObjectName("dashPanel")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 14, 20, 14)
        intro = QVBoxLayout()
        title = QLabel("لوحة القيادة")
        title.setObjectName("dashTitle")
        subtitle = QLabel("نظرة شاملة على نشاط المحل والتحصيلات والتنبيهات")
        subtitle.setObjectName("dashMuted")
        intro.addWidget(title)
        intro.addWidget(subtitle)
        header_layout.addLayout(intro)
        header_layout.addStretch(1)
        self.shop_label = QLabel("دفتر الأقساط  |  نظام تسيير المحل")
        self.shop_label.setStyleSheet(f"color: {CYAN}; font-size: 15px; font-weight: 700;")
        header_layout.addWidget(self.shop_label)
        outer.addWidget(header)

        metric_grid = QGridLayout()
        metric_grid.setSpacing(10)
        self.metric_grid = metric_grid
        outer.addLayout(metric_grid)

        middle = QGridLayout()
        middle.setSpacing(10)
        chart_panel = QFrame(); chart_panel.setObjectName("dashPanel")
        chart_layout = QVBoxLayout(chart_panel)
        chart_title = QLabel("ملخص التحصيلات الشهرية")
        chart_title.setObjectName("panelTitle")
        chart_layout.addWidget(chart_title)
        self.collection_chart = CollectionChart()
        chart_layout.addWidget(self.collection_chart)
        donut_panel = QFrame(); donut_panel.setObjectName("dashPanel")
        donut_layout = QVBoxLayout(donut_panel)
        donut_title = QLabel("حالة الأقساط")
        donut_title.setObjectName("panelTitle")
        donut_layout.addWidget(donut_title)
        self.donut = InstallmentDonut()
        donut_layout.addWidget(self.donut)
        self.legend = QLabel("● مدفوعة     ● مستحقة     ● متأخرة")
        self.legend.setStyleSheet(f"color: {MUTED}; font-size: 12px;")
        donut_layout.addWidget(self.legend)
        middle.addWidget(chart_panel, 0, 0, 1, 3)
        middle.addWidget(donut_panel, 0, 3, 1, 2)
        outer.addLayout(middle, 1)

        activity = QFrame(); activity.setObjectName("dashPanel")
        activity_layout = QVBoxLayout(activity)
        activity_title = QLabel("آخر العمليات")
        activity_title.setObjectName("panelTitle")
        activity_layout.addWidget(activity_title)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["الزبون", "العملية", "التاريخ", "المبلغ", "الحالة"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setMaximumHeight(220)
        activity_layout.addWidget(self.table)
        outer.addWidget(activity)

        footer = QHBoxLayout()
        self.status_label = QLabel("● قاعدة البيانات المحلية جاهزة")
        self.status_label.setStyleSheet(f"color: {GREEN}; font-size: 12px;")
        refresh = QPushButton("↻ تحديث المؤشرات")
        refresh.clicked.connect(self.refresh)
        footer.addWidget(self.status_label)
        footer.addStretch(1)
        footer.addWidget(refresh)
        outer.addLayout(footer)
        self.refresh()

    def refresh(self):
        try:
            with connect(self.db) as db:
                metrics = [
                    ("العقود النشطة", db.execute("SELECT COUNT(*) FROM contracts WHERE status='active'").fetchone()[0], CYAN),
                    ("تحصيلات اليوم", money(db.execute("SELECT (SELECT COALESCE(SUM(amount_da),0) FROM payments WHERE date(payment_date)=date('now','localtime')) + (SELECT COALESCE(SUM(amount_da),0) FROM cash_sale_payments WHERE date(payment_date)=date('now','localtime'))").fetchone()[0]), GREEN),
                    ("الأقساط المتأخرة", db.execute("SELECT COUNT(*) FROM installments i JOIN contracts c ON c.id=i.contract_id WHERE c.status='active' AND i.status NOT IN ('paid','waived') AND i.due_date<date('now','localtime')").fetchone()[0], RED),
                    ("عدد الزبائن", db.execute("SELECT COUNT(*) FROM customers").fetchone()[0], "#a78bfa"),
                ]
                installment_counts = db.execute("""
                    SELECT
                      SUM(CASE WHEN i.status='paid' THEN 1 ELSE 0 END),
                      SUM(CASE WHEN i.status IN ('pending','partial') AND i.due_date>=date('now','localtime') THEN 1 ELSE 0 END),
                      SUM(CASE WHEN i.status='late' OR (i.status NOT IN ('paid','waived') AND i.due_date<date('now','localtime')) THEN 1 ELSE 0 END)
                    FROM installments i JOIN contracts c ON c.id=i.contract_id
                    WHERE c.status='active'
                """).fetchone()
                monthly = db.execute("""
                    SELECT strftime('%Y-%m', payment_date) AS month,
                           SUM(amount_da) AS total
                    FROM (
                      SELECT payment_date, amount_da FROM payments
                      UNION ALL
                      SELECT payment_date, amount_da FROM cash_sale_payments
                    )
                    WHERE date(payment_date)>=date('now','start of month','-5 months')
                    GROUP BY strftime('%Y-%m', payment_date)
                    ORDER BY month
                """).fetchall()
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
                shop = db.execute("SELECT setting_value FROM app_settings WHERE setting_key='shop_name'").fetchone()
            self.shop_label.setText((shop[0] if shop and shop[0] else "دفتر الأقساط") + "  |  نظام تسيير المحل")
            while self.metric_grid.count():
                item = self.metric_grid.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            for col, (label, value, accent) in enumerate(metrics):
                self.metric_grid.addWidget(make_card(label, value, accent), 0, col)
            self.donut.set_values(*(int(x or 0) for x in installment_counts))
            month_names = {"01":"جانفي","02":"فيفري","03":"مارس","04":"أفريل","05":"ماي","06":"جوان","07":"جويلية","08":"أوت","09":"سبتمبر","10":"أكتوبر","11":"نوفمبر","12":"ديسمبر"}
            chart_values = [(month_names.get(row["month"][-2:], row["month"]), int(row["total"] or 0)) for row in monthly]
            self.collection_chart.set_values(chart_values)
            self.table.setRowCount(len(recent))
            for row_index, row in enumerate(recent):
                values = [row["customer"], row["operation"], row["operation_date"], money(row["amount"]), row["status"]]
                for col, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.table.setItem(row_index, col, item)
            self.status_label.setText("● قاعدة البيانات المحلية متصلة — آخر تحديث: " + datetime.now().strftime("%H:%M"))
        except Exception as exc:
            self.status_label.setText("تعذر تحديث المؤشرات: " + str(exc))
            self.status_label.setStyleSheet(f"color: {RED}; font-size: 12px;")
