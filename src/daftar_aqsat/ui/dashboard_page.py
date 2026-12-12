"""Arabic RTL dashboard in the Mizan design system, with live metrics."""
from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QFrame,
    QTableWidget, QTableWidgetItem, QHeaderView, QSizePolicy,
    QScrollArea, QComboBox, QToolTip,
)
from daftar_aqsat.core.local_time import local_now, local_today
from daftar_aqsat.database.connection import connect
from daftar_aqsat.services.dashboard import DashboardService, SERIES_LABELS_AR
from daftar_aqsat.ui.components import (
    EmptyState, KpiCard, PageHeader, StatusBadge, add_card_shadow,
    primary_button, style_table,
)
from daftar_aqsat.ui.theme import TOKENS


def money(value):
    return f"{int(value or 0):,} دج"


class CollectionChart(QWidget):
    """Interactive monthly bar chart (Mizan colours, no dependencies).

    Hovering a bar shows its exact value in a tooltip and above the bar;
    clicking (or arrow keys) selects it and emits ``bar_selected`` so the
    page can pin the value in text.  Negative months (net refunds /
    reversals) draw below the zero line instead of breaking the scale.
    """

    bar_selected = Signal(dict)

    def __init__(self, values=None, parent=None):
        super().__init__(parent)
        self.items = []
        self.kind_label = "التحصيلات"
        self.hover_index = None
        self.selected_index = None
        self.setMinimumHeight(220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if values:
            self.set_values(values)

    # -- data ----------------------------------------------------------
    def set_values(self, values):
        """Backwards-compatible [(label, value)] input."""
        self.set_series(
            [{"key": label, "label": label, "label_with_year": label,
              "value_da": int(value)} for label, value in values])

    def set_series(self, items, kind_label="التحصيلات"):
        self.items = list(items)
        self.kind_label = kind_label
        self.hover_index = None
        self.selected_index = len(self.items) - 1 if self.items else None
        self.update()

    @property
    def values(self):
        return [(item["label"], item["value_da"]) for item in self.items]

    def selected_item(self):
        if self.selected_index is None or not self.items:
            return None
        return self.items[self.selected_index]

    # -- geometry --------------------------------------------------------
    def _chart_rect(self):
        left, right, top, bottom = 48, 18, 26, 38
        return QRectF(left, top, max(1, self.width() - left - right),
                      max(1, self.height() - top - bottom))

    def _scale(self):
        values = [item["value_da"] for item in self.items] or [0]
        return min(0, min(values)), max(1, max(values))

    def _bar_rects(self):
        chart = self._chart_rect()
        low, high = self._scale()
        span = high - low
        zero_y = chart.bottom() - chart.height() * (0 - low) / span
        rects = []
        if not self.items:
            return chart, zero_y, rects
        slot = chart.width() / len(self.items)
        for index, item in enumerate(self.items):
            bar_w = min(48, slot * .55)
            x = chart.left() + index * slot + (slot - bar_w) / 2
            value_y = chart.bottom() - chart.height() * \
                (item["value_da"] - low) / span
            top_y = min(zero_y, value_y)
            height = max(3, abs(zero_y - value_y))
            rects.append(QRectF(x, top_y, bar_w, height))
        return chart, zero_y, rects

    def _index_at(self, pos):
        chart, _zero_y, rects = self._bar_rects()
        if not rects or not chart.contains(pos):
            return None
        slot = chart.width() / len(rects)
        index = int((pos.x() - chart.left()) // slot)
        return index if 0 <= index < len(rects) else None

    def _tooltip_text(self, item):
        return (f"{self.kind_label} — {item['label_with_year']}: "
                f"{money(item['value_da'])}")

    # -- interaction -----------------------------------------------------
    def mouseMoveEvent(self, event):
        index = self._index_at(event.position())
        if index != self.hover_index:
            self.hover_index = index
            self.update()
        if index is not None:
            QToolTip.showText(event.globalPosition().toPoint(),
                              self._tooltip_text(self.items[index]), self)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            QToolTip.hideText()
            self.unsetCursor()

    def leaveEvent(self, event):
        self.hover_index = None
        QToolTip.hideText()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        index = self._index_at(event.position())
        if index is not None:
            self.select(index)
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if self.items and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            # RTL: Left moves to the next (newer) month visually.
            step = 1 if event.key() == Qt.Key.Key_Left else -1
            current = self.selected_index or 0
            self.select(max(0, min(len(self.items) - 1, current + step)))
            event.accept()
            return
        super().keyPressEvent(event)

    def select(self, index):
        if 0 <= index < len(self.items):
            self.selected_index = index
            self.update()
            self.bar_selected.emit(dict(self.items[index]))

    # -- painting ----------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        chart, zero_y, rects = self._bar_rects()
        low, high = self._scale()
        painter.setPen(QPen(QColor(TOKENS["line"]), 1))
        for i in range(4):
            y = chart.bottom() - i * chart.height() / 3
            painter.drawLine(int(chart.left()), int(y),
                             int(chart.right()), int(y))
        if not self.items:
            painter.setPen(QColor(TOKENS["ink_2"]))
            painter.setFont(QFont("Segoe UI", 11))
            painter.drawText(chart, Qt.AlignmentFlag.AlignCenter,
                             "ستظهر العمليات هنا بعد تسجيلها")
            return
        # Zero line (matters when a month nets negative).
        painter.setPen(QPen(QColor(TOKENS["ink_2"]), 1))
        painter.drawLine(int(chart.left()), int(zero_y),
                         int(chart.right()), int(zero_y))
        slot = chart.width() / len(self.items)
        for index, (item, rect) in enumerate(zip(self.items, rects)):
            active = index in (self.hover_index, self.selected_index)
            color = (TOKENS["gold"] if index == len(self.items) - 1
                     else TOKENS["primary"])
            if item["value_da"] < 0:
                color = TOKENS["danger"]
            painter.setPen(QPen(QColor(TOKENS["ink"]), 2)
                           if active else Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(rect, 6, 6)
            painter.setPen(QColor(TOKENS["ink_2"]))
            painter.setFont(QFont("Segoe UI", 9))
            painter.drawText(
                QRectF(chart.left() + index * slot, chart.bottom() + 7,
                       slot, 24),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                item["label"])
            if active:
                painter.setPen(QColor(TOKENS["ink"]))
                painter.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                label_y = rect.top() - 24 if item["value_da"] >= 0 \
                    else rect.bottom() + 2
                painter.drawText(
                    QRectF(chart.left() + index * slot - slot / 2,
                           max(0, label_y), slot * 2, 22),
                    Qt.AlignmentFlag.AlignHCenter, money(item["value_da"]))


class InstallmentDonut(QWidget):
    """Installment-status donut with hover tooltip per segment."""

    segment_selected = Signal(str, int)

    LABELS = ("مدفوعة", "مستحقة", "متأخرة")

    def __init__(self, paid=0, pending=0, late=0, parent=None):
        super().__init__(parent)
        self.values = (paid, pending, late)
        self.hover_index = None
        self.setMinimumSize(210, 210)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)

    def set_values(self, paid, pending, late):
        self.values = (paid, pending, late)
        self.hover_index = None
        self.update()

    def _geometry(self):
        side = min(self.width() - 24, self.height() - 24, 170)
        rect = QRectF((self.width() - side) / 2,
                      (self.height() - side) / 2, side, side)
        return rect.adjusted(12, 12, -12, -12)

    def _index_at(self, pos):
        import math
        total = sum(self.values)
        if not total:
            return None
        rect = self._geometry()
        dx = pos.x() - rect.center().x()
        dy = pos.y() - rect.center().y()
        distance = math.hypot(dx, dy)
        radius = rect.width() / 2
        if not radius - 16 <= distance <= radius + 16:
            return None
        # Angle clockwise from 12 o'clock, matching paint order.
        angle = (math.degrees(math.atan2(dx, -dy)) + 360) % 360
        start = 0.0
        for index, value in enumerate(self.values):
            span = 360 * value / total
            if start <= angle < start + span:
                return index
            start += span
        return None

    def mouseMoveEvent(self, event):
        index = self._index_at(event.position())
        if index != self.hover_index:
            self.hover_index = index
            self.update()
        if index is not None:
            total = sum(self.values)
            pct = round(self.values[index] * 100 / total) if total else 0
            QToolTip.showText(
                event.globalPosition().toPoint(),
                f"{self.LABELS[index]}: {self.values[index]:,} قسطًا ({pct}%)",
                self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, event):
        self.hover_index = None
        QToolTip.hideText()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        index = self._index_at(event.position())
        if index is not None:
            self.segment_selected.emit(self.LABELS[index], self.values[index])
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        total = sum(self.values)
        rect = self._geometry()
        colors = [QColor(TOKENS["success"]), QColor(TOKENS["gold"]),
                  QColor(TOKENS["danger"])]
        if total:
            start = 90 * 16
            for index, (value, color) in enumerate(zip(self.values, colors)):
                span = round(-360 * 16 * value / total)
                width = 24 if index == self.hover_index else 18
                painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.FlatCap))
                painter.drawArc(rect, start, span)
                start += span
            if self.hover_index is not None:
                index = self.hover_index
                pct = round(self.values[index] * 100 / total)
                center_text = f"{self.values[index]:,}"
                sub_text = f"{self.LABELS[index]} ({pct}%)"
            else:
                center_text = f"{round(self.values[0] * 100 / total)}%"
                sub_text = "مدفوعة"
            painter.setPen(QColor(TOKENS["ink"]))
            painter.setFont(QFont("Segoe UI", 19, QFont.Weight.Bold))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, center_text)
            painter.setPen(QColor(TOKENS["ink_2"]))
            painter.setFont(QFont("Segoe UI", 9))
            painter.drawText(QRectF(rect.left(), rect.center().y() + 22,
                                    rect.width(), 24),
                             Qt.AlignmentFlag.AlignCenter, sub_text)
        else:
            painter.setPen(QPen(QColor(TOKENS["line"]), 18))
            painter.drawEllipse(rect)
            painter.setPen(QColor(TOKENS["ink_2"]))
            painter.setFont(QFont("Segoe UI", 11))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter,
                             "لا توجد أقساط")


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
        chart_panel, chart_layout = _panel("الرسم الشهري")
        chart_controls = QHBoxLayout()
        self.chart_kind = QComboBox()
        self.chart_kind.addItem("التحصيلات", "collections")
        self.chart_kind.addItem("صافي المبيعات", "sales")
        self.chart_period = QComboBox()
        for label, months in (("آخر 3 أشهر", 3), ("آخر 6 أشهر", 6),
                              ("آخر 12 شهرًا", 12)):
            self.chart_period.addItem(label, months)
        self.chart_period.setCurrentIndex(1)
        self.chart_kind.currentIndexChanged.connect(
            lambda *_: self.refresh_chart())
        self.chart_period.currentIndexChanged.connect(
            lambda *_: self.refresh_chart())
        chart_controls.addWidget(QLabel("النوع:"))
        chart_controls.addWidget(self.chart_kind)
        chart_controls.addWidget(QLabel("الفترة:"))
        chart_controls.addWidget(self.chart_period)
        chart_controls.addStretch(1)
        chart_layout.addLayout(chart_controls)
        self.collection_chart = CollectionChart()
        self.collection_chart.bar_selected.connect(self._chart_bar_selected)
        chart_layout.addWidget(self.collection_chart)
        self.chart_value_label = QLabel(
            "مرّر أو انقر على عمود لعرض قيمته الدقيقة.")
        self.chart_value_label.setObjectName("muted")
        chart_layout.addWidget(self.chart_value_label)
        donut_panel, donut_layout = _panel("حالة الأقساط")
        self.donut = InstallmentDonut()
        self.donut.segment_selected.connect(self._donut_segment_selected)
        donut_layout.addWidget(self.donut)
        self.donut_value_label = QLabel("مرّر على الدائرة لعرض كل حالة.")
        self.donut_value_label.setObjectName("muted")
        self.donut_value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        donut_layout.addWidget(self.donut_value_label)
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
            self.refresh_chart()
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

    # -- interactive chart ---------------------------------------------
    def refresh_chart(self):
        """Reload only the bar series for the chosen kind/period."""
        kind = self.chart_kind.currentData() or "collections"
        months = self.chart_period.currentData() or 6
        try:
            items = DashboardService(
                self.db, actor=self.actor).monthly_series(kind, months)
        except Exception as exc:
            self.chart_value_label.setText(f"تعذر تحميل الرسم: {exc}")
            return
        self.collection_chart.set_series(items, SERIES_LABELS_AR[kind])
        selected = self.collection_chart.selected_item()
        if selected is not None:
            self._chart_bar_selected(selected)

    def _chart_bar_selected(self, item):
        kind = self.chart_kind.currentData() or "collections"
        self.chart_value_label.setText(
            f"{SERIES_LABELS_AR[kind]} — {item['label_with_year']}: "
            f"{money(item['value_da'])}")

    def _donut_segment_selected(self, label, count):
        total = sum(self.donut.values)
        pct = round(count * 100 / total) if total else 0
        self.donut_value_label.setText(f"{label}: {count:,} قسطًا ({pct}%)")
