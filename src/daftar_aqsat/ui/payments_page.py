"""Payment ledger and receipt reprint screen."""
from PySide6.QtCore import Qt,QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QLineEdit,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QMessageBox,QFileDialog
from daftar_aqsat.services.payments import PaymentService
from daftar_aqsat.services.receipts import ReceiptService


class PaymentsPage(QWidget):
    def __init__(self,database_path,parent=None):
        super().__init__(parent); self.payments=PaymentService(database_path); self.receipts=ReceiptService(database_path); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root=QVBoxLayout(self); title=QLabel("سجل التحصيلات والوصولات"); title.setObjectName("pageTitle"); root.addWidget(title)
        bar=QHBoxLayout(); self.search=QLineEdit(); self.search.setPlaceholderText("بحث برقم الوصل أو الزبون أو العقد..."); self.search.textChanged.connect(self.refresh)
        refresh=QPushButton("تحديث"); refresh.clicked.connect(self.refresh); export=QPushButton("طباعة / حفظ الوصل المحدد"); export.clicked.connect(self.export_receipt)
        bar.addWidget(self.search,1); bar.addWidget(refresh); bar.addWidget(export); root.addLayout(bar)
        self.table=QTableWidget(0,7); self.table.setHorizontalHeaderLabels(["رقم الوصل","التاريخ","الزبون","العقد","القسط","طريقة الدفع","المبلغ"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); root.addWidget(self.table); self.refresh()

    def refresh(self,*_):
        rows=self.payments.list(self.search.text()); self.table.setRowCount(len(rows))
        methods={"cash":"نقداً","bank_transfer":"تحويل بنكي","cheque":"صك","other":"أخرى"}
        for i,p in enumerate(rows):
            vals=[p["receipt_number"],p["payment_date"],p["full_name"],p.get("contract_number") or "—",p.get("installment_no") or "مقدم",methods.get(p["payment_method"],p["payment_method"]),f'{p["amount_da"]:,} دج']
            for j,v in enumerate(vals):
                cell=QTableWidgetItem(str(v)); cell.setData(Qt.ItemDataRole.UserRole,p["id"]); self.table.setItem(i,j,cell)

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
