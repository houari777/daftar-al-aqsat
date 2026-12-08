from pathlib import Path

import pytest

from daftar_aqsat.database.connection import initialize_database
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.salaries import SalaryService, SalaryValidationError


def setup(tmp_path):
    db = tmp_path / "salary.sqlite3"
    schema = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
    initialize_database(db, schema)
    customer = CustomerService(db).create("زبون اختبار")
    return db, customer


def test_assess_uses_three_confirmed_salary_months(tmp_path):
    db, customer = setup(tmp_path)
    service = SalaryService(db)
    for month, net in [("2026-09", 90000), ("2026-10", 96000), ("2026-11", 93000)]:
        service.save_slip(customer.id, month, net, confirmed=True)
    result = service.assess(customer.id, 20000)
    assert result.average_net_salary_da == 93000
    assert result.one_third_limit_da == 31000
    assert not result.exceeds_one_third


def test_unconfirmed_slip_is_not_counted(tmp_path):
    db, customer = setup(tmp_path)
    service = SalaryService(db)
    for month in ["2026-09", "2026-10"]:
        service.save_slip(customer.id, month, 90000, confirmed=True)
    service.save_slip(customer.id, "2026-11", 90000, confirmed=False)
    with pytest.raises(ValueError, match="ثلاثة أشهر"):
        service.assess(customer.id, 10000)


def test_confirmed_monthly_commitment_reduces_capacity(tmp_path):
    db, customer = setup(tmp_path)
    service = SalaryService(db)
    slip_ids = []
    for month in ["2026-09", "2026-10", "2026-11"]:
        slip_ids.append(service.save_slip(customer.id, month, 90000, confirmed=True))
    service.add_deduction(slip_ids[-1], "قرض قائم", 12000, confirmed=True)
    result = service.assess(customer.id, 20000)
    assert result.existing_commitments_da == 12000
    assert result.warning_da == 2000


def test_invalid_month_rejected(tmp_path):
    db, customer = setup(tmp_path)
    with pytest.raises(SalaryValidationError):
        SalaryService(db).save_slip(customer.id, "2026-13", 50000)

def test_commitment_is_not_counted_three_times_across_salary_slips(tmp_path):
    db, customer = setup(tmp_path)
    service = SalaryService(db)
    slip_ids = []
    for month in ["2026-09", "2026-10", "2026-11"]:
        slip_ids.append(service.save_slip(customer.id, month, 90000, confirmed=True))
        service.add_deduction(slip_ids[-1], "قرض بنكي", 10000, confirmed=True)
    result = service.assess(customer.id, 10000)
    assert result.existing_commitments_da == 10000
    assert result.warning_da == 0
