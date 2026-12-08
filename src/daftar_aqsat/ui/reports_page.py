"""Reports export screen."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QFileDialog,QMessageBox
from daftar_aqsat.services.reports import ReportService


class ReportsPage(QWidget):
    def __init__(self,database_path,parent=None):
        super().__init__(parent); self.service=ReportService(database_path); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root=QVBoxLayout(self); title=QLabel("التقارير والتصدير"); title.setObjectName("pageTitle"); root.addWidget(title)
        info=QLabel("صدّر تقارير Excel محلية للمخزون والأقساط والمتأخرات وأرصدة الموردين."); info.setWordWrap(True); root.addWidget(info)
        for label,fn in [
            ("تقرير المخزون",self.service.inventory),
            ("تقرير جميع الأقساط غير المسددة",lambda p:self.service.installments(p,False)),
            ("تقرير الأقساط المتأخرة",lambda p:self.service.installments(p,True)),
            ("تقرير ديون الموردين",self.service.supplier_balances),
            ("تقرير المبيعات النقدية والمرتجعات",self.service.cash_sales),
            ("تقرير إغلاقات الصندوق والفروقات",self.service.cash_sessions),
        ]:
            btn=QPushButton(label); btn.clicked.connect(lambda checked=False,f=fn,n=label:self.export(f,n)); root.addWidget(btn)
        root.addStretch(1)

    def export(self,fn,title):
        path,_=QFileDialog.getSaveFileName(self,"حفظ التقرير",title+".xlsx","Excel (*.xlsx)")
        if not path:return
        try:
            result=fn(path); QMessageBox.information(self,"تم التصدير",f"تم حفظ التقرير:\n{result}")
        except Exception as exc: QMessageBox.critical(self,"فشل التصدير",str(exc))
