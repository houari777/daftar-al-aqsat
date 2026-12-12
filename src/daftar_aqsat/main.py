"""Entry point for the Arabic RTL Windows desktop application."""
from pathlib import Path
import sys

from platformdirs import user_data_dir
from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QPushButton, QStackedWidget,
    QVBoxLayout, QWidget, QDialog, QFormLayout,
    QDialogButtonBox, QMessageBox, QButtonGroup,
)

from daftar_aqsat import __version__
from daftar_aqsat.core.local_time import local_today
from daftar_aqsat.core.permissions import Actor, ROLE_LABELS, can
from daftar_aqsat.database.connection import initialize_database
from daftar_aqsat.single_instance import SingleInstanceLock
from daftar_aqsat.ui.components import add_card_shadow, polish_page
from daftar_aqsat.ui.customers_page import CustomersPage
from daftar_aqsat.ui.products_page import ProductsPage
from daftar_aqsat.ui.contracts_page import ContractsPage
from daftar_aqsat.ui.cashbox_page import CashboxPage
from daftar_aqsat.ui.suppliers_page import SuppliersPage
from daftar_aqsat.ui.settings_page import SettingsPage
from daftar_aqsat.ui.reports_page import ReportsPage
from daftar_aqsat.ui.warranties_page import WarrantiesPage
from daftar_aqsat.ui.users_page import UsersPage
from daftar_aqsat.services.settings import SettingsService
from daftar_aqsat.services.users import AccountLockedError, UserService
from daftar_aqsat.ui.dashboard_page import DashboardPage
from daftar_aqsat.ui.payments_page import PaymentsPage
from daftar_aqsat.ui.sales_page import SalesPage
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.payments import PaymentService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.contracts import ContractService
from daftar_aqsat.ui.icons import PAGE_ICONS, make_icon
from daftar_aqsat.ui.theme import TOKENS, apply_theme


APP_NAME = "دفتر الأقساط"
APP_VENDOR = "Houari"
BASE_DIR = Path(__file__).resolve().parent

# (title, subtitle) per page index; indices are also the permission keys.
SECTIONS = [
    ("لوحة القيادة", "نظرة عامة على نشاط المحل والتحصيلات والتنبيهات"),
    ("الزبائن والملفات", "إدارة بيانات الزبائن والوثائق الشخصية"),
    ("المنتجات والمخزون", "إدارة السلع والكميات وحركات المخزون"),
    ("عقود التقسيط", "إنشاء العقود وجدولة الأقساط"),
    ("التحصيلات", "تسجيل الدفعات وطباعة وصولات القبض"),
    ("الموردون والمشتريات", "متابعة الموردين وفواتير الشراء"),
    ("الصندوق والمصاريف", "فتح الصندوق وإغلاقه ومتابعة المصاريف"),
    ("التقارير", "تقارير النشاط والتصدير والطباعة"),
    ("الإعدادات والنسخ الاحتياطي", "إعدادات التطبيق وحماية البيانات"),
    ("الضمان وخدمة ما بعد البيع", "متابعة ضمان السلع ومطالبات الصيانة"),
    ("المستخدمون والصلاحيات", "إدارة حسابات الموظفين وسجل التدقيق"),
    ("نقطة البيع والمرتجعات", "البيع النقدي وإرجاع السلع واسترداد المبالغ"),
]

# Sidebar groups in display order; page indices stay as in SECTIONS.
NAV_GROUPS = [
    ("اليومية", [0, 4, 11, 6]),
    ("الزبائن والعقود", [1, 3]),
    ("المخزون والتوريد", [2, 5, 9]),
    ("الإدارة", [7, 10, 8]),
]


