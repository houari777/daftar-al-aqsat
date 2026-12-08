"""Supplier accounts, purchase invoices and payables screen."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QLineEdit,QTableWidget,
    QTableWidgetItem,QHeaderView,QAbstractItemView,QMessageBox,QInputDialog,
    QComboBox,QDialog,QDialogButtonBox,QFormLayout,QSpinBox
)
from daftar_aqsat.services.purchases import SupplierService, PurchaseService, PurchaseValidationError
from daftar_aqsat.services.products import ProductService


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
        super().__init__(parent); self.setWindowTitle("فاتورة شراء"); self.setMinimumWidth(450); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        form=QFormLayout(self)
        self.supplier=QComboBox()
        for s in suppliers: self.supplier.addItem(s["name"],s["id"])
        self.product=QComboBox()
        for p in products: self.product.addItem(f'{p["name"]} (المخزون {p["quantity_on_hand"]})',p["id"])
        self.quantity=QSpinBox(); self.quantity.setRange(1,100000); self.quantity.setValue(1)
        self.cost=QSpinBox(); self.cost.setRange(0,2000000000); self.cost.setSuffix(" دج")
        self.paid=QSpinBox(); self.paid.setRange(0,2000000000); self.paid.setSuffix(" دج")
        self.invoice=QLineEdit(); self.notes=QLineEdit()
        self.method=QComboBox()
        for label,key in [("نقداً","cash"),("تحويل بنكي","bank_transfer"),("صك","cheque"),("أخرى","other")]: self.method.addItem(label,key)
        form.addRow("المورد",self.supplier); form.addRow("المنتج",self.product)
        form.addRow("الكمية",self.quantity); form.addRow("تكلفة الوحدة",self.cost)
        form.addRow("المبلغ المدفوع",self.paid); form.addRow("رقم الفاتورة",self.invoice)
        form.addRow("طريقة الدفع",self.method); form.addRow("ملاحظات",self.notes)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); form.addRow(buttons)


class SuppliersPage(QWidget):
    def __init__(self,database_path,parent=None):
        super().__init__(parent); self.suppliers=SupplierService(database_path); self.purchases=PurchaseService(database_path); self.products=ProductService(database_path)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root=QVBoxLayout(self); title=QLabel("الموردون والمشتريات وديون الموردين"); title.setObjectName("pageTitle"); root.addWidget(title)
        bar=QHBoxLayout(); self.search=QLineEdit(); self.search.setPlaceholderText("بحث عن مورد..."); self.search.textChanged.connect(self.refresh)
        add=QPushButton("إضافة مورد"); add.clicked.connect(self.add_supplier)
        purchase=QPushButton("فاتورة شراء جديدة"); purchase.clicked.connect(self.add_purchase)
        pay=QPushButton("تسديد دين المورد"); pay.clicked.connect(self.pay_supplier)
        bar.addWidget(self.search,1); bar.addWidget(add); bar.addWidget(purchase); bar.addWidget(pay); root.addLayout(bar)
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
        try:
            self.purchases.create(d.supplier.currentData(),[{"product_id":d.product.currentData(),"quantity":d.quantity.value(),"unit_cost_da":d.cost.value()}],
                d.invoice.text(),paid_da=d.paid.value(),notes=d.notes.text(),payment_method=d.method.currentData())
            self.refresh()
        except (PurchaseValidationError,ValueError) as e:QMessageBox.warning(self,"فاتورة الشراء",str(e))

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
        try:self.purchases.pay(purchase_id,amount,method); self.refresh(); QMessageBox.information(self,"تم","تم تسجيل تسديد المورد.")
        except (PurchaseValidationError,ValueError) as e:QMessageBox.warning(self,"تعذر التسديد",str(e))
