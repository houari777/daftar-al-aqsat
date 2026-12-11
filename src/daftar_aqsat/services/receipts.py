"""PDF receipt generation for customer payments."""
from pathlib import Path
from reportlab.lib.pagesizes import A5
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
import arabic_reshaper
from bidi.algorithm import get_display

from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.database.connection import connect
from daftar_aqsat.services.settings import SettingsService


class ReceiptService:
    def __init__(self, database_path: str | Path, actor=None):
        self.actor = actor
        self.database_path = Path(database_path)

    def get_payment(self, payment_id: int) -> dict:
        require(self.actor, "receipts.export")
        with connect(self.database_path) as db:
            row = db.execute(
                """SELECT p.*, cu.full_name, cu.phone, c.contract_number,
                   i.installment_no
                FROM payments p JOIN customers cu ON cu.id=p.customer_id
                LEFT JOIN contracts c ON c.id=p.contract_id
                LEFT JOIN installments i ON i.id=p.installment_id
                WHERE p.id=?""", (payment_id,)
            ).fetchone()
        if row is None:
            raise ValueError("عملية التحصيل غير موجودة.")
        return dict(row)

    def export_pdf(self, payment_id: int, output_path: str | Path) -> Path:
        require(self.actor, "receipts.export")
        payment = self.get_payment(payment_id)
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        font_candidates = [
            Path("C:/Windows/Fonts/arial.ttf"),
            Path("C:/Windows/Fonts/tahoma.ttf"),
            Path("C:/Windows/Fonts/seguiemj.ttf"),
        ]
        font_path = next((candidate for candidate in font_candidates if candidate.exists()), None)
        if font_path is None:
            raise RuntimeError("لم يتم العثور على خط عربي في Windows (Arial أو Tahoma).")
        pdfmetrics.registerFont(TTFont("ReceiptArabic", str(font_path)))
        font_name = "ReceiptArabic"
        def rtl(value):
            return get_display(arabic_reshaper.reshape(str(value)))
        c = canvas.Canvas(str(target), pagesize=A5)
        width, height = A5
        shop = SettingsService(self.database_path).all()
        c.setTitle(f"Receipt {payment['receipt_number']}")
        c.setFont(font_name, 13)
        c.drawCentredString(width / 2, height - 32, rtl(shop.get("shop_name") or "دفتر الأقساط"))
        c.setFont(font_name, 16)
        c.drawCentredString(width / 2, height - 55, rtl("وصل قبض"))
        c.setFont(font_name, 10)
        if shop.get("shop_phone"):
            c.drawRightString(width - 35, height - 72, rtl("الهاتف: " + shop["shop_phone"]))
        lines = [
            f"رقم الوصل: {payment['receipt_number']}",
            f"التاريخ: {payment['payment_date']}",
            f"الزبون: {payment['full_name']}",
            f"الهاتف: {payment.get('phone') or '-'}",
            f"العقد: {payment.get('contract_number') or '-'}",
            f"رقم القسط: {payment.get('installment_no') or 'دفعة أولى'}",
            f"المبلغ: {payment['amount_da']:,} دج",
            f"طريقة الدفع: {payment['payment_method']}",
            f"ملاحظات: {payment.get('notes') or '-'}",
        ]
        y = height - 100
        for line in lines:
            c.drawRightString(width - 35, y, rtl(line))
            y -= 27
        c.line(35, 65, width - 35, 65)
        c.drawCentredString(width / 2, 45, rtl("شكراً لثقتكم"))
        c.save()
        return target

    def export_pos_pdf(self, sale_id: int, output_path: str | Path) -> Path:
        require(self.actor, "receipts.export")
        with connect(self.database_path) as db:
            sale = db.execute(
                """SELECT s.*, cu.full_name, cu.phone, cp.receipt_number, cp.payment_method
                FROM cash_sales s JOIN customers cu ON cu.id=s.customer_id
                LEFT JOIN cash_sale_payments cp ON cp.sale_id=s.id
                WHERE s.id=? ORDER BY cp.id DESC LIMIT 1""", (sale_id,)
            ).fetchone()
            items = db.execute(
                "SELECT description,quantity,unit_price_da FROM cash_sale_items WHERE sale_id=?",
                (sale_id,),
            ).fetchall()
        if sale is None:
            raise ValueError("عملية البيع غير موجودة.")
        sale = dict(sale)
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        font_path = next((p for p in (Path("C:/Windows/Fonts/arial.ttf"), Path("C:/Windows/Fonts/tahoma.ttf")) if p.exists()), None)
        if font_path is None:
            raise RuntimeError("لم يتم العثور على خط عربي في Windows (Arial أو Tahoma).")
        pdfmetrics.registerFont(TTFont("ReceiptArabic", str(font_path)))
        def rtl(value):
            return get_display(arabic_reshaper.reshape(str(value)))
        c = canvas.Canvas(str(target), pagesize=A5)
        width, height = A5
        shop = SettingsService(self.database_path).all()
        c.setTitle(f"POS {sale['sale_number']}")
        c.setFont("ReceiptArabic", 13)
        c.drawCentredString(width/2, height-30, rtl(shop.get("shop_name") or "دفتر الأقساط"))
        c.setFont("ReceiptArabic", 16)
        c.drawCentredString(width/2, height-52, rtl("وصل بيع نقدي"))
        c.setFont("ReceiptArabic", 10)
        if shop.get("shop_phone"):
            c.drawRightString(width-35,height-68,rtl("الهاتف: "+shop["shop_phone"]))
        lines = [
            f"رقم البيع: {sale['sale_number']}",
            f"رقم الوصل: {sale['receipt_number'] or sale['sale_number']}",
            f"التاريخ: {sale['sale_date']}",
            f"الزبون: {sale['full_name']}",
            f"الهاتف: {sale.get('phone') or '-'}",
            "تفاصيل السلع:",
        ]
        y = height-92
        for line in lines:
            c.drawRightString(width-35,y,rtl(line)); y-=22
        for item in items:
            line=f"{item['description']} — {item['quantity']} × {item['unit_price_da']:,} دج"
            c.drawRightString(width-35,y,rtl(line)); y-=20
            if y<90:
                c.showPage(); c.setFont("ReceiptArabic",10); y=height-45
        c.setFont("ReceiptArabic",12)
        c.drawRightString(width-35,y-5,rtl(f"الإجمالي: {sale['total_da']:,} دج"))
        c.line(35,65,width-35,65); c.setFont("ReceiptArabic",10)
        c.drawCentredString(width/2,45,rtl("شكراً لثقتكم")); c.save()
        return target

