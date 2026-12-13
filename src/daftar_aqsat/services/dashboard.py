"""Dashboard chart series from real ledger/sales data.

Definitions deliberately match the existing dashboard/finance wording:
- ``collections``: money received (installment/down-payment/exchange
  settlements in ``payments`` plus cash-sale receipts).  Reversal rows are
  negative, so they net out in the month they were recorded.
- ``sales``: net sales value = installment-contract totals + cash-sale
  totals (cancelled/draft excluded) minus cash-sale refunds, matching
  ``FinanceService.summary``'s ``sales_net_da``.

Months with no activity are returned as explicit zeroes so the chart's
period axis never silently compresses.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from daftar_aqsat.core.local_time import local_today
from daftar_aqsat.core.permissions import require
from daftar_aqsat.database.connection import connect

MONTH_NAMES_AR = {
    1: "جانفي", 2: "فيفري", 3: "مارس", 4: "أفريل", 5: "ماي", 6: "جوان",
    7: "جويلية", 8: "أوت", 9: "سبتمبر", 10: "أكتوبر", 11: "نوفمبر",
    12: "ديسمبر",
}

SERIES_KINDS = ("collections", "sales")
SERIES_LABELS_AR = {"collections": "التحصيلات", "sales": "صافي المبيعات"}


def month_window(months: int, as_of: date | None = None) -> list[dict]:
    """The ``months`` calendar months ending with ``as_of``'s month."""
    if not isinstance(months, int) or not 1 <= months <= 24:
        raise ValueError("عدد الأشهر يجب أن يكون بين 1 و24.")
    end = (as_of or local_today()).replace(day=1)
    window = []
    year, month = end.year, end.month
    for _ in range(months):
        window.append((year, month))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    window.reverse()
    return [
        {"key": f"{year:04d}-{month:02d}",
         "label": MONTH_NAMES_AR[month],
         "label_with_year": f"{MONTH_NAMES_AR[month]} {year}"}
        for year, month in window
    ]


class DashboardService:
    def __init__(self, database_path: str | Path, actor=None):
        self.database_path = Path(database_path)
        self.actor = actor

    def monthly_series(self, kind: str = "collections", months: int = 6,
                       as_of: date | None = None) -> list[dict]:
        """Zero-filled monthly totals: [{key, label, label_with_year, value_da}]."""
        require(self.actor, "dashboard.view")
        if kind not in SERIES_KINDS:
            raise ValueError("نوع سلسلة لوحة القيادة غير صالح.")
        window = month_window(months, as_of)
        start = window[0]["key"] + "-01"
        if kind == "collections":
            query = """
                SELECT strftime('%Y-%m', payment_date) AS month,
                       SUM(amount_da) AS total
                FROM (
                  SELECT payment_date, amount_da FROM payments
                  UNION ALL
                  SELECT payment_date, amount_da FROM cash_sale_payments
                )
                WHERE date(payment_date) >= ?
                GROUP BY month
            """
            params = (start,)
        else:
            query = """
                SELECT month, SUM(total) AS total FROM (
                  SELECT strftime('%Y-%m', contract_date) AS month,
                         total_price_da AS total
                  FROM contracts
                  WHERE status NOT IN ('draft', 'cancelled')
                    AND date(contract_date) >= ?
                  UNION ALL
                  SELECT strftime('%Y-%m', sale_date), total_da
                  FROM cash_sales
                  WHERE status <> 'cancelled' AND date(sale_date) >= ?
                  UNION ALL
                  SELECT strftime('%Y-%m', return_date), -refund_amount_da
                  FROM cash_sale_returns
                  WHERE date(return_date) >= ?
                ) GROUP BY month
            """
            params = (start, start, start)
        with connect(self.database_path) as db:
            totals = {row["month"]: int(row["total"] or 0)
                      for row in db.execute(query, params)}
        return [{**item, "value_da": totals.get(item["key"], 0)}
                for item in window]
