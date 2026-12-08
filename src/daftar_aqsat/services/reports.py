"""Local Excel exports for shop operations."""
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from daftar_aqsat.database.connection import connect


class ReportService:
    def __init__(self,database_path):
        self.database_path=Path(database_path)

    def _write(self,path,title,headers,rows):
        target=Path(path); target.parent.mkdir(parents=True,exist_ok=True)
        wb=Workbook(); ws=wb.active; ws.title="تقرير"
        ws.sheet_view.rightToLeft=True; ws.append([title]); ws.append(headers)
        for row in rows: ws.append(list(row))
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
        wb.save(target); return target

    def inventory(self,path):
        with connect(self.database_path) as db:
            rows=db.execute("SELECT sku,name,category,quantity_on_hand,reorder_level,purchase_price_da,cash_price_da,installment_price_da FROM products WHERE active=1 ORDER BY name").fetchall()
        return self._write(path,"تقرير المخزون",["SKU","المنتج","الفئة","الكمية","حد التنبيه","سعر الشراء","نقداً","تقسيط"],rows)

    def installments(self,path,overdue_only=False):
        with connect(self.database_path) as db:
            rows=db.execute("""SELECT c.contract_number,cu.full_name,i.installment_no,i.due_date,i.amount_due_da,
                COALESCE((SELECT SUM(p.amount_da) FROM payments p WHERE p.installment_id=i.id),0) AS paid
                FROM installments i JOIN contracts c ON c.id=i.contract_id JOIN customers cu ON cu.id=c.customer_id
                WHERE c.status='active' AND i.status NOT IN ('paid','waived') AND (?=0 OR i.due_date<date('now'))
                ORDER BY i.due_date""",(int(overdue_only),)).fetchall()
        data=[(x["contract_number"],x["full_name"],x["installment_no"],x["due_date"],x["amount_due_da"],x["paid"],x["amount_due_da"]-x["paid"]) for x in rows]
        return self._write(path,"تقرير الأقساط والمتأخرات",["العقد","الزبون","رقم القسط","الاستحقاق","المطلوب","المدفوع","المتبقي"],data)

    def supplier_balances(self,path):
        with connect(self.database_path) as db:
            rows=db.execute("""SELECT s.name,s.phone,COALESCE(SUM(p.total_da),0) AS total,
                COALESCE(SUM(p.paid_da),0) AS paid,COALESCE(SUM(p.total_da-p.paid_da),0) AS balance
                FROM suppliers s LEFT JOIN purchases p ON p.supplier_id=s.id GROUP BY s.id ORDER BY s.name""").fetchall()
        return self._write(path,"أرصدة الموردين",["المورد","الهاتف","إجمالي المشتريات","المدفوع","الدين المتبقي"],rows)

    def cash_sales(self,path):
        with connect(self.database_path) as db:
            rows=db.execute("""SELECT s.sale_number,s.sale_date,cu.full_name,s.total_da,
                COALESCE(SUM(r.refund_amount_da),0) AS refunded,
                s.total_da-COALESCE(SUM(r.refund_amount_da),0) AS net
                FROM cash_sales s JOIN customers cu ON cu.id=s.customer_id
                LEFT JOIN cash_sale_returns r ON r.sale_id=s.id
                GROUP BY s.id ORDER BY s.sale_date DESC""").fetchall()
        return self._write(path,"تقرير المبيعات النقدية",["رقم البيع","التاريخ","الزبون","الإجمالي","المسترجع","الصافي"],rows)

    def cash_sessions(self,path):
        with connect(self.database_path) as db:
            rows=db.execute("""SELECT id,opened_at,closed_at,opening_balance_da,
                expected_balance_da,actual_balance_da,difference_da,status
                FROM cash_sessions ORDER BY id DESC""").fetchall()
        return self._write(path,"تقرير إغلاقات الصندوق",["رقم الجلسة","الفتح","الإغلاق","رصيد الافتتاح","النظري","الفعلي","الفرق","الحالة"],rows)