class MainWindow(QMainWindow):
    logout_requested = Signal()
    closed = Signal()

    def __init__(self, database_path: Path, current_user: dict):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 800)
        self.setMinimumSize(980, 640)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.database_path = database_path
        self.current_user = current_user
        self.actor = Actor.from_user(current_user)
        self._logging_out = False
        self._locked = False
        self._sidebar_collapsed = False
        self._dark = QSettings("Houari", APP_NAME).value(
            "dark_mode", False, type=bool)
        apply_theme(self, dark=self._dark)
        self._build_ui()
        self._setup_idle_lock()

    def _page_factories(self):
        db = self.database_path
        return [
            lambda: DashboardPage(db, actor=self.actor),
            lambda: CustomersPage(db, actor=self.actor),
            lambda: ProductsPage(db, actor=self.actor),
            lambda: ContractsPage(db, actor=self.actor),
            lambda: PaymentsPage(db, actor=self.actor),
            lambda: SuppliersPage(db, actor=self.actor),
            lambda: CashboxPage(db, actor=self.actor),
            lambda: ReportsPage(db, actor=self.actor),
            lambda: SettingsPage(db, actor=self.actor),
            lambda: WarrantiesPage(db, actor=self.actor),
            lambda: UsersPage(db, self.current_user),
            lambda: SalesPage(db, actor=self.actor),
        ]

    def _build_ui(self):
        root = QWidget()
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # Only construct pages this role may open: several pages load
        # permission-gated data in their constructors, so building every
        # page for every role raised PermissionDenied for e.g. a cashier
        # (suppliers) or a viewer (sales).  Disallowed indices keep an
        # empty placeholder so navigation indices stay stable.
        self._allowed_pages = {
            "owner": set(range(12)),
            "manager": {0, 1, 2, 3, 4, 5, 6, 7, 9, 11},
            "cashier": {0, 1, 2, 3, 4, 6, 11},
            "viewer": {0, 2, 3, 4, 7, 9},
        }.get(self.current_user["role"], {0})
        self.pages = QStackedWidget()
        for index, factory in enumerate(self._page_factories()):
            if index in self._allowed_pages:
                self.pages.addWidget(polish_page(factory()))
            else:
                self.pages.addWidget(QWidget())
        settings_page = self.pages.widget(8)
        if isinstance(settings_page, SettingsPage):
            settings_page.restored.connect(self.logout)

        sidebar = self._build_sidebar()
        self.sidebar = sidebar

        content = QFrame()
        content.setObjectName("content")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(24, 20, 24, 20)
        content_layout.setSpacing(16)
        content_layout.addWidget(self._build_topbar())
        content_layout.addWidget(self.pages, 1)

        root_layout.addWidget(sidebar)
        root_layout.addWidget(content, 1)
        self.setCentralWidget(root)
        QShortcut(QKeySequence("Ctrl+K"), self,
                  activated=self._open_global_search)
        self._show_page(0)

    def _build_sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(252)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(16, 20, 16, 16)
        side_layout.setSpacing(4)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(12)
        mark = QLabel("د")
        mark.setObjectName("brandMark")
        brand_texts = QVBoxLayout()
        brand_texts.setSpacing(0)
        brand = QLabel("دفتر الأقساط")
        brand.setObjectName("brand")
        tagline = QLabel("نظام تسيير المحل")
        tagline.setObjectName("sideTagline")
        brand_texts.addWidget(brand)
        brand_texts.addWidget(tagline)
        brand_row.addWidget(mark)
        brand_row.addLayout(brand_texts)
        brand_row.addStretch(1)
        self._brand_texts = [brand, tagline]
        self._sidebar_toggle = QPushButton("‹")
        self._sidebar_toggle.setObjectName("sidebarToggle")
        self._sidebar_toggle.setToolTip("طيّ الشريط الجانبي")
        self._sidebar_toggle.clicked.connect(self._toggle_sidebar)
        brand_row.addWidget(self._sidebar_toggle)
        side_layout.addLayout(brand_row)
        side_layout.addSpacing(14)
        divider = QFrame()
        divider.setObjectName("brandDivider")
        side_layout.addWidget(divider)

        # Navigation mirrors the service-layer permission matrix; the
        # services still enforce it if a screen is reached anyway.
        allowed_pages = self._allowed_pages

        nav_group = QButtonGroup(self)
        nav_group.setExclusive(True)
        self.nav_buttons = {}
        self._nav_group_labels = []
        for group_title, indices in NAV_GROUPS:
            visible = [i for i in indices if i in allowed_pages]
            if not visible:
                continue
            group_label = QLabel(group_title)
            group_label.setObjectName("navGroupLabel")
            self._nav_group_labels.append(group_label)
            side_layout.addWidget(group_label)
            for index in visible:
                button = QPushButton(SECTIONS[index][0])
                button.setObjectName("navButton")
                button.setIcon(make_icon(PAGE_ICONS[index]))
                button.setToolTip(SECTIONS[index][0])
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.setCheckable(True)
                button.clicked.connect(
                    lambda checked=False, i=index: self._show_page(i))
                nav_group.addButton(button, index)
                self.nav_buttons[index] = button
                side_layout.addWidget(button)
        if 0 in self.nav_buttons:
            self.nav_buttons[0].setChecked(True)

        side_layout.addStretch(1)
        search_btn = QPushButton("بحث شامل  Ctrl+K")
        search_btn.setObjectName("navButton")
        search_btn.setIcon(make_icon("search"))
        search_btn.setToolTip("بحث شامل (Ctrl+K)")
        search_btn.clicked.connect(self._open_global_search)
        self._search_button = search_btn
        side_layout.addWidget(search_btn)
        change_pw = QPushButton("تغيير كلمة المرور")
        change_pw.setObjectName("navButton")
        change_pw.clicked.connect(self.change_password)
        side_layout.addWidget(change_pw)
        self._change_pw_button = change_pw
        logout_btn = QPushButton("تسجيل الخروج")
        logout_btn.setObjectName("navButton")
        logout_btn.clicked.connect(self.logout)
        side_layout.addWidget(logout_btn)
        self._logout_button = logout_btn
        self._user_card = self._build_user_card()
        side_layout.addWidget(self._user_card)
        version = QLabel(f"الإصدار {__version__}  •  Windows")
        version.setObjectName("sideVersion")
        version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._version_label = version
        side_layout.addWidget(version)
        return sidebar

    def _build_user_card(self):
        card = QFrame()
        card.setObjectName("userCard")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)
        username = str(self.current_user.get("username") or "؟")
        avatar = QLabel(username[:1].upper())
        avatar.setObjectName("userAvatar")
        texts = QVBoxLayout()
        texts.setSpacing(0)
        name = QLabel(username)
        name.setObjectName("sideUser")
        role = QLabel(ROLE_LABELS.get(self.current_user.get("role"), "مستخدم"))
        role.setObjectName("sideRole")
        texts.addWidget(name)
        texts.addWidget(role)
        layout.addWidget(avatar)
        layout.addLayout(texts)
        layout.addStretch(1)
        return card

    def _build_topbar(self):
        topbar = QFrame()
        topbar.setObjectName("topbar")
        layout = QHBoxLayout(topbar)
        layout.setContentsMargins(20, 12, 20, 12)
        layout.setSpacing(12)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        self.topbar_title = QLabel(SECTIONS[0][0])
        self.topbar_title.setObjectName("topbarTitle")
        self.topbar_subtitle = QLabel(SECTIONS[0][1])
        self.topbar_subtitle.setObjectName("topbarSub")
        texts.addWidget(self.topbar_title)
        texts.addWidget(self.topbar_subtitle)
        layout.addLayout(texts)
        layout.addStretch(1)
        self._dark_button = QPushButton("☾ داكن" if not self._dark else "☀ فاتح")
        self._dark_button.setObjectName("iconButton")
        self._dark_button.setToolTip("تبديل الوضع الداكن")
        self._dark_button.clicked.connect(self._toggle_dark)
        layout.addWidget(self._dark_button)
        status = QLabel("● قاعدة محلية")
        status.setObjectName("statusChip")
        layout.addWidget(status)
        today = QLabel(local_today().strftime("%Y-%m-%d"))
        today.setObjectName("dateChip")
        layout.addWidget(today)
        add_card_shadow(topbar, blur=18, y_offset=4)
        return topbar

    # -- navigation / shell extras ------------------------------------
    def _toggle_dark(self):
        self._dark = not self._dark
        QSettings("Houari", APP_NAME).setValue("dark_mode", self._dark)
        apply_theme(self, dark=self._dark)
        self._dark_button.setText("☀ فاتح" if self._dark else "☾ داكن")

    def _toggle_sidebar(self):
        self._sidebar_collapsed = not self._sidebar_collapsed
        collapsed = self._sidebar_collapsed
        self.sidebar.setFixedWidth(76 if collapsed else 252)
        for label in self._brand_texts + self._nav_group_labels:
            label.setVisible(not collapsed)
        self._user_card.setVisible(not collapsed)
        self._version_label.setVisible(not collapsed)
        for index, button in self.nav_buttons.items():
            button.setText("" if collapsed else self._nav_label(index))
        self._search_button.setText("" if collapsed else "بحث شامل  Ctrl+K")
        self._change_pw_button.setText("" if collapsed else "تغيير كلمة المرور")
        self._logout_button.setText("" if collapsed else "تسجيل الخروج")
        self._sidebar_toggle.setText("›" if collapsed else "‹")
        self._sidebar_toggle.setToolTip(
            "توسيع الشريط الجانبي" if collapsed else "طيّ الشريط الجانبي")

    def _nav_label(self, index):
        label = SECTIONS[index][0]
        if index == 4:
            try:
                overdue = PaymentService(
                    self.database_path, actor=self.actor).overdue_count()
            except Exception:
                overdue = 0
            if overdue:
                label = f"{label}  ({overdue:,})"
        return label

    def _refresh_overdue_badge(self):
        button = self.nav_buttons.get(4)
        if button is not None and not self._sidebar_collapsed:
            button.setText(self._nav_label(4))

    def _open_global_search(self):
        dialog = GlobalSearchDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            index = dialog.selected_page()
            if index is not None and index in self._allowed_pages:
                self._show_page(index)

    # -- session safety ------------------------------------------------
    def _setup_idle_lock(self):
        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.timeout.connect(self._lock_session)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._restart_idle_timer()

    def _restart_idle_timer(self):
        minutes = SettingsService(
            self.database_path, actor=self.actor).idle_lock_minutes()
        if minutes > 0 and not self._locked:
            self._idle_timer.start(minutes * 60 * 1000)
        else:
            self._idle_timer.stop()

    def eventFilter(self, watched, event):
        if event.type() in (
                QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress,
                QEvent.Type.Wheel, QEvent.Type.TouchBegin):
            if not self._locked:
                self._restart_idle_timer()
        return super().eventFilter(watched, event)

    def _lock_session(self):
        if self._locked or self._logging_out:
            return
        self._locked = True
        users = UserService(self.database_path, actor=self.actor)
        users.audit(self.current_user["id"], "session_locked", "user",
                    self.current_user["id"], "قفل تلقائي عند الخمول")
        users.clear_current_actor()
        self.hide()
        try:
            while True:
                dialog = AccountDialog(
                    first_run=False, parent=None,
                    preset_username=self.current_user["username"],
                    locked=True)
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    self.logout()
                    return
                _username, password, _confirm = dialog.values()
                try:
                    user = users.authenticate(
                        self.current_user["username"], password)
                except AccountLockedError as exc:
                    QMessageBox.warning(self, "الحساب مقفل", str(exc))
                    continue
                if user is not None and user["id"] == self.current_user["id"]:
                    users.set_current_actor(user["id"])
                    users.audit(user["id"], "session_unlocked", "user",
                                user["id"], "فك قفل الجلسة")
                    break
                QMessageBox.warning(
                    self, "القفل", "كلمة المرور غير صحيحة.")
        finally:
            self._locked = False
        self.show()
        self._restart_idle_timer()

    def logout(self):
        if self._logging_out:
            return
        self._logging_out = True
        users = UserService(self.database_path, actor=self.actor)
        try:
            users.audit(self.current_user["id"], "logout", "user",
                        self.current_user["id"], "تسجيل خروج")
        except Exception:
            pass
        try:
            users.clear_current_actor()
        except Exception:
            pass
        self.logout_requested.emit()
        self.close()

    def change_password(self):
        dialog = ChangePasswordDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        current, new, confirm = dialog.values()
        if new != confirm:
            QMessageBox.warning(self, "كلمة المرور",
                                "كلمتا المرور الجديدتان غير متطابقتين.")
            return
        try:
            UserService(self.database_path, actor=self.actor).change_password(
                self.current_user["id"], current, new)
            QMessageBox.information(self, "تم", "تم تغيير كلمة المرور.")
        except Exception as exc:
            QMessageBox.warning(self, "تعذر التغيير", str(exc))

    def closeEvent(self, event):
        if not self._logging_out:
            users = UserService(self.database_path, actor=self.actor)
            try:
                users.audit(self.current_user["id"], "logout", "user",
                            self.current_user["id"],
                            "إغلاق التطبيق وتسجيل الخروج")
                users.clear_current_actor()
            except Exception:
                pass
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        super().closeEvent(event)
        self.closed.emit()


    def _show_page(self, index):
        self.pages.setCurrentIndex(index)
        # Always reload the visible page: no stale figures after work
        # done on another screen.
        page = self.pages.widget(index)
        for method in ("refresh_all", "refresh", "refresh_finance"):
            refresh = getattr(page, method, None)
            if callable(refresh):
                try:
                    refresh()
                except Exception:
                    pass
                break
        self._refresh_overdue_badge()
        title, subtitle = SECTIONS[index]
        self.topbar_title.setText(title)
        self.topbar_subtitle.setText(subtitle)
        button = self.nav_buttons.get(index)
        if button is not None and not button.isChecked():
            button.setChecked(True)


