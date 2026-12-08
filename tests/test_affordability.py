import pytest

from daftar_aqsat.core.affordability import (
    Commitment,
    SalaryMonth,
    assess_affordability,
)


def test_warns_when_commitments_and_new_installment_exceed_one_third():
    salaries = [
        SalaryMonth("2026-10", 60000),
        SalaryMonth("2026-11", 60000),
        SalaryMonth("2026-12", 60000),
    ]
    commitments = [Commitment("قرض قائم", 12000)]
    result = assess_affordability(salaries, commitments, 9000)

    assert result.average_net_salary_da == 60000
    assert result.one_third_limit_da == 20000
    assert result.total_with_proposal_da == 21000
    assert result.exceeds_one_third is True
    assert result.warning_da == 1000


def test_unconfirmed_ocr_values_are_not_used():
    salaries = [
        SalaryMonth("2026-10", 50000),
        SalaryMonth("2026-11", 50000),
        SalaryMonth("2026-12", 90000, confirmed=False),
    ]
    commitments = [Commitment("التزام غير مؤكد", 10000, confirmed=False)]

    with pytest.raises(ValueError):
        assess_affordability(salaries, commitments, 1000)


def test_requires_three_confirmed_salary_months():
    with pytest.raises(ValueError):
        assess_affordability(
            [SalaryMonth("2026-12", 50000), SalaryMonth("2026-11", 50000)],
            [],
            5000,
        )
