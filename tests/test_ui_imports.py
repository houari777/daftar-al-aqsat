"""Import smoke tests for the Qt screens in headless CI."""
def test_core_ui_modules_import():
    from daftar_aqsat.ui.customers_page import CustomersPage
    from daftar_aqsat.ui.customer_profile import CustomerProfileDialog
    from daftar_aqsat.ui.products_page import ProductsPage
    from daftar_aqsat.ui.contracts_page import ContractsPage
    from daftar_aqsat.ui.cashbox_page import CashboxPage
    from daftar_aqsat.ui.suppliers_page import SuppliersPage
    from daftar_aqsat.ui.settings_page import SettingsPage
    from daftar_aqsat.ui.reports_page import ReportsPage
    from daftar_aqsat.ui.warranties_page import WarrantiesPage
    from daftar_aqsat.ui.users_page import UsersPage
    from daftar_aqsat.ui.dashboard_page import DashboardPage
    from daftar_aqsat.ui.payments_page import PaymentsPage
    from daftar_aqsat.ui.sales_page import SalesPage
    from daftar_aqsat.ui.operations_dialogs import (
        ExchangeDialog, MaintenanceCreateDialog, MaintenancePartDialog,
        MaintenanceUpdateDialog, PrepayDialog, PurchaseReturnDialog,
        RescheduleDialog, StockCountDialog,
    )
    from daftar_aqsat.ui.dashboard_page import CollectionChart, InstallmentDonut
    from daftar_aqsat.ui.theme import apply_theme, build_stylesheet
    from daftar_aqsat.ui.components import KpiCard, PageHeader, StatusBadge
    from daftar_aqsat.main import MainWindow, AccountDialog

    assert all((CustomersPage, CustomerProfileDialog, ProductsPage, ContractsPage,
                CashboxPage, SuppliersPage, SettingsPage, ReportsPage, WarrantiesPage,
                UsersPage, DashboardPage, PaymentsPage, SalesPage, MainWindow, AccountDialog,
                ExchangeDialog, MaintenanceCreateDialog, MaintenancePartDialog,
                MaintenanceUpdateDialog, PrepayDialog, PurchaseReturnDialog,
                RescheduleDialog, StockCountDialog, CollectionChart,
                InstallmentDonut,
                apply_theme, build_stylesheet, KpiCard, PageHeader, StatusBadge))
