"""Entry point for the Arabic RTL Windows desktop application."""
from pathlib import Path
import sys

from platformdirs import user_data_dir
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QListWidget,
    QMainWindow, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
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


APP_NAME = "دفتر الأقساط"
APP_VENDOR = "Houari"
BASE_DIR = Path(__file__).resolve().parent


class MainWindow(QMainWindow):
    def __init__(self, database_path: Path):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 800)
        self.setMinimumSize(980, 640)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.database_path = database_path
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
        side_layout.addWidget(QLabel("نظام تسيير المحل"))
        side_layout.addSpacing(18)

        self.pages = QStackedWidget()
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
        ]
        for index, (title, subtitle) in enumerate(sections):
            button = QPushButton(title)
            button.setObjectName("navButton")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda checked=False, i=index: self.pages.setCurrentIndex(i))
            side_layout.addWidget(button)

            if index == 1:
                self.pages.addWidget(CustomersPage(self.database_path))
                continue
            if index == 2:
                self.pages.addWidget(ProductsPage(self.database_path))
                continue
            if index == 3:
                self.pages.addWidget(ContractsPage(self.database_path))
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

            page = QWidget()
            page_layout = QVBoxLayout(page)
            heading = QLabel(title)
            heading.setObjectName("pageTitle")
            description = QLabel(subtitle)
            description.setObjectName("muted")
            page_layout.addWidget(heading)
            page_layout.addWidget(description)
            page_layout.addSpacing(24)

            if index == 0:
                for metric in (
                    "إجمالي العقود النشطة: —",
                    "التحصيلات اليوم: — دج",
                    "الأقساط المتأخرة: —",
                    "قيمة المخزون: — دج",
                ):
                    card = QFrame()
                    card.setObjectName("metricCard")
                    card_layout = QVBoxLayout(card)
                    card_layout.addWidget(QLabel(metric))
                    page_layout.addWidget(card)
            else:
                note = QLabel("سيتم ربط هذه الشاشة بقاعدة البيانات في المرحلة التالية.")
                note.setObjectName("muted")
                page_layout.addWidget(note)

            page_layout.addStretch(1)
            self.pages.addWidget(page)

        side_layout.addStretch(1)
        side_layout.addWidget(QLabel("إصدار التطوير الأولي"))
        content = QFrame()
        content.setObjectName("content")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(28, 26, 28, 26)
        content_layout.addWidget(self.pages)

        root_layout.addWidget(sidebar)
        root_layout.addWidget(content, 1)
        self.setCentralWidget(root)

        self.setStyleSheet("""
            QMainWindow { background: #0b1220; color: #e5edf8; }
            #sidebar { background: #111c2e; padding: 18px; }
            #brand { color: #58e1c1; font-size: 25px; font-weight: 800; padding: 8px; }
            #content { background: #0b1220; }
            #navButton {
                color: #d7e2f1; background: transparent; border: 0;
                border-radius: 8px; padding: 12px; text-align: right;
                font-size: 14px;
            }
            #navButton:hover { background: #20314a; color: #58e1c1; }
            #pageTitle { font-size: 27px; font-weight: 700; color: #f2f6fc; }
            #muted { color: #93a6bd; font-size: 14px; }
            #metricCard {
                background: #142238; border: 1px solid #263b56;
                border-radius: 12px; padding: 12px; min-height: 58px;
            }
        """)


def main():
    data_dir = Path(user_data_dir(APP_NAME, APP_VENDOR))
    database_path = data_dir / "daftar_al_aqsat.sqlite3"
    schema_path = BASE_DIR / "database" / "schema.sql"
    initialize_database(database_path, schema_path)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    window = MainWindow(database_path)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
