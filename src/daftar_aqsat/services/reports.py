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
