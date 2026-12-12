"""Local Excel exports for shop operations."""
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.core.local_time import local_today
from daftar_aqsat.database.connection import connect
from daftar_aqsat.services.excel_safety import safe_excel_row


class ReportService:
    def __init__(self,database_path, actor=None):
        self.actor = actor
        self.database_path=Path(database_path)

    def _write(self,path,title,headers,rows):
        target=Path(path); target.parent.mkdir(parents=True,exist_ok=True)
        wb=Workbook(); ws=wb.active; ws.title="تقرير"
        ws.sheet_view.rightToLeft=True; ws.append(safe_excel_row([title])); ws.append(safe_excel_row(headers))
        for row in rows: ws.append(safe_excel_row(row))
        ws.freeze_panes="A3"; ws.auto_filter.ref=ws.dimensions
        for cell in ws[1]:
            cell.font=Font(bold=True,size=14,color="FFFFFF"); cell.fill=PatternFill("solid",fgColor="15304B")
        for cell in ws[2]:
            cell.font=Font(bold=True,color="FFFFFF"); cell.fill=PatternFill("solid",fgColor="167D78")
            cell.alignment=Alignment(horizontal="center")
        for col in ws.columns:
            letter=get_column_letter(col[0].column)
            width=min(36,max(14,max(len(str(x.value or "")) for x in col)+3))
            ws.column_dimensions[letter].width=width
        wb.save(target)
        from daftar_aqsat.services.audit import record_audit
        with connect(self.database_path) as db:
            record_audit(db, self.actor, "report_exported", "report", None,
                         f"تصدير {title}: {target.name}")
            db.commit()
        return target

    def inventory(self,path):
        require(self.actor, "reports.export")
        with connect(self.database_path) as db:
            rows=db.execute("SELECT sku,name,category,quantity_on_hand,reorder_level,purchase_price_da,cash_price_da,installment_price_da FROM products WHERE active=1 ORDER BY name").fetchall()
        return self._write(path,"تقرير المخزون",["SKU","المنتج","الفئة","الكمية","حد التنبيه","سعر الشراء","نقداً","تقسيط"],rows)

    def installments(self,path,overdue_only=False):
        require(self.actor, "reports.export")
        with connect(self.database_path) as db:
            rows=db.execute("""SELECT c.contract_number,cu.full_name,i.installment_no,i.due_date,i.amount_due_da,
                COALESCE((SELECT SUM(p.amount_da) FROM payments p WHERE p.installment_id=i.id),0) AS paid
                FROM installments i JOIN contracts c ON c.id=i.contract_id JOIN customers cu ON cu.id=c.customer_id
                WHERE c.status='active' AND i.status NOT IN ('paid','waived') AND (?=0 OR i.due_date<?)
                ORDER BY i.due_date""",(int(overdue_only),local_today().isoformat())).fetchall()
        data=[(x["contract_number"],x["full_name"],x["installment_no"],x["due_date"],x["amount_due_da"],x["paid"],x["amount_due_da"]-x["paid"]) for x in rows]
        return self._write(path,"تقرير الأقساط والمتأخرات",["العقد","الزبون","رقم القسط","الاستحقاق","المطلوب","المدفوع","المتبقي"],data)

    def supplier_balances(self,path):
        require(self.actor, "reports.export")
        with connect(self.database_path) as db:
            # Paid/balance come from the supplier_payments ledger, never
            # from the purchases.paid_da cache.
            rows=db.execute("""SELECT s.name,s.phone,COALESCE(SUM(p.total_da),0) AS total,
                COALESCE((SELECT SUM(sp.amount_da) FROM supplier_payments sp
                          JOIN purchases pp ON pp.id=sp.purchase_id
                          WHERE pp.supplier_id=s.id),0) AS paid,
                COALESCE(SUM(p.total_da),0) - COALESCE(
                  (SELECT SUM(sp.amount_da) FROM supplier_payments sp
                   JOIN purchases pp ON pp.id=sp.purchase_id
                   WHERE pp.supplier_id=s.id),0) AS balance
                FROM suppliers s LEFT JOIN purchases p ON p.supplier_id=s.id GROUP BY s.id ORDER BY s.name""").fetchall()
        return self._write(path,"أرصدة الموردين",["المورد","الهاتف","إجمالي المشتريات","المدفوع","الدين المتبقي"],rows)

    def cash_sales(self,path):
        require(self.actor, "reports.export")
        with connect(self.database_path) as db:
            rows=db.execute("""SELECT s.sale_number,s.sale_date,cu.full_name,s.total_da,
                COALESCE(SUM(r.refund_amount_da),0) AS refunded,
                CASE WHEN s.status='cancelled' THEN 0
                     ELSE s.total_da-COALESCE(SUM(r.refund_amount_da),0) END AS net,
                s.status
                FROM cash_sales s JOIN customers cu ON cu.id=s.customer_id
                LEFT JOIN cash_sale_returns r ON r.sale_id=s.id
                GROUP BY s.id ORDER BY s.sale_date DESC""").fetchall()
        return self._write(path,"تقرير المبيعات النقدية",["رقم البيع","التاريخ","الزبون","الإجمالي","المسترجع","الصافي","الحالة"],rows)

    def cash_sessions(self,path):
        require(self.actor, "reports.export")
        with connect(self.database_path) as db:
            rows=db.execute("""SELECT id,opened_at,closed_at,opening_balance_da,
                expected_balance_da,actual_balance_da,difference_da,status
                FROM cash_sessions ORDER BY id DESC""").fetchall()
        return self._write(path,"تقرير إغلاقات الصندوق",["رقم الجلسة","الفتح","الإغلاق","رصيد الافتتاح","النظري","الفعلي","الفرق","الحالة"],rows)

    # -- filtered datasets + PDF/Excel (period/customer/product/employee)
    def dataset(self, kind, start_date=None, end_date=None, customer_id=None,
                product_id=None, employee_id=None):
        require(self.actor, "reports.view")
        start = start_date or "0000-01-01"
        end = end_date or "9999-12-31"
        queries = {
            "sales": ("""SELECT s.sale_number,s.sale_date,cu.full_name,s.total_da,s.status
                         FROM cash_sales s JOIN customers cu ON cu.id=s.customer_id
                         WHERE date(s.sale_date) BETWEEN ? AND ?
                           AND (? IS NULL OR s.customer_id=?)
                           AND (? IS NULL OR EXISTS(SELECT 1 FROM cash_sale_items i
                                WHERE i.sale_id=s.id AND i.product_id=?))
                         ORDER BY s.sale_date DESC""",
                      ["رقم البيع", "التاريخ", "الزبون", "الإجمالي", "الحالة"]),
            "collections": ("""SELECT p.receipt_number,p.payment_date,cu.full_name,
                                c.contract_number,p.amount_da,p.payment_method
                               FROM payments p JOIN customers cu ON cu.id=p.customer_id
                               LEFT JOIN contracts c ON c.id=p.contract_id
                               WHERE date(p.payment_date) BETWEEN ? AND ?
                                 AND (? IS NULL OR p.customer_id=?)
                               ORDER BY p.payment_date DESC""",
                            ["الوصل", "التاريخ", "الزبون", "العقد", "المبلغ", "الطريقة"]),
            "overdue": ("""SELECT c.contract_number,cu.full_name,i.installment_no,i.due_date,
                            i.amount_due_da-COALESCE((SELECT SUM(p.amount_da) FROM payments p
                              WHERE p.installment_id=i.id),0) balance
                           FROM installments i JOIN contracts c ON c.id=i.contract_id
                           JOIN customers cu ON cu.id=c.customer_id
                           WHERE c.status='active' AND i.status NOT IN ('paid','waived')
                             AND i.due_date<? AND i.due_date BETWEEN ? AND ?
                             AND (? IS NULL OR c.customer_id=?)
                           ORDER BY i.due_date""",
                        ["العقد", "الزبون", "القسط", "الاستحقاق", "المتبقي"]),
            "customer_debts": ("""SELECT cu.customer_code,cu.full_name,
                                   COALESCE(SUM(c.total_price_da),0) total,
                                   COALESCE((SELECT SUM(p.amount_da) FROM payments p
                                             WHERE p.customer_id=cu.id),0) paid
                                  FROM customers cu LEFT JOIN contracts c
                                    ON c.customer_id=cu.id AND c.status<>'cancelled'
                                  WHERE (? IS NULL OR cu.id=?)
                                  GROUP BY cu.id ORDER BY cu.full_name""",
                               ["الرمز", "الزبون", "إجمالي العقود", "المدفوع"]),
            "expenses": ("""SELECT expense_date,category,description,amount_da FROM expenses
                            WHERE date(expense_date) BETWEEN ? AND ? ORDER BY expense_date DESC""",
                         ["التاريخ", "الفئة", "الوصف", "المبلغ"]),
            "stock": ("""SELECT sku,name,category,quantity_on_hand,reorder_level,
                          purchase_price_da,cash_price_da FROM products
                         WHERE active=1 AND (? IS NULL OR id=?) ORDER BY name""",
                      ["SKU", "المنتج", "الفئة", "الكمية", "حد التنبيه", "الشراء", "النقدي"]),
            "best_sellers": ("""SELECT p.name,
                                 COALESCE(SUM(ci.quantity),0)+COALESCE(SUM(si.quantity),0) qty
                                FROM products p
                                LEFT JOIN contract_items ci ON ci.product_id=p.id
                                LEFT JOIN cash_sale_items si ON si.product_id=p.id
                                WHERE (? IS NULL OR p.id=?) GROUP BY p.id ORDER BY qty DESC""",
                             ["المنتج", "الكمية المباعة"]),
            "employee_activity": ("""SELECT COALESCE(u.username,'غير محدد'),a.action,
                                      a.entity_type,COUNT(*) FROM audit_log a
                                     LEFT JOIN users u ON u.id=a.user_id
                                     WHERE date(a.created_at) BETWEEN ? AND ?
                                       AND (? IS NULL OR a.user_id=?)
                                     GROUP BY u.username,a.action,a.entity_type
                                     ORDER BY COUNT(*) DESC""",
                                  ["الموظف", "العملية", "الكيان", "العدد"]),
            "maintenance": ("""SELECT m.order_number,m.received_at,cu.full_name,m.status,
                                m.labor_cost_da,m.parts_cost_da,m.charged_da
                               FROM maintenance_orders m JOIN customers cu ON cu.id=m.customer_id
                               WHERE date(m.received_at) BETWEEN ? AND ?
                                 AND (? IS NULL OR m.customer_id=?)
                                 AND (? IS NULL OR m.product_id=?)
                               ORDER BY m.received_at DESC""",
                            ["الطلب", "الاستلام", "الزبون", "الحالة", "اليد العاملة", "القطع", "المحصل"]),
        }
        if kind not in queries:
            raise ValueError(f"نوع تقرير غير معروف: {kind}")
        sql, headers = queries[kind]
        params = {
            "sales": (start, end, customer_id, customer_id, product_id, product_id),
            "collections": (start, end, customer_id, customer_id),
            "overdue": (local_today().isoformat(), start, end, customer_id, customer_id),
            "customer_debts": (customer_id, customer_id),
            "expenses": (start, end),
            "stock": (product_id, product_id),
            "best_sellers": (product_id, product_id),
            "employee_activity": (start, end, employee_id, employee_id),
            "maintenance": (start, end, customer_id, customer_id, product_id, product_id),
        }[kind]
        with connect(self.database_path) as db:
            rows = [tuple(r) for r in db.execute(sql, params)]
        if kind == "customer_debts":
            rows = [(r[0], r[1], r[2], r[3], r[2] - r[3]) for r in rows]
            headers = headers + ["الرصيد"]
        return headers, rows

    def export_filtered_excel(self, path, kind, **filters):
        require(self.actor, "reports.export")
        headers, rows = self.dataset(kind, **filters)
        return self._write(path, f"تقرير {kind}", headers, rows)

    def export_filtered_pdf(self, path, kind, **filters):
        require(self.actor, "reports.export")
        headers, rows = self.dataset(kind, **filters)
        from daftar_aqsat.services.pdf_text import write_table_pdf
        target = write_table_pdf(path, f"تقرير {kind}", headers, rows)
        from daftar_aqsat.services.audit import record_audit
        with connect(self.database_path) as db:
            record_audit(db, self.actor, "report_exported", "report", None,
                         f"تصدير PDF تقرير {kind}: {target.name}")
            db.commit()
        return target
