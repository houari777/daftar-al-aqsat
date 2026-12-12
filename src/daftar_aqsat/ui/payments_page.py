"""Payment ledger and receipt reprint screen."""
from PySide6.QtCore import Qt,QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QLineEdit,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QMessageBox,QFileDialog
from daftar_aqsat.services.payments import PaymentService
from daftar_aqsat.core.permissions import can
from daftar_aqsat.services.receipts import ReceiptService
from daftar_aqsat.services.reversals import ReversalService
from daftar_aqsat.core.labels import payment_method_label
from daftar_aqsat.ui.components import PaginationBar
from daftar_aqsat.ui.reversal_dialog import ask_reversal_reason


class PaymentsPage(QWidget):
    def __init__(self,database_path,actor=None,parent=None):
        super().__init__(parent); self.actor=actor; self.payments=PaymentService(database_path, actor=actor); self.receipts=ReceiptService(database_path, actor=actor); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root=QVBoxLayout(self); title=QLabel("سجل التحصيلات والوصولات"); title.setObjectName("pageTitle"); root.addWidget(title)
        bar=QHBoxLayout(); self._page=1; self.search=QLineEdit(); self.search.setPlaceholderText("بحث برقم الوصل أو الزبون أو العقد..."); self.search.textChanged.connect(self._search_changed)
        refresh=QPushButton("تحديث"); refresh.clicked.connect(self.refresh); export=QPushButton("طباعة / حفظ الوصل المحدد"); export.clicked.connect(self.export_receipt)
        reverse=QPushButton('عكس التحصيل المحدد'); reverse.clicked.connect(self.reverse_payment); reverse.setVisible(can(actor,'reversals.create'))
        bar.addWidget(self.search,1); bar.addWidget(refresh); bar.addWidget(export); bar.addWidget(reverse); root.addLayout(bar)
        self.table=QTableWidget(0,7); self.table.setHorizontalHeaderLabels(["رقم الوصل","التاريخ","الزبون","العقد","القسط","طريقة الدفع","المبلغ"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); root.addWidget(self.table)
        self.pagination=PaginationBar(); self.pagination.page_changed.connect(self._page_changed); root.addWidget(self.pagination); self.refresh()

    def _search_changed(self,*_):
        self._page=1; self.refresh()

    def _page_changed(self,page):
        self._page=page; self.refresh()

    def refresh(self,*_):
        result=self.payments.list_page(self.search.text(),self._page); self._page=result.page; rows=result.items; self.pagination.set_page(result); self.table.setRowCount(len(rows))
        for i,p in enumerate(rows):
            vals=[p["receipt_number"],p["payment_date"],p["full_name"],p.get("contract_number") or "—",p.get("installment_no") or "مقدم",payment_method_label(p["payment_method"]),f'{p["amount_da"]:,} دج']
            for j,v in enumerate(vals):
                cell=QTableWidgetItem(str(v)); cell.setData(Qt.ItemDataRole.UserRole,p["id"]); self.table.setItem(i,j,cell)

    def reverse_payment(self):
        row=self.table.currentRow()
        if row<0:QMessageBox.information(self,"اختيار تحصيل","حدد عملية قبض من الجدول."); return
        payment_id=self.table.item(row,0).data(Qt.ItemDataRole.UserRole)
        reason=ask_reversal_reason(self,"عكس تحصيل",f"عكس الوصل {self.table.item(row,0).text()} بقيمة {self.table.item(row,6).text()}")
        if reason is None:return
        try:
            ReversalService(self.payments.database_path,actor=self.actor).reverse_payment(payment_id,reason)
            self.refresh(); QMessageBox.information(self,"تم العكس","سُجّل قيد مقابل موثق وبقي السجل الأصلي.")
        except Exception as exc:QMessageBox.warning(self,"تعذر العكس",str(exc))

    def export_receipt(self):
        row=self.table.currentRow()
        if row<0:QMessageBox.information(self,"اختيار وصل","حدد عملية قبض من الجدول."); return
        payment_id=self.table.item(row,0).data(Qt.ItemDataRole.UserRole)
        receipt=self.receipts.get_payment(payment_id)
        path,_=QFileDialog.getSaveFileName(self,"حفظ وصل القبض",receipt["receipt_number"]+".pdf","PDF (*.pdf)")
        if not path:return
        try:
            output=self.receipts.export_pdf(payment_id,path)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(output.resolve())))
        except Exception as exc:QMessageBox.critical(self,"تعذر إنشاء الوصل",str(exc))
