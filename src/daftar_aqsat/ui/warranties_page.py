"""Warranty and after-sales tracking screen."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QLineEdit,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QMessageBox,QInputDialog,QComboBox,QDialog,QDialogButtonBox,QFormLayout,QDateEdit
from daftar_aqsat.core.local_time import local_today
from daftar_aqsat.core.permissions import can
from daftar_aqsat.core.labels import status_label
from daftar_aqsat.services.warranties import WarrantyService
from daftar_aqsat.services.operations import OperationsService
from daftar_aqsat.database.connection import connect
from daftar_aqsat.ui.operations_dialogs import (
    MaintenanceCreateDialog, MaintenancePartDialog, MaintenanceUpdateDialog,
)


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
        super().__init__(parent); self.db=database_path; self.service=WarrantyService(database_path, actor=actor); self.ops=OperationsService(database_path, actor=actor); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.actor = actor
        root=QVBoxLayout(self); title=QLabel("الضمان وخدمة ما بعد البيع"); title.setObjectName("pageTitle"); root.addWidget(title)
        bar=QHBoxLayout(); self.search=QLineEdit(); self.search.setPlaceholderText("بحث بالزبون أو العقد أو المنتج..."); self.search.textChanged.connect(self.refresh)
        add=QPushButton("تسجيل ضمان"); add.clicked.connect(self.add_warranty); update=QPushButton("تحديث حالة الضمان"); update.clicked.connect(self.update_status)
        add.setVisible(can(actor,"warranties.manage")); update.setVisible(can(actor,"warranties.manage"))
        bar.addWidget(self.search,1); bar.addWidget(add); bar.addWidget(update); root.addLayout(bar)
        self.table=QTableWidget(0,7); self.table.setHorizontalHeaderLabels(["العقد","الزبون","المنتج","الكمية","بداية الضمان","نهاية الضمان","الحالة"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); root.addWidget(self.table)
        self.alerts=QLabel(""); self.alerts.setWordWrap(True); root.addWidget(self.alerts)
        mtitle=QLabel("طلبات الصيانة"); mtitle.setObjectName("sectionTitle"); root.addWidget(mtitle)
        mbar=QHBoxLayout(); madd=QPushButton("طلب صيانة جديد"); madd.clicked.connect(self.add_maintenance)
        mstatus=QPushButton("تفاصيل وتحديث الصيانة"); mstatus.clicked.connect(self.update_maintenance)
        mpart=QPushButton("إضافة قطعة غيار"); mpart.clicked.connect(self.add_maintenance_part)
        madd.setVisible(can(actor,"maintenance.create")); mstatus.setVisible(can(actor,"maintenance.update")); mpart.setVisible(can(actor,"maintenance.update"))
        mbar.addWidget(madd); mbar.addWidget(mstatus); mbar.addWidget(mpart); mbar.addStretch(1); root.addLayout(mbar)
        self.mtable=QTableWidget(0,9); self.mtable.setHorizontalHeaderLabels(["الطلب","الزبون","المنتج","الرقم التسلسلي","الحالة","القطع (دج)","اليد العاملة (دج)","المحصل (دج)","الوعد بالتسليم"])
        self.mtable.doubleClicked.connect(self.update_maintenance)
        self.mtable.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); self.mtable.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.mtable.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); root.addWidget(self.mtable)
        self.refresh()

    def refresh(self,*_):
        rows=self.service.list(self.search.text()); self.table.setRowCount(len(rows))
        for i,x in enumerate(rows):
            vals=[x["contract_number"],x["full_name"],x["description"],x["quantity"],x["start_date"],x["end_date"],status_label(x["current_status"])]
            for j,v in enumerate(vals):
                cell=QTableWidgetItem(str(v)); cell.setData(Qt.ItemDataRole.UserRole,x["id"]); self.table.setItem(i,j,cell)
        if hasattr(self,"mtable"): self.refresh_maintenance()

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


    def refresh_maintenance(self):
        try:
            alerts=self.ops.warranty_alerts(30)
            self.alerts.setText("تنبيهات ضمان قاربت الانتهاء: " + ("، ".join(f"{a['full_name']} ({a['end_date']})" for a in alerts) if alerts else "لا شيء خلال 30 يومًا."))
            rows=self.ops.maintenance_orders(search=self.search.text())
        except Exception:
            rows=[]
        self.mtable.setRowCount(len(rows))
        labels={"received":"مستلم","diagnosing":"تشخيص","waiting_parts":"بانتظار القطع","repairing":"قيد الإصلاح","ready":"جاهز","delivered":"سُلّم","cancelled":"ملغي"}
        for i,x in enumerate(rows):
            vals=[x["order_number"],x["full_name"],x.get("product_name") or "-",x.get("serial_number") or "-",labels.get(x["status"],x["status"]),x["parts_cost_da"],x["labor_cost_da"],x["charged_da"],x.get("promised_at") or "-"]
            for j,v in enumerate(vals):
                cell=QTableWidgetItem(str(v)); cell.setData(Qt.ItemDataRole.UserRole,x["id"]); self.mtable.setItem(i,j,cell)

    def add_maintenance(self):
        try:
            warranties=self.service.list()
        except Exception:
            warranties=[]
        dialog=MaintenanceCreateDialog(self.db,actor=self.actor,parent=self,warranties=warranties)
        if dialog.exec()==QDialog.DialogCode.Accepted:
            self.refresh_maintenance()

    def _selected_maintenance_id(self):
        row=self.mtable.currentRow()
        if row<0:
            QMessageBox.information(self,"اختيار","حدد طلب صيانة من الجدول أولاً.")
            return None
        return self.mtable.item(row,0).data(Qt.ItemDataRole.UserRole)

    def update_maintenance(self,*_):
        oid=self._selected_maintenance_id()
        if oid is None:return
        try:
            dialog=MaintenanceUpdateDialog(self.db,actor=self.actor,order_id=oid,parent=self)
        except Exception as e:
            QMessageBox.warning(self,"الصيانة",str(e)); return
        if dialog.exec()==QDialog.DialogCode.Accepted:
            self.refresh_maintenance()

    def add_maintenance_part(self):
        oid=self._selected_maintenance_id()
        if oid is None:return
        try:
            dialog=MaintenancePartDialog(self.db,actor=self.actor,order_id=oid,parent=self)
        except Exception as e:
            QMessageBox.warning(self,"الصيانة",str(e)); return
        if dialog.exec()==QDialog.DialogCode.Accepted:
            self.refresh_maintenance()
