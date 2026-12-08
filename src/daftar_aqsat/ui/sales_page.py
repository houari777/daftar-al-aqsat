"""Cash POS and returns management screen."""
from PySide6.QtCore import Qt,QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QMessageBox,QComboBox,QDialog,QDialogButtonBox,QFormLayout,QSpinBox,QInputDialog,QFileDialog
from daftar_aqsat.services.sales import SalesService,SalesValidationError
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.database.connection import connect
from daftar_aqsat.services.receipts import ReceiptService


class SaleDialog(QDialog):
    def __init__(self,customers,products,parent=None):
        super().__init__(parent); self.setWindowTitle("عملية بيع نقدي"); self.setMinimumSize(680,500); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft); self.products=products
        root=QVBoxLayout(self); form=QFormLayout(); self.customer=QComboBox()
        for x in customers:self.customer.addItem(x.full_name+" — "+x.customer_code,x.id)
        self.method=QComboBox()
        for label,key in [("نقداً","cash"),("تحويل بنكي","bank_transfer"),("صك","cheque"),("أخرى","other")]:self.method.addItem(label,key)
        form.addRow("الزبون",self.customer); form.addRow("طريقة الدفع",self.method); root.addLayout(form)
        self.table=QTableWidget(0,3); self.table.setHorizontalHeaderLabels(["المنتج","الكمية","سعر الوحدة"]); self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); root.addWidget(self.table)
        row=QHBoxLayout(); add=QPushButton("إضافة صنف"); add.clicked.connect(self.add_line); remove=QPushButton("حذف الصنف"); remove.clicked.connect(lambda:self.table.removeRow(self.table.currentRow()) if self.table.currentRow()>=0 else None); row.addWidget(add); row.addWidget(remove); root.addLayout(row)
        self.add_line()
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); root.addWidget(buttons)

    def add_line(self):
        row=self.table.rowCount(); self.table.insertRow(row); combo=QComboBox()
        for p in self.products:combo.addItem(f'{p["name"]} — متوفر {p["quantity_on_hand"]}',p["id"])
        quantity=QSpinBox(); quantity.setRange(1,100000)
        price=QSpinBox(); price.setRange(0,2000000000); price.setSuffix(" دج")
        def update_price(index):
            product=next((p for p in self.products if p["id"]==combo.itemData(index)),None)
            if product:price.setValue(product["cash_price_da"])
        combo.currentIndexChanged.connect(update_price); update_price(combo.currentIndex())
        self.table.setCellWidget(row,0,combo); self.table.setCellWidget(row,1,quantity); self.table.setCellWidget(row,2,price)

    def items(self):
        result=[]
        for row in range(self.table.rowCount()):
            p=self.table.cellWidget(row,0); q=self.table.cellWidget(row,1); price=self.table.cellWidget(row,2)
            if p and q and price:result.append({"product_id":p.currentData(),"quantity":q.value(),"unit_price_da":price.value()})
        return result


