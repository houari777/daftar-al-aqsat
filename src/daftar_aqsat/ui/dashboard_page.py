"""Live dashboard metrics from the local database."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget,QVBoxLayout,QGridLayout,QLabel,QFrame,QPushButton
from daftar_aqsat.database.connection import connect


class DashboardPage(QWidget):
    def __init__(self,database_path,parent=None):
        super().__init__(parent); self.db=database_path; self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root=QVBoxLayout(self); title=QLabel("لوحة القيادة"); title.setObjectName("pageTitle"); root.addWidget(title)
        self.grid=QGridLayout(); root.addLayout(self.grid)
        refresh=QPushButton("تحديث المؤشرات"); refresh.clicked.connect(self.refresh); root.addWidget(refresh)
        root.addStretch(1); self.refresh()

    def refresh(self):
        with connect(self.db) as db:
            metrics=[
                ("العقود النشطة",db.execute("SELECT COUNT(*) FROM contracts WHERE status='active'").fetchone()[0]),
                ("تحصيلات اليوم",db.execute("SELECT (SELECT COALESCE(SUM(amount_da),0) FROM payments WHERE date(payment_date)=date('now','localtime')) + (SELECT COALESCE(SUM(amount_da),0) FROM cash_sale_payments WHERE date(payment_date)=date('now','localtime'))").fetchone()[0]),
                ("الأقساط المتأخرة",db.execute("SELECT COUNT(*) FROM installments i JOIN contracts c ON c.id=i.contract_id WHERE c.status='active' AND i.status NOT IN ('paid','waived') AND i.due_date<date('now','localtime')").fetchone()[0]),
                ("قيمة المخزون بسعر الشراء",db.execute("SELECT COALESCE(SUM(quantity_on_hand*purchase_price_da),0) FROM products WHERE active=1").fetchone()[0]),
                ("ديون الموردين",db.execute("SELECT COALESCE(SUM(total_da-paid_da),0) FROM purchases").fetchone()[0]),
                ("عدد الزبائن",db.execute("SELECT COUNT(*) FROM customers").fetchone()[0]),
                ("عدد المنتجات",db.execute("SELECT COUNT(*) FROM products WHERE active=1").fetchone()[0]),
                ("الدفعات النقدية اليوم",db.execute("SELECT (SELECT COALESCE(SUM(amount_da),0) FROM payments WHERE payment_method='cash' AND date(payment_date)=date('now','localtime')) + (SELECT COALESCE(SUM(amount_da),0) FROM cash_sale_payments WHERE payment_method='cash' AND date(payment_date)=date('now','localtime'))").fetchone()[0]),
            ]
        while self.grid.count():
            item=self.grid.takeAt(0)
            if item.widget(): item.widget().deleteLater()
        for i,(label,value) in enumerate(metrics):
            card=QFrame(); card.setObjectName("metricCard"); layout=QVBoxLayout(card)
            name=QLabel(label); name.setObjectName("muted")
            val=QLabel(f"{value:,}" + (" دج" if "تحصيل" in label or "قيمة" in label or "ديون" in label else ""))
            val.setObjectName("pageTitle"); layout.addWidget(name); layout.addWidget(val)
            self.grid.addWidget(card,i//2,i%2)
