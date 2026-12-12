from pathlib import Path

import pytest
from openpyxl import load_workbook

from daftar_aqsat.database.connection import connect, initialize_database
from daftar_aqsat.services.cashbox import CashboxService
from daftar_aqsat.services.contracts import ContractService
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.excel_safety import safe_excel_row, safe_excel_value
from daftar_aqsat.services.finance import FinanceService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.reports import ReportService


def make_db(tmp_path):
    db = tmp_path / "excel.sqlite3"
    schema = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db, schema)
    return db


@pytest.mark.parametrize(
    "value",
    [
        "=2+2",
        "+2+2",
        "-2+2",
        "@SUM(A1:A2)",
        "|calc",
        "%2+2",
        " =2+2",
        "\t+2+2",
        "\r-2+2",
        "\r\n@SUM(A1:A2)",
        " \t\r\n=HYPERLINK(\"https://example.invalid\")",
    ],
)
def test_safe_excel_value_escapes_formula_like_text(value):
    assert safe_excel_value(value) == "'" + value


@pytest.mark.parametrize(
    "value",
    ["زبون عادي", "a=b", "", " ", None, 0, -5000, 12.5],
)
def test_safe_excel_value_leaves_safe_values_unchanged(value):
    assert safe_excel_value(value) == value


def test_safe_excel_row_escapes_only_text_cells():
    assert safe_excel_row(["=2+2", -5000, "ملاحظة"]) == ["'=2+2", -5000, "ملاحظة"]


def test_inventory_report_escapes_user_text(tmp_path):
    db = make_db(tmp_path)
    ProductService(db).create(
        "@SUM(A1:A2)",
        sku="=cmd",
        category="+category",
        purchase_price_da=100,
        opening_quantity=1,
    )
    output = tmp_path / "inventory.xlsx"
    ReportService(db).inventory(output)

    sheet = load_workbook(output, data_only=True).active
    assert sheet.cell(row=3, column=1).value == "'=cmd"
    assert sheet.cell(row=3, column=2).value == "'@SUM(A1:A2)"
    assert sheet.cell(row=3, column=3).value == "'+category"
    for column in (1, 2, 3):
        assert sheet.cell(row=3, column=column).data_type != "f"
    # Numeric cells stay numeric.
    assert sheet.cell(row=3, column=4).value == 1


def test_finance_excel_escapes_party_and_note_text(tmp_path):
    db = make_db(tmp_path)
    customer = CustomerService(db).create("زبون اختبار التصدير")
    CashboxService(db).open_session(0)
    product_id = ProductService(db).create(
        "جهاز تجريبي", installment_price_da=70000, opening_quantity=1
    )
    contract_id = ContractService(db).create(
        customer.id, product_id, 1, 10000, 2, "2020-01-15", "2020-01-01"
    )
    with connect(db) as conn:
        conn.execute(
            "UPDATE customers SET full_name=? WHERE id=?",
            ("=HYPERLINK(\"https://example.invalid\")", customer.id),
        )
        conn.execute(
            "UPDATE payments SET payment_date='2020-01-02', notes=? WHERE contract_id=?",
            ("\t@SUM(A1:A2)", contract_id),
        )

    output = tmp_path / "finance.xlsx"
    FinanceService(db).export_excel(output, "2020-01-01", "2020-01-31")

    detail = load_workbook(output, data_only=True)["الحركات المالية"]
    party = detail.cell(row=2, column=4)
    note = detail.cell(row=2, column=8)
    assert party.value == "'=HYPERLINK(\"https://example.invalid\")"
    assert note.value == "'\t@SUM(A1:A2)"
    assert party.data_type != "f"
    assert note.data_type != "f"
    assert detail.cell(row=2, column=6).value == 10000
