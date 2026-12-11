"""Warranty and after-sales tracking screen."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QLineEdit,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QMessageBox,QInputDialog,QComboBox,QDialog,QDialogButtonBox,QFormLayout,QDateEdit
from daftar_aqsat.core.local_time import local_today
from daftar_aqsat.core.permissions import can
from daftar_aqsat.core.labels import status_label
from daftar_aqsat.services.warranties import WarrantyService
from daftar_aqsat.database.connection import connect


class WarrantyDialog(QDialog):
    def __init__(self,items,parent=None):
        super().__init__(parent); self.setWindowTitle("تسجيل ضمان"); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        form=QFormLayout(self); self.item=QComboBox()
        for item in items:self.item.addItem(f'{item["contract_number"]} — {item["full_name"]} — {item["description"]}',item["id"])
        self.start=QDateEdit(); self.start.setCalendarPopup(True); self.start.setDate(local_today())
        self.end=QDateEdit(); self.end.setCalendarPopup(True); self.end.setDate(local_today().replace(year=local_today().year+1))
        self.provider=QLineEdit()
        form.addRow("العقد / المنتج",self.item); form.addRow("بداية الضمان",self.start); form.addRow("نهاية الضمان",self.end); form.addRow("الجهة الضامنة",self.provider)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); form.addRow(buttons)


class WarrantiesPage(QWidget):
    def __init__(self,database_path,actor=None,parent=None):
        super().__init__(parent); self.db=database_path; self.service=WarrantyService(database_path, actor=actor); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.actor = actor
        root=QVBoxLayout(self); title=QLabel("الضمان وخدمة ما بعد البيع"); title.setObjectName("pageTitle"); root.addWidget(title)
        bar=QHBoxLayout(); self.search=QLineEdit(); self.search.setPlaceholderText("بحث بالزبون أو العقد أو المنتج..."); self.search.textChanged.connect(self.refresh)
        add=QPushButton("تسجيل ضمان"); add.clicked.connect(self.add_warranty); update=QPushButton("تحديث حالة الضمان"); update.clicked.connect(self.update_status)
        add.setVisible(can(actor,"warranties.manage")); update.setVisible(can(actor,"warranties.manage"))
        bar.addWidget(self.search,1); bar.addWidget(add); bar.addWidget(update); root.addLayout(bar)
        self.table=QTableWidget(0,7); self.table.setHorizontalHeaderLabels(["العقد","الزبون","المنتج","الكمية","بداية الضمان","نهاية الضمان","الحالة"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); root.addWidget(self.table); self.refresh()

    def refresh(self,*_):
        rows=self.service.list(self.search.text()); self.table.setRowCount(len(rows))
        for i,x in enumerate(rows):
            vals=[x["contract_number"],x["full_name"],x["description"],x["quantity"],x["start_date"],x["end_date"],status_label(x["current_status"])]
            for j,v in enumerate(vals):
                cell=QTableWidgetItem(str(v)); cell.setData(Qt.ItemDataRole.UserRole,x["id"]); self.table.setItem(i,j,cell)

    def add_warranty(self):
        with connect(self.db) as db:
            items=db.execute("""SELECT ci.id,c.contract_number,cu.full_name,ci.description FROM contract_items ci
                JOIN contracts c ON c.id=ci.contract_id JOIN customers cu ON cu.id=c.customer_id ORDER BY ci.id DESC""").fetchall()
        if not items: QMessageBox.information(self,"لا توجد عقود","أنشئ عقداً أولاً."); return
        d=WarrantyDialog([dict(x) for x in items],self)
        if d.exec()!=QDialog.DialogCode.Accepted:return
        try:self.service.create(d.item.currentData(),d.start.date().toString("yyyy-MM-dd"),d.end.date().toString("yyyy-MM-dd"),d.provider.text()); self.refresh()
        except ValueError as e:QMessageBox.warning(self,"الضمان",str(e))

    def update_status(self):
        row=self.table.currentRow()
        if row<0:QMessageBox.information(self,"اختيار","حدد سجل ضمان."); return
        wid=self.table.item(row,0).data(Qt.ItemDataRole.UserRole)
        labels=["مطالبة ضمان","تم الحل","نشط","منتهي"]; val,ok=QInputDialog.getItem(self,"حالة الضمان","الحالة الجديدة:",labels,0,False)
        if not ok:return
        status={"مطالبة ضمان":"claimed","تم الحل":"resolved","نشط":"active","منتهي":"expired"}[val]
        try:self.service.update_status(wid,status); self.refresh()
        except ValueError as e:QMessageBox.warning(self,"الضمان",str(e))
