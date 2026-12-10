"""Entry point for the Arabic RTL Windows desktop application."""
from pathlib import Path
import sys

from platformdirs import user_data_dir
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton,
    QStackedWidget, QVBoxLayout, QWidget, QDialog, QFormLayout, QLineEdit,
    QDialogButtonBox, QMessageBox, QButtonGroup,
)

from daftar_aqsat.database.connection import initialize_database
from daftar_aqsat.ui.customers_page import CustomersPage
from daftar_aqsat.ui.products_page import ProductsPage
from daftar_aqsat.ui.contracts_page import ContractsPage
from daftar_aqsat.ui.cashbox_page import CashboxPage
from daftar_aqsat.ui.suppliers_page import SuppliersPage
from daftar_aqsat.ui.settings_page import SettingsPage
from daftar_aqsat.ui.reports_page import ReportsPage
from daftar_aqsat.ui.warranties_page import WarrantiesPage
from daftar_aqsat.ui.users_page import UsersPage
from daftar_aqsat.services.users import UserService
from daftar_aqsat.ui.dashboard_page import DashboardPage
from daftar_aqsat.ui.payments_page import PaymentsPage
from daftar_aqsat.ui.sales_page import SalesPage


APP_NAME = "دفتر الأقساط"
APP_VENDOR = "Houari"
BASE_DIR = Path(__file__).resolve().parent


class MainWindow(QMainWindow):
    def __init__(self, database_path: Path, current_user: dict):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 800)
        self.setMinimumSize(980, 640)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.database_path = database_path
        self.current_user = current_user
        self._build_ui()

    def _build_ui(self):
        root = QWidget()
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(245)
        side_layout = QVBoxLayout(sidebar)
        brand = QLabel("دفتر الأقساط")
        brand.setObjectName("brand")
        side_layout.addWidget(brand)
        tagline = QLabel("نظام تسيير المحل")
        tagline.setObjectName("sideTagline")
        side_layout.addWidget(tagline)
        user_label = QLabel("●  " + self.current_user["username"])
        user_label.setObjectName("sideUser")
        side_layout.addWidget(user_label)
        side_layout.addSpacing(18)
        nav_group = QButtonGroup(self)
        nav_group.setExclusive(True)

        self.pages = QStackedWidget()
        allowed_pages = {
            "owner": set(range(12)),
            "manager": set(range(10)) | {11},
            "cashier": {0, 1, 2, 3, 4, 6, 7, 11},
            "viewer": {0, 7},
        }.get(self.current_user["role"], {0, 7})
        sections = [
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
        for index, (title, subtitle) in enumerate(sections):
            button = QPushButton(title)
            button.setObjectName("navButton")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setCheckable(True)
            button.setVisible(index in allowed_pages)
            button.clicked.connect(lambda checked=False, i=index: self.pages.setCurrentIndex(i))
            nav_group.addButton(button, index)
            if index == 0:
                button.setChecked(True)
            side_layout.addWidget(button)

            if index == 0:
                self.pages.addWidget(DashboardPage(self.database_path))
                continue
            if index == 1:
                self.pages.addWidget(CustomersPage(self.database_path))
                continue
            if index == 2:
                self.pages.addWidget(ProductsPage(self.database_path))
                continue
            if index == 3:
                self.pages.addWidget(ContractsPage(self.database_path))
                continue
            if index == 4:
                self.pages.addWidget(PaymentsPage(self.database_path))
                continue
            if index == 5:
                self.pages.addWidget(SuppliersPage(self.database_path))
                continue
            if index == 6:
                self.pages.addWidget(CashboxPage(self.database_path))
                continue
            if index == 7:
                self.pages.addWidget(ReportsPage(self.database_path))
                continue
            if index == 8:
                self.pages.addWidget(SettingsPage(self.database_path))
                continue
            if index == 9:
                self.pages.addWidget(WarrantiesPage(self.database_path))
                continue
            if index == 10:
                self.pages.addWidget(UsersPage(self.database_path, self.current_user))
                continue
            if index == 11:
                self.pages.addWidget(SalesPage(self.database_path))
                continue

            page = QWidget()
            page_layout = QVBoxLayout(page)
            heading = QLabel(title)
            heading.setObjectName("pageTitle")
            description = QLabel(subtitle)
            description.setObjectName("muted")
            page_layout.addWidget(heading)
            page_layout.addWidget(description)
            page_layout.addSpacing(24)



            page_layout.addStretch(1)
            self.pages.addWidget(page)

        side_layout.addStretch(1)
        version = QLabel("الإصدار المحلي  •  Windows")
        version.setObjectName("sideVersion")
        side_layout.addWidget(version)
        content = QFrame()
        content.setObjectName("content")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(28, 26, 28, 26)
        content_layout.addWidget(self.pages)

        root_layout.addWidget(sidebar)
        root_layout.addWidget(content, 1)
        self.setCentralWidget(root)

        self.setStyleSheet("""
            QMainWindow { background: #081426; color: #edf6ff; }
            #sidebar { background: #0d2038; border-left: 1px solid #1d4972; padding: 16px; }
            #brand { color: #42d9f2; font-size: 26px; font-weight: 900; padding: 10px 6px 2px 6px; }
            #sideTagline { color: #f3c96b; font-size: 13px; padding: 0 8px; }
            #sideUser { color: #9bb3cc; font-size: 12px; padding: 10px 8px; }
            #sideVersion { color: #718ba8; font-size: 11px; padding: 8px; }
            #content { background: #081426; }
            #navButton {
                color: #d7e7f7; background: transparent; border: 1px solid transparent;
                border-radius: 9px; padding: 12px 10px; text-align: right;
                font-size: 13px; font-weight: 600;
            }
            #navButton:hover { background: #173452; color: #55e4f4; }
            #navButton:checked { background: #087fa5; color: white; border: 1px solid #18c5e5; }
            #pageTitle { font-size: 27px; font-weight: 700; color: #f2f6fc; }
            #muted { color: #93a6bd; font-size: 14px; }
            #metricCard {
                background: #142238; border: 1px solid #263b56;
                border-radius: 12px; padding: 12px; min-height: 58px;
            }
        """)


class AccountDialog(QDialog):
    def __init__(self, first_run=False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("إنشاء حساب المالك" if first_run else "تسجيل الدخول")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        form = QFormLayout(self)
        self.username = QLineEdit()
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


def main():
    data_dir = Path(user_data_dir(APP_NAME, APP_VENDOR))
    database_path = data_dir / "daftar_al_aqsat.sqlite3"
    schema_path = BASE_DIR / "database" / "schema.sql"
    initialize_database(database_path, schema_path)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    users = UserService(database_path)
    first_run = users.count() == 0
    dialog = AccountDialog(first_run)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return 0
    username, password, confirmation = dialog.values()
    if first_run:
        if password != confirmation:
            QMessageBox.warning(None, "كلمة المرور", "كلمتا المرور غير متطابقتين.")
            return 1
        try:
            user_id = users.create(username, password, "owner")
            current_user = {"id": user_id, "username": username, "role": "owner", "active": 1}
        except Exception as exc:
            QMessageBox.critical(None, "تعذر إنشاء الحساب", str(exc))
            return 1
    else:
        current_user = users.authenticate(username, password)
        if current_user is None:
            QMessageBox.warning(None, "تسجيل الدخول", "اسم المستخدم أو كلمة المرور غير صحيحة.")
            return 1
    users.set_current_actor(current_user["id"])
    users.audit(current_user["id"], "login", "user", current_user["id"], "تسجيل دخول ناجح")
    window = MainWindow(database_path, current_user)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
