"""Cash POS and returns management screen."""
from PySide6.QtCore import Qt,QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QMessageBox,QComboBox,QDialog,QDialogButtonBox,QFormLayout,QSpinBox,QInputDialog,QFileDialog,QCheckBox,QLineEdit
from daftar_aqsat.services.sales import SalesService,SalesValidationError
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.database.connection import connect
from daftar_aqsat.core.permissions import can
from daftar_aqsat.services.receipts import ReceiptService
from daftar_aqsat.services.reversals import ReversalService
from daftar_aqsat.core.labels import payment_method_label, status_label
from daftar_aqsat.ui.components import confirm_summary
from daftar_aqsat.ui.reversal_dialog import ask_reversal_reason
from daftar_aqsat.ui.operations_dialogs import ExchangeDialog


class SaleDialog(QDialog):
    def __init__(self,customers,products,parent=None,can_approve_discount=True):
        super().__init__(parent); self.setWindowTitle("عملية بيع نقدي"); self.setMinimumSize(680,500); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft); self.products=products
        root=QVBoxLayout(self); form=QFormLayout(); self.customer=QComboBox()
        for x in customers:self.customer.addItem(x.full_name+" — "+x.customer_code,x.id)
        self.method=QComboBox()
        for label,key in [("نقداً","cash"),("تحويل بنكي","bank_transfer"),("صك","cheque"),("أخرى","other")]:self.method.addItem(label,key)
        form.addRow("الزبون",self.customer); form.addRow("طريقة الدفع",self.method)
        self.discount_approved=QCheckBox("اعتماد خصم (سعر صفر أو أقل من التكلفة)")
        self.discount_reason=QLineEdit(); self.discount_reason.setPlaceholderText("سبب اعتماد الخصم (إلزامي عند الاعتماد)")
        self.discount_approved.setVisible(can_approve_discount); self.discount_reason.setVisible(can_approve_discount)
        form.addRow(self.discount_approved); form.addRow("سبب الخصم",self.discount_reason); root.addLayout(form)
        self.table=QTableWidget(0,3); self.table.setProperty("editableTable",True); self.table.setHorizontalHeaderLabels(["المنتج","الكمية","سعر الوحدة"]); self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); root.addWidget(self.table)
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
    def __init__(self,database_path,actor=None,parent=None):
        super().__init__(parent); self.db=database_path; self.sales=SalesService(database_path, actor=actor); self.receipts=ReceiptService(database_path, actor=actor); self.customers=CustomerService(database_path, actor=actor); self.products=ProductService(database_path, actor=actor); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.actor = actor
        root=QVBoxLayout(self); title=QLabel("نقطة البيع النقدي والمرتجعات"); title.setObjectName("pageTitle"); root.addWidget(title)
        bar=QHBoxLayout(); add=QPushButton("＋ بيع جديد"); add.clicked.connect(self.new_sale); ret=QPushButton("إرجاع سلعة من البيع المحدد"); ret.clicked.connect(self.return_sale_item); receipt=QPushButton("طباعة وصل البيع"); receipt.clicked.connect(self.export_receipt); refresh=QPushButton("تحديث"); refresh.clicked.connect(self.refresh)
        rev=QPushButton('عكس البيع المحدد'); rev.clicked.connect(self.reverse_sale); rev.setVisible(can(actor,'reversals.create'))
        revret=QPushButton('عكس مرتجع'); revret.clicked.connect(self.reverse_return); revret.setVisible(can(actor,'reversals.create'))
        exchange=QPushButton("استبدال منتج"); exchange.clicked.connect(self.exchange_product); exchange.setVisible(can(actor,'exchanges.create'))
        bar.addWidget(add); bar.addWidget(ret); bar.addWidget(exchange); bar.addWidget(receipt); bar.addWidget(rev); bar.addWidget(revret); bar.addWidget(refresh); root.addLayout(bar)
        self.table=QTableWidget(0,6); self.table.setHorizontalHeaderLabels(["رقم البيع","التاريخ","الزبون","الإجمالي","المسترجع","الحالة"]); self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); root.addWidget(self.table); self.refresh()

    def refresh(self):
        rows=self.sales.list_sales(); self.table.setRowCount(len(rows))
        for i,x in enumerate(rows):
            vals=[x["sale_number"],x["sale_date"],x["full_name"],f'{x["total_da"]:,} دج',f'{x["refunded_da"]:,} دج',status_label(x["status"])]
            for j,v in enumerate(vals):
                cell=QTableWidgetItem(str(v)); cell.setData(Qt.ItemDataRole.UserRole,x["id"]); self.table.setItem(i,j,cell)

    def new_sale(self):
        customers=self.customers.list(); products=self.products.list()
        if not customers or not products:QMessageBox.information(self,"بيانات ناقصة","أضف زبوناً ومنتجاً أولاً."); return
        d=SaleDialog(customers,products,self,can_approve_discount=can(self.actor,'sales.discount_approve'))
        if d.exec()!=QDialog.DialogCode.Accepted:return
        items=d.items(); total=sum(i['quantity']*i['unit_price_da'] for i in items)
        if not confirm_summary(self,"تأكيد البيع النقدي",
                f"عدد الأصناف: {len(items)}\nالإجمالي: {total:,} دج\n"
                f"طريقة الدفع: {payment_method_label(d.method.currentData())}",
                "تسجيل البيع"):return
        try:
            sid=self.sales.create_sale(d.customer.currentData(),d.items(),d.method.currentData(),discount_approved=d.discount_approved.isChecked(),discount_reason=d.discount_reason.text())
            self.refresh(); QMessageBox.information(self,"تم البيع",f"تم تسجيل البيع رقم #{sid} وتحديث المخزون.")
        except (SalesValidationError,ValueError) as e:QMessageBox.warning(self,"تعذر البيع",str(e))

    def exchange_product(self):
        # Tie the exchange to the selected sale when there is one; the
        # dialog also works standalone for a walk-in exchange.
        sale_id=None; customer_id=None
        row=self.table.currentRow()
        if row>=0:
            sale_id=self.table.item(row,0).data(Qt.ItemDataRole.UserRole)
            sale=next((x for x in self.sales.list_sales() if x['id']==sale_id),None)
            if sale is not None:
                customer_id=sale.get('customer_id')
                if sale.get('status')=='cancelled':
                    QMessageBox.information(self,"بيع ملغي","لا استبدال على بيع ملغي/معكوس؛ حدد بيعًا آخر أو ألغِ التحديد.")
                    return
        dialog=ExchangeDialog(self.db,actor=self.actor,parent=self,customer_id=customer_id,sale_id=sale_id)
        if dialog.exec()==QDialog.DialogCode.Accepted:
            self.refresh()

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

    def reverse_sale(self):
        row=self.table.currentRow()
        if row<0:QMessageBox.information(self,"اختيار بيع","حدد عملية البيع."); return
        sale_id=self.table.item(row,0).data(Qt.ItemDataRole.UserRole)
        reason=ask_reversal_reason(self,"عكس بيع نقدي",f"عكس البيع {self.table.item(row,0).text()} بقيمة {self.table.item(row,3).text()} وإعادة المخزون")
        if reason is None:return
        try:
            ReversalService(self.db,actor=self.actor).reverse_cash_sale(sale_id,reason)
            self.refresh(); QMessageBox.information(self,"تم العكس","أُلغي البيع بقيد مقابل وعاد المخزون.")
        except Exception as exc:QMessageBox.warning(self,"تعذر العكس",str(exc))

    def reverse_return(self):
        row=self.table.currentRow()
        if row<0:QMessageBox.information(self,"اختيار بيع","حدد عملية البيع."); return
        sale_id=self.table.item(row,0).data(Qt.ItemDataRole.UserRole)
        with connect(self.db) as db:
            returns=[dict(x) for x in db.execute("SELECT * FROM cash_sale_returns WHERE sale_id=? AND is_reversal=0 ORDER BY id DESC",(sale_id,))]
        if not returns:QMessageBox.information(self,"لا مرتجعات","لا يوجد مرتجع قابل للعكس على هذا البيع."); return
        labels=[f'مرتجع #{x["id"]} — {x["refund_amount_da"]:,} دج — {x["return_date"]}' for x in returns]
        label,ok=QInputDialog.getItem(self,"اختيار مرتجع","اختر المرتجع المراد عكسه:",labels,0,False)
        if not ok:return
        target=returns[labels.index(label)]
        reason=ask_reversal_reason(self,"عكس مرتجع",f"عكس مرتجع بقيمة {target['refund_amount_da']:,} دج وإعادة خصم المخزون")
        if reason is None:return
        try:
            ReversalService(self.db,actor=self.actor).reverse_cash_sale_return(target["id"],reason)
            self.refresh(); QMessageBox.information(self,"تم العكس","عُكس المرتجع بقيد مقابل موثق.")
        except Exception as exc:QMessageBox.warning(self,"تعذر العكس",str(exc))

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
        labels={"cash":"نقداً","bank_transfer":"تحويل بنكي","cheque":"صك","other":"أخرى"}
        original=self.sales.original_payment_method(sale_id)
        methods=list(labels.values())
        default=methods.index(labels[original]) if original in labels else 0
        method,ok=QInputDialog.getItem(self,"طريقة رد المبلغ","الطريقة الأصلية للبيع محددة افتراضياً:",methods,default,False)
        if not ok:return
        key={v:k for k,v in labels.items()}[method]
        override_confirmed=False; override_reason=""
        if original and key!=original and qty*item["unit_price_da"]>0:
            answer=QMessageBox.question(self,"تأكيد استثناء","طريقة الرد تختلف عن طريقة الدفع الأصلية. هل تؤكد هذا الاستثناء؟")
            if answer!=QMessageBox.StandardButton.Yes:return
            override_reason,ok=QInputDialog.getText(self,"سبب الاستثناء","وثّق سبب رد المبلغ بطريقة مختلفة:")
            if not ok or not override_reason.strip():return
            override_confirmed=True
        try:
            self.sales.return_item(item["id"],qty,key,refund_override_confirmed=override_confirmed,refund_override_reason=override_reason)
            self.refresh(); QMessageBox.information(self,"تم الإرجاع",f"تم تسجيل إرجاع {qty} وحدة بقيمة {qty*item['unit_price_da']:,} دج.")
        except (SalesValidationError,ValueError) as e:QMessageBox.warning(self,"تعذر الإرجاع",str(e))
