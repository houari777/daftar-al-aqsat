"""Unified financial ledger and period profit summary.

Installment collections are cash inflows, not new sales revenue. Supplier
payments are cash outflows, not operating expenses. This separation prevents
double-counting old receivables and inventory purchases in the profit figure.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.database.connection import connect
from daftar_aqsat.services.excel_safety import safe_excel_row


class FinanceValidationError(ValueError):
    pass


class FinanceService:
    def __init__(self, database_path: str | Path, actor=None):
        self.actor = actor
        self.database_path = Path(database_path)

    @staticmethod
    def _period(start_date: str, end_date: str) -> tuple[str, str]:
        try:
            start = date.fromisoformat(start_date)
            end = date.fromisoformat(end_date)
        except (TypeError, ValueError) as exc:
            raise FinanceValidationError("أدخل تاريخ بداية ونهاية صحيحين.") from exc
        if start > end:
            raise FinanceValidationError("تاريخ البداية يجب ألا يتجاوز تاريخ النهاية.")
        return start.isoformat(), end.isoformat()

    def movements(self, start_date: str, end_date: str) -> list[dict]:
        require(self.actor, "reports.view")
        start, end = self._period(start_date, end_date)
        with connect(self.database_path) as db:
            rows = db.execute(
                """
                SELECT movement_date, movement_type, reference, party,
                       payment_method, incoming_da, outgoing_da, note
                FROM (
                    SELECT date(p.payment_date) AS movement_date,
                           CASE WHEN p.is_reversal=1 THEN 'عكس تحصيل'
                                WHEN p.installment_id IS NULL
                                THEN 'مقدم عقد تقسيط' ELSE 'تحصيل قسط سابق' END AS movement_type,
                           p.receipt_number AS reference, cu.full_name AS party,
                           p.payment_method,
                           p.amount_da AS incoming_da, 0 AS outgoing_da,
                           COALESCE(p.notes,'') AS note
                    FROM payments p
                    JOIN customers cu ON cu.id=p.customer_id
                    WHERE date(p.payment_date) BETWEEN ? AND ?

                    UNION ALL
                    SELECT date(cp.payment_date),
                           CASE WHEN cp.is_reversal=1 THEN 'عكس بيع نقدي'
                                ELSE 'بيع نقدي' END,
                           cp.receipt_number, cu.full_name, cp.payment_method,
                           cp.amount_da, 0, ''
                    FROM cash_sale_payments cp
                    JOIN customers cu ON cu.id=cp.customer_id
                    WHERE date(cp.payment_date) BETWEEN ? AND ?

                    UNION ALL
                    SELECT date(e.expense_date),
                           CASE WHEN e.is_reversal=1 THEN 'عكس مصروف'
                                ELSE 'مصروف' END,
                           CAST(e.id AS TEXT), e.category, 'cash',
                           0, e.amount_da, COALESCE(e.description,'')
                    FROM expenses e
                    WHERE date(e.expense_date) BETWEEN ? AND ?

                    UNION ALL
                    SELECT date(sp.payment_date),
                           CASE WHEN sp.is_reversal=1 THEN 'عكس تسديد مورد'
                                ELSE 'تسديد مورد' END,
                           sp.receipt_number, s.name, sp.payment_method,
                           0, sp.amount_da, COALESCE(sp.notes,'')
                    FROM supplier_payments sp
                    JOIN suppliers s ON s.id=sp.supplier_id
                    WHERE date(sp.payment_date) BETWEEN ? AND ?

                    UNION ALL
                    SELECT date(r.return_date),
                           CASE WHEN r.is_reversal=1 THEN 'عكس مرتجع بيع'
                                ELSE 'مرتجع بيع / استرداد' END,
                           CAST(r.id AS TEXT), cs.sale_number, r.refund_method,
                           0, r.refund_amount_da, COALESCE(r.notes,'')
                    FROM cash_sale_returns r
                    JOIN cash_sales cs ON cs.id=r.sale_id
                    WHERE date(r.return_date) BETWEEN ? AND ?
                )
                ORDER BY movement_date DESC, reference DESC
                """,
                (start, end, start, end, start, end, start, end, start, end),
            ).fetchall()

        method_labels = {
            "cash": "نقداً",
            "bank_transfer": "تحويل بنكي",
            "cheque": "صك",
            "other": "أخرى",
            "postal_deduction": "اقتطاع بريدي (CCP)",
        }
        result = []
        for row in rows:
            item = dict(row)
            item["payment_method_label"] = method_labels.get(
                item.pop("payment_method"), "غير محدد"
            )
            result.append(item)
        return result

    def summary(self, start_date: str, end_date: str) -> dict:
        require(self.actor, "reports.view")
        start, end = self._period(start_date, end_date)
        with connect(self.database_path) as db:
            # Cash collected from installment contracts is tracked as a
            # receivable collection, not counted again as current-period sales.
            installment_cash = db.execute(
                """SELECT COALESCE(SUM(amount_da),0) FROM payments
                   WHERE installment_id IS NOT NULL
                     AND date(payment_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            down_payments = db.execute(
                """SELECT COALESCE(SUM(amount_da),0) FROM payments
                   WHERE contract_id IS NOT NULL AND installment_id IS NULL
                     AND date(payment_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            pos_receipts = db.execute(
                """SELECT COALESCE(SUM(amount_da),0) FROM cash_sale_payments
                   WHERE date(payment_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            expenses = db.execute(
                """SELECT COALESCE(SUM(amount_da),0) FROM expenses
                   WHERE date(expense_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            supplier_payments = db.execute(
                """SELECT COALESCE(SUM(amount_da),0) FROM supplier_payments
                   WHERE date(payment_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            refunds = db.execute(
                """SELECT COALESCE(SUM(refund_amount_da),0) FROM cash_sale_returns
                   WHERE date(return_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]

            installment_cash_cash = db.execute(
                """SELECT COALESCE(SUM(amount_da),0) FROM payments
                   WHERE payment_method='cash' AND date(payment_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            pos_cash = db.execute(
                """SELECT COALESCE(SUM(amount_da),0) FROM cash_sale_payments
                   WHERE payment_method='cash' AND date(payment_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            expense_cash = expenses  # Expense entry is a cashbox transaction.
            supplier_cash = db.execute(
                """SELECT COALESCE(SUM(amount_da),0) FROM supplier_payments
                   WHERE payment_method='cash' AND date(payment_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            refund_cash = db.execute(
                """SELECT COALESCE(SUM(refund_amount_da),0) FROM cash_sale_returns
                   WHERE refund_method='cash' AND date(return_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]

            noncash_in = db.execute(
                """SELECT
                    COALESCE((SELECT SUM(amount_da) FROM payments
                      WHERE payment_method<>'cash' AND date(payment_date) BETWEEN ? AND ?),0)
                    + COALESCE((SELECT SUM(amount_da) FROM cash_sale_payments
                      WHERE payment_method<>'cash' AND date(payment_date) BETWEEN ? AND ?),0)""",
                (start, end, start, end),
            ).fetchone()[0]
            noncash_out = db.execute(
                """SELECT
                    COALESCE((SELECT SUM(amount_da) FROM supplier_payments
                      WHERE payment_method<>'cash' AND date(payment_date) BETWEEN ? AND ?),0)
                    + COALESCE((SELECT SUM(refund_amount_da) FROM cash_sale_returns
                      WHERE refund_method<>'cash' AND date(return_date) BETWEEN ? AND ?),0)""",
                (start, end, start, end),
            ).fetchone()[0]

            contract_revenue = db.execute(
                """SELECT COALESCE(SUM(total_price_da),0) FROM contracts
                   WHERE status NOT IN ('draft','cancelled')
                     AND date(contract_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            contract_cost = db.execute(
                """SELECT COALESCE(SUM(ci.quantity*ci.unit_cost_da),0)
                   FROM contract_items ci JOIN contracts c ON c.id=ci.contract_id
                   WHERE c.status NOT IN ('draft','cancelled')
                     AND date(c.contract_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            pos_revenue = db.execute(
                """SELECT COALESCE(SUM(total_da),0) FROM cash_sales
                   WHERE status<>'cancelled'
                     AND date(sale_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            pos_cost = db.execute(
                """SELECT COALESCE(SUM(si.quantity*si.unit_cost_da),0)
                   FROM cash_sale_items si JOIN cash_sales s ON s.id=si.sale_id
                   WHERE s.status<>'cancelled'
                     AND date(s.sale_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            pos_returns = db.execute(
                """SELECT COALESCE(SUM(refund_amount_da),0) FROM cash_sale_returns
                   WHERE date(return_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]
            returned_cost = db.execute(
                """SELECT COALESCE(SUM(ri.quantity*si.unit_cost_da),0)
                   FROM cash_sale_return_items ri
                   JOIN cash_sale_items si ON si.id=ri.sale_item_id
                   JOIN cash_sale_returns r ON r.id=ri.return_id
                   WHERE date(r.return_date) BETWEEN ? AND ?""",
                (start, end),
            ).fetchone()[0]

        sales_gross = contract_revenue + pos_revenue
        sales_net = sales_gross - pos_returns
        cost_of_goods = contract_cost + pos_cost - returned_cost
        gross_profit = sales_net - cost_of_goods
        net_profit = gross_profit - expenses

        cash_in = installment_cash_cash + pos_cash
        # The down-payment value is part of payments and therefore included
        # in installment_cash_cash; keep the category breakdown separate.
        cash_out = expense_cash + supplier_cash + refund_cash
        # installment_cash only covers payments linked to an installment,
        # while down_payments covers contract payments with no installment.
        # The two sets are disjoint, so adding both counts each receipt once.
        total_in = installment_cash + down_payments + pos_receipts
        total_out = expenses + supplier_payments + refunds
        return {
            "start_date": start,
            "end_date": end,
            "installment_collections_da": installment_cash,
            "contract_down_payments_da": down_payments,
            "pos_collections_da": pos_receipts,
            "total_cash_receipts_da": total_in,
            "cash_in_da": cash_in,
            "noncash_in_da": noncash_in,
            "expenses_da": expenses,
            "supplier_payments_da": supplier_payments,
            "refunds_da": refunds,
            "cash_out_da": cash_out,
            "noncash_out_da": noncash_out,
            "total_out_da": total_out,
            "net_cash_movement_da": cash_in - cash_out,
            "net_all_channels_movement_da": total_in - total_out,
            "sales_gross_da": sales_gross,
            "sales_returns_da": pos_returns,
            "sales_net_da": sales_net,
            "cost_of_goods_da": cost_of_goods,
            "gross_profit_da": gross_profit,
            "operating_expenses_da": expenses,
            "net_profit_da": net_profit,
        }

    def export_excel(self, path: str | Path, start_date: str, end_date: str) -> Path:
        require(self.actor, "finance.export")
        summary = self.summary(start_date, end_date)
        movements = self.movements(start_date, end_date)
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "ملخص مالي"
        sheet.sheet_view.rightToLeft = True
        sheet.append(safe_excel_row(["الملخص المالي", summary["start_date"], summary["end_date"]]))
        labels = [
            ("مجموع تحصيلات الأقساط والعقود", "total_cash_receipts_da"),
            ("تحصيل أقساط سابقة", "installment_collections_da"),
            ("مقدمات العقود", "contract_down_payments_da"),
            ("تحصيلات المبيعات النقدية", "pos_collections_da"),
            ("المصاريف التشغيلية", "operating_expenses_da"),
            ("تسديدات الموردين", "supplier_payments_da"),
            ("استردادات المرتجعات", "refunds_da"),
            ("صافي حركة الصندوق النقدي", "net_cash_movement_da"),
            ("إجمالي المبيعات قبل المرتجعات", "sales_gross_da"),
            ("مرتجعات المبيعات", "sales_returns_da"),
            ("صافي المبيعات", "sales_net_da"),
            ("تكلفة البضاعة المباعة", "cost_of_goods_da"),
            ("الربح الإجمالي", "gross_profit_da"),
            ("صافي الربح التشغيلي التقديري", "net_profit_da"),
        ]
        for label, key in labels:
            sheet.append(safe_excel_row([label, summary[key]]))
        detail = workbook.create_sheet("الحركات المالية")
        detail.sheet_view.rightToLeft = True
        detail.append(safe_excel_row(["التاريخ", "نوع الحركة", "المرجع", "الطرف", "طريقة الدفع",
                       "المقبوض", "المدفوع", "ملاحظة"]))
        for item in movements:
            detail.append(safe_excel_row([
                item["movement_date"], item["movement_type"], item["reference"],
                item["party"], item["payment_method_label"], item["incoming_da"],
                item["outgoing_da"], item["note"],
            ]))
        for ws in (sheet, detail):
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for cell in ws[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="15304B")
                cell.alignment = Alignment(horizontal="center")
            for col in ws.columns:
                letter = get_column_letter(col[0].column)
                width = min(38, max(14, max(len(str(c.value or "")) for c in col) + 3))
                ws.column_dimensions[letter].width = width
        workbook.save(target)
        from daftar_aqsat.services.audit import record_audit
        with connect(self.database_path) as db:
            record_audit(db, self.actor, "finance_exported", "finance", None,
                         f"تصدير الدفتر المالي {start_date} إلى {end_date}: "
                         f"{target.name}")
            db.commit()
        return target
