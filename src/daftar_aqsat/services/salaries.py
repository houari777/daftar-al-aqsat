"""Reviewed salary records and installment affordability assessment."""
from datetime import date
from pathlib import Path
import re

from daftar_aqsat.core.affordability import Commitment, SalaryMonth, assess_affordability
from daftar_aqsat.database.connection import connect


class SalaryValidationError(ValueError):
    pass


class SalaryService:
    def __init__(self, database_path: str | Path):
        self.database_path = Path(database_path)

    @staticmethod
    def _validate_month(month: str) -> str:
        if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
            raise SalaryValidationError("صيغة الشهر يجب أن تكون YYYY-MM.")
        try:
            date.fromisoformat(month + "-01")
        except ValueError as exc:
            raise SalaryValidationError("الشهر المدخل غير صحيح.") from exc
        return month

    def save_slip(
        self, customer_id: int, salary_month: str, net_salary_da: int,
        total_deductions_da: int = 0, document_id: int | None = None,
        confirmed: bool = False,
    ) -> int:
        month = self._validate_month(salary_month)
        if net_salary_da < 0 or total_deductions_da < 0:
            raise SalaryValidationError("مبالغ الراتب والاقتطاعات لا يمكن أن تكون سالبة.")
        with connect(self.database_path) as db:
            if db.execute("SELECT 1 FROM customers WHERE id=?", (customer_id,)).fetchone() is None:
                raise SalaryValidationError("الزبون غير موجود.")
            if document_id is not None:
                doc = db.execute(
                    "SELECT 1 FROM customer_documents WHERE id=? AND customer_id=?",
                    (document_id, customer_id),
                ).fetchone()
                if doc is None:
                    raise SalaryValidationError("وثيقة كشف الراتب لا تخص هذا الزبون.")
            db.execute(
                """INSERT INTO salary_slips
                (customer_id, document_id, salary_month, net_salary_da,
                 total_deductions_da, confirmed, reviewed_at)
                VALUES (?, ?, ?, ?, ?, ?, CASE WHEN ?=1 THEN CURRENT_TIMESTAMP ELSE NULL END)
                ON CONFLICT(customer_id, salary_month) DO UPDATE SET
                  document_id=excluded.document_id,
                  net_salary_da=excluded.net_salary_da,
                  total_deductions_da=excluded.total_deductions_da,
                  confirmed=excluded.confirmed,
                  reviewed_at=CASE WHEN excluded.confirmed=1 THEN CURRENT_TIMESTAMP ELSE NULL END""",
                (customer_id, document_id, month, net_salary_da, total_deductions_da,
                 int(confirmed), int(confirmed)),
            )
            row = db.execute(
                "SELECT id FROM salary_slips WHERE customer_id=? AND salary_month=?",
                (customer_id, month),
            ).fetchone()
            return int(row["id"])

    def add_deduction(
        self, salary_slip_id: int, description: str, amount_da: int,
        is_monthly_commitment: bool = True, confirmed: bool = False,
    ) -> int:
        title = (description or "").strip()
        if not title or amount_da < 0:
            raise SalaryValidationError("أدخل وصف الاقتطاع ومبلغاً صحيحاً.")
        with connect(self.database_path) as db:
            if db.execute("SELECT 1 FROM salary_slips WHERE id=?", (salary_slip_id,)).fetchone() is None:
                raise SalaryValidationError("كشف الراتب غير موجود.")
            cur = db.execute(
                """INSERT INTO salary_deductions
                (salary_slip_id, description, amount_da, is_monthly_commitment, confirmed)
                VALUES (?, ?, ?, ?, ?)""",
                (salary_slip_id, title, amount_da, int(is_monthly_commitment), int(confirmed)),
            )
            return int(cur.lastrowid)

    def confirm_slip(self, salary_slip_id: int) -> None:
        with connect(self.database_path) as db:
            cur = db.execute(
                "UPDATE salary_slips SET confirmed=1, reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
                (salary_slip_id,),
            )
            if cur.rowcount == 0:
                raise SalaryValidationError("كشف الراتب غير موجود.")

    def list_slips(self, customer_id: int) -> list[dict]:
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT s.*, d.original_name AS document_name
                FROM salary_slips s LEFT JOIN customer_documents d ON d.id=s.document_id
                WHERE s.customer_id=? ORDER BY s.salary_month DESC""",
                (customer_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def assess(self, customer_id: int, proposed_installment_da: int):
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT salary_month, net_salary_da, confirmed FROM salary_slips
                WHERE customer_id=? ORDER BY salary_month DESC LIMIT 3""",
                (customer_id,),
            ).fetchall()
            # Monthly commitments are taken from the latest available salary slip,
            # not summed across three slips (which would count the same loan three times).
            deductions = db.execute(
                """SELECT d.description, d.amount_da, d.confirmed
                FROM salary_deductions d
                JOIN salary_slips s ON s.id=d.salary_slip_id
                WHERE s.id=(
                  SELECT id FROM salary_slips
                  WHERE customer_id=? AND confirmed=1
                  ORDER BY salary_month DESC LIMIT 1
                ) AND d.is_monthly_commitment=1""",
                (customer_id,),
            ).fetchall()
        months = [
            SalaryMonth(row["salary_month"], row["net_salary_da"], bool(row["confirmed"]))
            for row in rows
        ]
        commitments = [
            Commitment(row["description"], row["amount_da"], bool(row["confirmed"]))
            for row in deductions
        ]
        return assess_affordability(months, commitments, proposed_installment_da)
