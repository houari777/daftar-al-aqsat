"""Supplier accounts, purchase invoices and payables screen."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QLineEdit,QTableWidget,
    QTableWidgetItem,QHeaderView,QAbstractItemView,QMessageBox,QInputDialog,
    QComboBox,QDialog,QDialogButtonBox,QFormLayout,QSpinBox
)
from daftar_aqsat.core.permissions import can
from daftar_aqsat.database.connection import connect
from daftar_aqsat.services.reversals import ReversalService
from daftar_aqsat.core.labels import payment_method_label
from daftar_aqsat.ui.components import confirm_summary
from daftar_aqsat.ui.reversal_dialog import ask_reversal_reason
from daftar_aqsat.services.purchases import SupplierService, PurchaseService, PurchaseValidationError
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.ui.operations_dialogs import PurchaseReturnDialog


class SupplierDialog(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent); self.setWindowTitle("إضافة مورد"); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        form=QFormLayout(self)
        self.name=QLineEdit(); self.phone=QLineEdit(); self.address=QLineEdit(); self.notes=QLineEdit()
        form.addRow("اسم المورد *",self.name); form.addRow("الهاتف",self.phone)
        form.addRow("العنوان",self.address); form.addRow("ملاحظات",self.notes)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); form.addRow(buttons)


class PurchaseDialog(QDialog):
    def __init__(self,suppliers,products,parent=None):
        super().__init__(parent); self.setWindowTitle("فاتورة شراء"); self.setMinimumSize(700,520); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.products=products
        form=QVBoxLayout(self)
        top=QFormLayout(); self.supplier=QComboBox()
        for s in suppliers:self.supplier.addItem(s["name"],s["id"])
        self.invoice=QLineEdit(); self.paid=QSpinBox(); self.paid.setRange(0,2000000000); self.paid.setSuffix(" دج")
        self.method=QComboBox()
        for label,key in [("نقداً","cash"),("تحويل بنكي","bank_transfer"),("صك","cheque"),("أخرى","other")]:self.method.addItem(label,key)
        self.notes=QLineEdit()
        top.addRow("المورد",self.supplier); top.addRow("رقم الفاتورة",self.invoice)
        top.addRow("المبلغ المدفوع",self.paid); top.addRow("طريقة الدفع",self.method); top.addRow("ملاحظات",self.notes)
        form.addLayout(top)
        form.addWidget(QLabel("بنود الفاتورة — يمكن إضافة عدة منتجات"))
        self.lines=QTableWidget(0,3); self.lines.setProperty("editableTable",True); self.lines.setHorizontalHeaderLabels(["المنتج","الكمية","تكلفة الوحدة"])
        self.lines.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); form.addWidget(self.lines)
        buttons_row=QHBoxLayout(); add=QPushButton("＋ إضافة صنف"); add.clicked.connect(self.add_line)
        remove=QPushButton("حذف الصنف المحدد"); remove.clicked.connect(self.remove_line)
        buttons_row.addWidget(add); buttons_row.addWidget(remove); form.addLayout(buttons_row)
        self.add_line()
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); form.addWidget(buttons)

    def add_line(self):
        row=self.lines.rowCount(); self.lines.insertRow(row)
        product=QComboBox()
        for p in self.products:product.addItem(p["name"],p["id"])
        quantity=QSpinBox(); quantity.setRange(1,100000); quantity.setValue(1)
        cost=QSpinBox(); cost.setRange(0,2000000000); cost.setSuffix(" دج")
        self.lines.setCellWidget(row,0,product); self.lines.setCellWidget(row,1,quantity); self.lines.setCellWidget(row,2,cost)

    def remove_line(self):
        row=self.lines.currentRow()
        if row>=0:self.lines.removeRow(row)

    def items(self):
        result=[]
        for row in range(self.lines.rowCount()):
            product=self.lines.cellWidget(row,0); quantity=self.lines.cellWidget(row,1); cost=self.lines.cellWidget(row,2)
            if product and quantity and cost:
                result.append({"product_id":product.currentData(),"quantity":quantity.value(),"unit_cost_da":cost.value()})
        return result


class SuppliersPage(QWidget):
    def __init__(self,database_path,actor=None,parent=None):
        super().__init__(parent); self.suppliers=SupplierService(database_path, actor=actor); self.purchases=PurchaseService(database_path, actor=actor); self.products=ProductService(database_path, actor=actor)
        self.actor = actor
        self.database_path = database_path
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root=QVBoxLayout(self); title=QLabel("الموردون والمشتريات وديون الموردين"); title.setObjectName("pageTitle"); root.addWidget(title)
        bar=QHBoxLayout(); self.search=QLineEdit(); self.search.setPlaceholderText("بحث عن مورد..."); self.search.textChanged.connect(self.refresh)
        add=QPushButton("إضافة مورد"); add.clicked.connect(self.add_supplier)
        purchase=QPushButton("فاتورة شراء جديدة"); purchase.clicked.connect(self.add_purchase)
        pay=QPushButton("تسديد دين المورد"); pay.clicked.connect(self.pay_supplier)
        rev=QPushButton('عكس تسديد'); rev.clicked.connect(self.reverse_payment); rev.setVisible(can(actor,'reversals.create'))
        pret=QPushButton('مرتجع شراء للمورد'); pret.clicked.connect(self.return_purchase); pret.setVisible(can(actor,'purchase_returns.create'))
        bar.addWidget(self.search,1); bar.addWidget(add); bar.addWidget(purchase); bar.addWidget(pay); bar.addWidget(pret); bar.addWidget(rev); root.addLayout(bar)
        root.addWidget(QLabel("حسابات الموردين"))
        self.supplier_table=QTableWidget(0,4); self.supplier_table.setHorizontalHeaderLabels(["المورد","الهاتف","العنوان","الدين المتبقي"])
        self.supplier_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); self.supplier_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.supplier_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        root.addWidget(self.supplier_table,1)
        root.addWidget(QLabel("فواتير الشراء"))
        self.invoice_table=QTableWidget(0,6); self.invoice_table.setHorizontalHeaderLabels(["رقم الفاتورة","المورد","التاريخ","الإجمالي","المدفوع","المتبقي"])
        self.invoice_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); self.invoice_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.invoice_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        root.addWidget(self.invoice_table,2); self.refresh()

    def refresh(self,*_):
        suppliers=self.suppliers.list(self.search.text()); self.supplier_table.setRowCount(len(suppliers))
        for i,s in enumerate(suppliers):
            for j,v in enumerate([s["name"],s.get("phone") or "—",s.get("address") or "—",f'{s["balance_da"]:,} دج']):
                cell=QTableWidgetItem(str(v)); cell.setData(Qt.ItemDataRole.UserRole,s["id"]); self.supplier_table.setItem(i,j,cell)
        invoices=self.purchases.list(); self.invoice_table.setRowCount(len(invoices))
        for i,p in enumerate(invoices):
            vals=[p.get("invoice_number") or f'#{p["id"]}',p["supplier_name"],p["purchase_date"],f'{p["total_da"]:,} دج',f'{p["paid_total_da"]:,} دج',f'{p["balance_da"]:,} دج']
            for j,v in enumerate(vals):
                cell=QTableWidgetItem(str(v)); cell.setData(Qt.ItemDataRole.UserRole,p["id"]); self.invoice_table.setItem(i,j,cell)

    def add_supplier(self):
        d=SupplierDialog(self)
        if d.exec()!=QDialog.DialogCode.Accepted:return
        try:self.suppliers.create(d.name.text(),d.phone.text(),d.address.text(),d.notes.text()); self.refresh()
        except ValueError as e:QMessageBox.warning(self,"المورد",str(e))

    def add_purchase(self):
        suppliers=self.suppliers.list(); products=self.products.list()
        if not suppliers or not products:
            QMessageBox.information(self,"بيانات ناقصة","أضف مورداً ومنتجاً قبل تسجيل فاتورة الشراء."); return
        d=PurchaseDialog(suppliers,products,self)
        if d.exec()!=QDialog.DialogCode.Accepted:return
        items=d.items(); total=sum(i['quantity']*i['unit_cost_da'] for i in items)
        if not confirm_summary(self,"تأكيد فاتورة الشراء",
                f"المورد: {d.supplier.currentText()}\nعدد الأصناف: {len(items)}\n"
                f"إجمالي الفاتورة: {total:,} دج — المدفوع الآن: {d.paid.value():,} دج "
                f"({payment_method_label(d.method.currentData())})\n"
                f"الدين المتبقي: {total-d.paid.value():,} دج",
                "تسجيل الفاتورة"):return
        try:
            self.purchases.create(d.supplier.currentData(),d.items(),
                d.invoice.text(),paid_da=d.paid.value(),notes=d.notes.text(),payment_method=d.method.currentData())
            self.refresh()
        except (PurchaseValidationError,ValueError) as e:QMessageBox.warning(self,"فاتورة الشراء",str(e))

    def reverse_payment(self):
        row=self.invoice_table.currentRow()
        if row<0:QMessageBox.information(self,"اختيار فاتورة","حدد فاتورة المورد أولاً."); return
        purchase_id=self.invoice_table.item(row,0).data(Qt.ItemDataRole.UserRole)
        with connect(self.purchases.database_path) as db:
            payments=[dict(x) for x in db.execute("SELECT * FROM supplier_payments WHERE purchase_id=? AND is_reversal=0 ORDER BY id DESC",(purchase_id,))]
        if not payments:QMessageBox.information(self,"لا تسديدات","لا يوجد تسديد قابل للعكس على هذه الفاتورة."); return
        labels=[f'{x["receipt_number"]} — {x["amount_da"]:,} دج — {x["payment_date"]}' for x in payments]
        label,ok=QInputDialog.getItem(self,"اختيار تسديد","اختر التسديد المراد عكسه:",labels,0,False)
        if not ok:return
        target=payments[labels.index(label)]
        reason=ask_reversal_reason(self,"عكس تسديد مورد",f"عكس تسديد {target['amount_da']:,} دج وإعادة الدين")
        if reason is None:return
        try:
            ReversalService(self.purchases.database_path,actor=self.actor).reverse_supplier_payment(target["id"],reason)
            self.refresh(); QMessageBox.information(self,"تم العكس","عُكس التسديد بقيد مقابل وعاد الدين.")
        except Exception as exc:QMessageBox.warning(self,"تعذر العكس",str(exc))

    def return_purchase(self):
        row=self.invoice_table.currentRow()
        if row<0:QMessageBox.information(self,"اختيار فاتورة","حدد فاتورة الشراء المراد إرجاع بنود منها أولاً."); return
        purchase_id=self.invoice_table.item(row,0).data(Qt.ItemDataRole.UserRole)
        try:
            dialog=PurchaseReturnDialog(self.database_path,actor=self.actor,purchase_id=purchase_id,parent=self)
        except Exception as exc:
            QMessageBox.warning(self,"مرتجع الشراء",str(exc)); return
        if dialog.exec()==QDialog.DialogCode.Accepted:
            self.refresh()

    def pay_supplier(self):
        row=self.invoice_table.currentRow()
        if row<0:QMessageBox.information(self,"اختيار فاتورة","حدد فاتورة المورد أولاً."); return
        purchase_id=self.invoice_table.item(row,0).data(Qt.ItemDataRole.UserRole)
        invoice=next((x for x in self.purchases.list() if x["id"]==purchase_id),None)
        if not invoice or invoice["balance_da"]<=0:QMessageBox.information(self,"لا يوجد دين","الفاتورة مسددة بالكامل."); return
        amount,ok=QInputDialog.getInt(self,"تسديد المورد",f'المتبقي {invoice["balance_da"]:,} دج — مبلغ التسديد:',invoice["balance_da"],1,invoice["balance_da"])
        if not ok:return
        labels=["نقداً","تحويل بنكي","صك","أخرى"]; label,ok=QInputDialog.getItem(self,"طريقة الدفع","اختر طريقة الدفع:",labels,0,False)
        if not ok:return
        method={"نقداً":"cash","تحويل بنكي":"bank_transfer","صك":"cheque","أخرى":"other"}[label]
        if not confirm_summary(self,"تأكيد تسديد المورد",
                f"المبلغ: {amount:,} دج — {label}\n"
                f"المتبقي بعد التسديد: {invoice['balance_da']-amount:,} دج",
                "تسجيل التسديد"):return
        try:self.purchases.pay(purchase_id,amount,method); self.refresh(); QMessageBox.information(self,"تم","تم تسجيل تسديد المورد.")
        except (PurchaseValidationError,ValueError) as e:QMessageBox.warning(self,"تعذر التسديد",str(e))
