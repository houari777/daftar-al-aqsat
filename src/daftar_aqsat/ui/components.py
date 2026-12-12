"""Shared Mizan UI components used across pages.

Pages keep their own logic; these helpers only standardise how titles,
indicator cards, status badges, tables and action buttons look, so every
screen wears the same design system.
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QGraphicsDropShadowEffect, QHBoxLayout,
    QComboBox, QLabel, QMessageBox, QPushButton, QTableWidget,
    QVBoxLayout, QWidget,
)


def add_card_shadow(widget, blur=24, y_offset=6):
    """One soft shadow for cards/panels (never on the sidebar)."""
    shadow = QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(blur)
    shadow.setOffset(0, y_offset)
    shadow.setColor(QColor(16, 42, 36, 28))
    widget.setGraphicsEffect(shadow)
    return widget


class PageHeader(QWidget):
    """Page title + one-line subtitle, optionally with an action widget."""

    def __init__(self, title, subtitle="", action=None, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        texts.addWidget(heading)
        if subtitle:
            sub = QLabel(subtitle)
            sub.setObjectName("muted")
            sub.setWordWrap(True)
            texts.addWidget(sub)
        layout.addLayout(texts)
        layout.addStretch(1)
        if action is not None:
            layout.addWidget(action)


class KpiCard(QFrame):
    """Indicator card; ``hero=True`` renders the teal gradient hero card."""

    def __init__(self, title, value, hint="", accent="primary", hero=False,
                 parent=None):
        super().__init__(parent)
        self.setObjectName("heroCard" if hero else "kpiCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(6)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("heroLabel" if hero else "kpiLabel")
        self.value_label = QLabel(str(value))
        self.value_label.setObjectName("heroValue" if hero else "kpiValue")
        if not hero:
            self.value_label.setProperty("accent", accent)
        self.hint_label = QLabel(hint)
        self.hint_label.setObjectName("heroHint" if hero else "kpiHint")
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.title_label)
        layout.addWidget(self.value_label)
        if hint:
            layout.addWidget(self.hint_label)
        layout.addStretch(1)
        add_card_shadow(self)

    def set_value(self, value, hint=None):
        self.value_label.setText(str(value))
        if hint is not None:
            self.hint_label.setText(hint)


# Status wording -> Mizan tone.  Meaning is never carried by colour alone:
# the badge always shows the status text itself.
_TONE_WORDS = (
    ("danger", ("متأخر", "منته", "مرفوض", "خطر", "late", "overdue", "expired")),
    ("warning", ("جزئي", "مستحق", "قريب", "انتظار", "partial", "pending", "due")),
    ("success", ("مدفوع", "مكتمل", "سليم", "نشط", "مفعل", "paid", "active", "done")),
    ("info", ("جديد", "معلوم", "new", "info")),
)


def status_tone(text):
    lowered = str(text or "").strip().lower()
    for tone, words in _TONE_WORDS:
        if any(word in lowered for word in words):
            return tone
    return "neutral"


class StatusBadge(QLabel):
    def __init__(self, text, tone=None, parent=None):
        super().__init__(str(text), parent)
        self.setObjectName("statusBadge")
        self.setProperty("tone", tone or status_tone(text))
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)


class EmptyState(QFrame):
    def __init__(self, title, hint="", parent=None):
        super().__init__(parent)
        self.setObjectName("emptyState")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(4)
        heading = QLabel(title)
        heading.setObjectName("emptyTitle")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(heading)
        if hint:
            detail = QLabel(hint)
            detail.setObjectName("emptyHint")
            detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
            detail.setWordWrap(True)
            layout.addWidget(detail)


def primary_button(text):
    button = QPushButton(text)
    button.setObjectName("primaryButton")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


def danger_button(text):
    button = QPushButton(text)
    button.setObjectName("dangerButton")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


def style_table(table):
    """Uniform Mizan table behaviour without touching page logic.

    Tables are read-only unless a page explicitly marks one editable
    (sale/purchase line editors), so a display grid never looks like it
    saved an edit it silently discarded.
    """
    if not table.property("editableTable"):
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setWordWrap(False)
    header = table.horizontalHeader()
    header.setHighlightSections(False)
    header.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(44)
    return table


# Button wording that marks the main action of a page.  Classification only
# sets an object name for the shared stylesheet; behaviour is untouched.
_PRIMARY_WORDS = ("＋", "جديد", "جديدة", "إضافة", "حفظ", "فتح الصندوق",
                  "تسجيل تحصيل", "إنشاء نسخة", "بيع جديد", "عقد جديد")
_DANGER_WORDS = ("حذف",)
_GHOST_WORDS = ("تحديث",)


def polish_page(page):
    """Apply shared table/button styling to an existing page in place."""
    for table in page.findChildren(QTableWidget):
        style_table(table)
    for button in page.findChildren(QPushButton):
        if button.objectName() in ("navButton", "primaryButton", "dangerButton"):
            continue
        text = button.text().strip()
        if any(word in text for word in _DANGER_WORDS):
            button.setObjectName("dangerButton")
        elif any(word in text for word in _PRIMARY_WORDS):
            button.setObjectName("primaryButton")
        elif any(word in text for word in _GHOST_WORDS):
            button.setObjectName("ghostButton")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
    layout = page.layout()
    if layout is not None:
        layout.setSpacing(14)
    return page


class PaginationBar(QWidget):
    """Previous/next controls with an explicit range label.

    Replaces silent ``LIMIT 500`` truncation: the user always sees how
    many records exist and which slice is on screen.
    """

    page_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._page = 1
        self._page_count = 1
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.info = QLabel()
        self.info.setObjectName("paginationInfo")
        self.previous = QPushButton("السابق")
        self.previous.setObjectName("ghostButton")
        self.next = QPushButton("التالي")
        self.next.setObjectName("ghostButton")
        self.previous.clicked.connect(
            lambda: self.page_changed.emit(self._page - 1))
        self.next.clicked.connect(
            lambda: self.page_changed.emit(self._page + 1))
        layout.addWidget(self.info)
        layout.addStretch(1)
        layout.addWidget(self.previous)
        layout.addWidget(self.next)
        self.set_page(None)

    def set_page(self, page) -> None:
        if page is None or page.total == 0:
            self._page = 1
            self._page_count = 1
            self.info.setText("لا توجد نتائج")
        else:
            self._page = page.page
            self._page_count = page.page_count
            self.info.setText(
                f"عرض {page.first_index:,}–{page.last_index:,} "
                f"من {page.total:,} — صفحة {page.page:,} "
                f"من {page.page_count:,}")
        self.previous.setEnabled(self._page > 1)
        self.next.setEnabled(self._page < self._page_count)
        self.setVisible(page is not None and page.total > 0)


def confirm_summary(parent, title, summary, confirm_text="تأكيد") -> bool:
    """Summary confirmation before a sensitive operation."""
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(summary)
    box.setIcon(QMessageBox.Icon.Question)
    yes = box.addButton(confirm_text, QMessageBox.ButtonRole.AcceptRole)
    box.addButton("إلغاء", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(yes)
    box.exec()
    return box.clickedButton() is yes


class SearchableComboBox(QComboBox):
    """Editable combo that reloads its options from a search loader.

    ``loader(query)`` returns ``(label, data)`` pairs (typically the
    first page of a service search), so dropdowns over customers or
    products are no longer silently capped at an arbitrary list size:
    typing narrows the query against the database instead.
    """

    def __init__(self, loader=None, placeholder="", parent=None):
        super().__init__(parent)
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QCompleter

        self._loader = loader
        self.setEditable(True)
        self.setInsertPolicy(self.InsertPolicy.NoInsert)
        self.setMaxVisibleItems(14)
        if placeholder:
            self.lineEdit().setPlaceholderText(placeholder)
        completer = QCompleter(self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setModel(self.model())
        self.setCompleter(completer)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._reload_from_text)
        if loader is not None:
            self.lineEdit().textEdited.connect(
                lambda _text: self._timer.start())
            self.load("")

    def load(self, query=""):
        if self._loader is None:
            return
        selected = self.currentData()
        items = list(self._loader(query))
        self.blockSignals(True)
        try:
            self.clear()
            for label, data in items:
                self.addItem(str(label), data)
            index = self.findData(selected) if selected is not None else -1
            self.setCurrentIndex(index if index >= 0 else (0 if items else -1))
        finally:
            self.blockSignals(False)

    def _reload_from_text(self):
        text = self.lineEdit().text().strip()
        if text and text == self.currentText().strip():
            return
        self.load(text)
        self.showPopup()