class SalesPage(QWidget):
    def __init__(self,database_path,parent=None):
        super().__init__(parent); self.db=database_path; self.sales=SalesService(database_path); self.receipts=ReceiptService(database_path); self.customers=CustomerService(database_path); self.products=ProductService(database_path); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root=QVBoxLayout(self); title=QLabel("نقطة البيع النقدي والمرتجعات"); title.setObjectName("pageTitle"); root.addWidget(title)
        bar=QHBoxLayout(); add=QPushButton("＋ بيع جديد"); add.clicked.connect(self.new_sale); ret=QPushButton("إرجاع سلعة من البيع المحدد"); ret.clicked.connect(self.return_sale_item); receipt=QPushButton("طباعة وصل البيع"); receipt.clicked.connect(self.export_receipt); refresh=QPushButton("تحديث"); refresh.clicked.connect(self.refresh)
        bar.addWidget(add); bar.addWidget(ret); bar.addWidget(receipt); bar.addWidget(refresh); root.addLayout(bar)
        self.table=QTableWidget(0,6); self.table.setHorizontalHeaderLabels(["رقم البيع","التاريخ","الزبون","الإجمالي","المسترجع","الحالة"]); self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); root.addWidget(self.table); self.refresh()

    def refresh(self):
        rows=self.sales.list_sales(); self.table.setRowCount(len(rows))
        for i,x in enumerate(rows):
            vals=[x["sale_number"],x["sale_date"],x["full_name"],f'{x["total_da"]:,} دج',f'{x["refunded_da"]:,} دج',x["status"]]
            for j,v in enumerate(vals):
                cell=QTableWidgetItem(str(v)); cell.setData(Qt.ItemDataRole.UserRole,x["id"]); self.table.setItem(i,j,cell)

    def new_sale(self):
        customers=self.customers.list(); products=self.products.list()
        if not customers or not products:QMessageBox.information(self,"بيانات ناقصة","أضف زبوناً ومنتجاً أولاً."); return
        d=SaleDialog(customers,products,self)
        if d.exec()!=QDialog.DialogCode.Accepted:return
        try:
            sid=self.sales.create_sale(d.customer.currentData(),d.items(),d.method.currentData())
            self.refresh(); QMessageBox.information(self,"تم البيع",f"تم تسجيل البيع رقم #{sid} وتحديث المخزون.")
        except (SalesValidationError,ValueError) as e:QMessageBox.warning(self,"تعذر البيع",str(e))

    def export_receipt(self):
        row=self.table.currentRow()
        if row<0:QMessageBox.information(self,'اختيار بيع','حدد عملية البيع أولاً.'); return
        sale_id=self.table.item(row,0).data(Qt.ItemDataRole.UserRole)
        sale=next((x for x in self.sales.list_sales() if x['id']==sale_id),None)
        if sale is None:return
        path,_=QFileDialog.getSaveFileName(self,'حفظ وصل البيع',sale['sale_number']+'.pdf','PDF (*.pdf)')
        if not path:return
        try:
            output=self.receipts.export_pos_pdf(sale_id,path)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(output.resolve())))
        except Exception as exc:QMessageBox.critical(self,'تعذر إنشاء الوصل',str(exc))

    def return_sale_item(self):
        row=self.table.currentRow()
        if row<0:QMessageBox.information(self,"اختيار بيع","حدد عملية البيع."); return
        sale_id=self.table.item(row,0).data(Qt.ItemDataRole.UserRole); items=self.sales.sale_items(sale_id)
        available=[x for x in items if x["remaining_qty"]>0]
        if not available:QMessageBox.information(self,"لا توجد سلع","تم إرجاع جميع أصناف هذا البيع."); return
        labels=[f'{x["description"]} — المتبقي {x["remaining_qty"]} — {x["unit_price_da"]:,} دج' for x in available]
        label,ok=QInputDialog.getItem(self,"اختيار السلعة","اختر السلعة المراد إرجاعها:",labels,0,False)
        if not ok:return
        item=available[labels.index(label)]
        qty,ok=QInputDialog.getInt(self,"كمية الإرجاع","الكمية:",1,1,item["remaining_qty"])
        if not ok:return
        methods=["نقداً","تحويل بنكي","صك","أخرى"]; method,ok=QInputDialog.getItem(self,"طريقة رد المبلغ","اختر الطريقة:",methods,0,False)
        if not ok:return
        key={"نقداً":"cash","تحويل بنكي":"bank_transfer","صك":"cheque","أخرى":"other"}[method]
        try:
            self.sales.return_item(item["id"],qty,key)
            self.refresh(); QMessageBox.information(self,"تم الإرجاع",f"تم تسجيل إرجاع {qty} وحدة بقيمة {qty*item['unit_price_da']:,} دج.")
        except (SalesValidationError,ValueError) as e:QMessageBox.warning(self,"تعذر الإرجاع",str(e))
