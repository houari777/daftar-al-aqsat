"""Import smoke tests for the Qt screens in headless CI."""
def test_core_ui_modules_import():
    from daftar_aqsat.ui.customers_page import CustomersPage
    from daftar_aqsat.ui.customer_profile import CustomerProfileDialog
    from daftar_aqsat.ui.products_page import ProductsPage
    from daftar_aqsat.ui.contracts_page import ContractsPage

    assert all((CustomersPage, CustomerProfileDialog, ProductsPage, ContractsPage))