class GlobalSearchDialog(QDialog):
    """Ctrl+K: jump to a page, or find a customer/product/contract."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("بحث شامل")
        self.setMinimumWidth(560)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        layout = QVBoxLayout(self)
        self.query = QLineEdit()
        self.query.setPlaceholderText(
            "ابحث عن صفحة أو زبون أو منتج أو رقم عقد...")
        self.results = QListWidget()
        layout.addWidget(self.query)
        layout.addWidget(self.results)
        self.query.textChanged.connect(self._search)
        self.results.itemDoubleClicked.connect(lambda _item: self.accept())
        self.query.returnPressed.connect(self._accept_first)
        self._search("")
        self.query.setFocus()

    def _add(self, label, page_index):
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, page_index)
        self.results.addItem(item)

    def _search(self, text):
        query = text.strip()
        self.results.clear()
        allowed = self.window._allowed_pages
        for index in sorted(allowed):
            if not query or query in SECTIONS[index][0]:
                self._add(f"صفحة: {SECTIONS[index][0]}", index)
        if len(query) >= 2:
            db, actor = self.window.database_path, self.window.actor
            try:
                if 1 in allowed:
                    for c in CustomerService(db, actor=actor).list(
                            query, limit=8):
                        self._add(
                            f"زبون: {c.full_name} — {c.customer_code}", 1)
                if 2 in allowed:
                    for p in ProductService(db, actor=actor).list(
                            query, limit=8):
                        self._add(f"منتج: {p['name']} — متوفر "
                                  f"{p['quantity_on_hand']:,}", 2)
                if 3 in allowed:
                    for c in ContractService(db, actor=actor).list(
                            query, limit=8):
                        self._add(
                            f"عقد: {c['contract_number']} — {c['full_name']}", 3)
            except Exception:
                pass
        if self.results.count():
            self.results.setCurrentRow(0)

    def _accept_first(self):
        if self.results.currentItem() is not None:
            self.accept()

    def selected_page(self):
        item = self.results.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None


class AccountDialog(QDialog):
    def __init__(self, first_run=False, parent=None, preset_username=None, locked=False):
        super().__init__(parent)
        self.setWindowTitle("إنشاء حساب المالك" if first_run else "تسجيل الدخول")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumWidth(420)
        form = QFormLayout(self)
        form.setContentsMargins(28, 24, 28, 24)
        form.setSpacing(14)
        heading = QLabel("دفتر الأقساط")
        heading.setObjectName("pageTitle")
        form.addRow(heading)
        hint = QLabel("أنشئ حساب المالك للبدء" if first_run
                      else "الجلسة مقفلة عند الخمول — أدخل كلمة المرور للمتابعة"
                      if locked else
                      "سجّل الدخول للمتابعة إلى نظام تسيير المحل")
        hint.setObjectName("muted")
        form.addRow(hint)
        self.username = QLineEdit(preset_username or "")
        if preset_username:
            self.username.setReadOnly(True)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm = QLineEdit()
        self.confirm.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("اسم المستخدم", self.username)
        form.addRow("كلمة المرور", self.password)
        if first_run:
            form.addRow("تأكيد كلمة المرور", self.confirm)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.first_run = first_run

    def values(self):
        return self.username.text().strip(), self.password.text(), self.confirm.text()


class ChangePasswordDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("تغيير كلمة المرور")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumWidth(420)
        form = QFormLayout(self)
        form.setContentsMargins(28, 24, 28, 24)
        form.setSpacing(14)
        self.current = QLineEdit()
        self.new = QLineEdit()
        self.confirm = QLineEdit()
        for field in (self.current, self.new, self.confirm):
            field.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("كلمة المرور الحالية", self.current)
        form.addRow("كلمة المرور الجديدة (10 أحرف على الأقل)", self.new)
        form.addRow("تأكيد الجديدة", self.confirm)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return self.current.text(), self.new.text(), self.confirm.text()


class SessionController(QObject):
    """Login -> window -> logout/restore -> login again, in one exec loop."""

    def __init__(self, app, database_path):
        super().__init__()
        self.app = app
        self.database_path = database_path
        self.window = None

    def start(self):
        QTimer.singleShot(0, self.login)

    def login(self):
        users = UserService(self.database_path)
        first_run = users.count() == 0
        while True:
            dialog = AccountDialog(first_run)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                self.app.quit()
                return
            username, password, confirmation = dialog.values()
            if first_run:
                if password != confirmation:
                    QMessageBox.warning(None, "كلمة المرور",
                                        "كلمتا المرور غير متطابقتين.")
                    continue
                try:
                    user_id = users.create(username, password, "owner")
                except Exception as exc:
                    QMessageBox.critical(None, "تعذر إنشاء الحساب", str(exc))
                    continue
                current_user = {"id": user_id, "username": username,
                                "role": "owner", "active": 1}
            else:
                try:
                    current_user = users.authenticate(username, password)
                except AccountLockedError as exc:
                    QMessageBox.warning(None, "الحساب مقفل", str(exc))
                    continue
                if current_user is None:
                    QMessageBox.warning(
                        None, "تسجيل الدخول",
                        "اسم المستخدم أو كلمة المرور غير صحيحة.")
                    continue
            break
        users.set_current_actor(current_user["id"])
        users.audit(current_user["id"], "login", "user",
                    current_user["id"], "تسجيل دخول ناجح")
        self.window = MainWindow(self.database_path, current_user)
        self.window.logout_requested.connect(self._on_logout)
        self.window.closed.connect(self._on_closed)
        self.window.show()

    def _on_logout(self):
        self.window = None
        QTimer.singleShot(0, self.login)

    def _on_closed(self):
        if self.window is not None and not self.window._logging_out:
            self.app.quit()


def main():
    # Shop data lives in the per-user app-data directory, never in the
    # install folder or the PyInstaller temp dir, so upgrades and
    # uninstalling the program cannot touch the database/documents.
    data_dir = Path(user_data_dir(APP_NAME, APP_VENDOR))
    for folder in (data_dir, data_dir / "documents",
                   data_dir / "backups"):
        folder.mkdir(parents=True, exist_ok=True)
    database_path = data_dir / "daftar_al_aqsat.sqlite3"
    schema_path = BASE_DIR / "database" / "schema.sql"

    app = QApplication(sys.argv)
    # One running copy only: a second copy writing to the same database is
    # how cash sessions and stock counts get corrupted.
    instance_lock = SingleInstanceLock(data_dir)
    if not instance_lock.acquire():
        QMessageBox.warning(
            None, "التطبيق مفتوح بالفعل",
            "دفتر الأقساط يعمل الآن في نافذة أخرى على هذا الجهاز.\n"
            "أغلق النسخة المفتوحة أولاً، ثم حاول من جديد.")
        return 1
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(APP_VENDOR)
    icon_path = BASE_DIR / "ui" / "assets" / "app.png"
    if icon_path.is_file():
        from PySide6.QtGui import QIcon
        app.setWindowIcon(QIcon(str(icon_path)))
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)
    # Create/migrate the database and clear any stale audit identity
    # before anyone signs in.
    initialize_database(database_path, schema_path)
    controller = SessionController(app, database_path)
    controller.start()
    try:
        return app.exec()
    finally:
        instance_lock.release()

if __name__ == "__main__":
    raise SystemExit(main())
