"""Owner-only local user administration."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QMessageBox,QInputDialog,QLineEdit,QDialog,QFormLayout,QComboBox,QDialogButtonBox
from daftar_aqsat.core.labels import audit_action_label, audit_entity_label
from daftar_aqsat.core.permissions import Actor
from daftar_aqsat.services.users import UserService


class NewUserDialog(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent); self.setWindowTitle("إضافة مستخدم"); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        form=QFormLayout(self); self.username=QLineEdit(); self.password=QLineEdit(); self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.role=QComboBox()
        for label,key in [("مسؤول","manager"),("أمين صندوق","cashier"),("مشاهدة فقط","viewer")]:self.role.addItem(label,key)
        form.addRow("اسم المستخدم",self.username); form.addRow("كلمة المرور",self.password); form.addRow("الصلاحية",self.role)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); form.addRow(buttons)


class UsersPage(QWidget):
    def __init__(self,database_path,current_user,parent=None):
        super().__init__(parent); self.service=UserService(database_path, actor=Actor.from_user(current_user)); self.current_user=current_user; self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root=QVBoxLayout(self); title=QLabel("المستخدمون والصلاحيات"); title.setObjectName("pageTitle"); root.addWidget(title)
        row=QHBoxLayout(); add=QPushButton("إضافة مستخدم"); add.clicked.connect(self.add_user); toggle=QPushButton("تفعيل / تعطيل"); toggle.clicked.connect(self.toggle_user); row.addWidget(add); row.addWidget(toggle); root.addLayout(row)
        self.table=QTableWidget(0,4); self.table.setHorizontalHeaderLabels(["المستخدم","الدور","الحالة","تاريخ الإنشاء"]); self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); self.table.setMaximumHeight(210); root.addWidget(self.table)

        audit_header=QHBoxLayout()
        audit_title=QLabel("سجل تدقيق العمليات"); audit_title.setObjectName("sectionTitle")
        audit_refresh=QPushButton("تحديث السجل"); audit_refresh.clicked.connect(self.refresh_audit)
        audit_header.addWidget(audit_title); audit_header.addStretch(1); audit_header.addWidget(audit_refresh)
        root.addLayout(audit_header)
        self.audit_table=QTableWidget(0,8)
        self.audit_table.setHorizontalHeaderLabels(["التاريخ والوقت","المستخدم","العملية","نوع السجل","رقم السجل","التفاصيل","قبل","بعد"])
        self.audit_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.audit_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.audit_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        root.addWidget(self.audit_table,1)
        self.refresh()

    def refresh(self):
        rows=self.service.list(); self.table.setRowCount(len(rows))
        roles={"owner":"مالك","manager":"مسؤول","cashier":"أمين صندوق","viewer":"مشاهدة فقط"}
        for i,x in enumerate(rows):
            for j,v in enumerate([x["username"],roles.get(x["role"],x["role"]),"نشط" if x["active"] else "معطل",x["created_at"]]):
                cell=QTableWidgetItem(str(v)); cell.setData(Qt.ItemDataRole.UserRole,x["id"]); self.table.setItem(i,j,cell)
        self.refresh_audit()

    def refresh_audit(self):
        rows=self.service.audit_events()
        self.audit_table.setRowCount(len(rows))
        for i,x in enumerate(rows):
            values=[
                x["created_at"],x["username"],audit_action_label(x["action"]),
                audit_entity_label(x["entity_type"]),"" if x["entity_id"] is None else str(x["entity_id"]),
                x["details"] or "", x.get("before_value") or "",
                x.get("after_value") or "",
            ]
            for j,value in enumerate(values):
                self.audit_table.setItem(i,j,QTableWidgetItem(str(value)))

    def add_user(self):
        d=NewUserDialog(self)
        if d.exec()!=QDialog.DialogCode.Accepted:return
        try:self.service.create(d.username.text(),d.password.text(),d.role.currentData()); self.refresh(); self.refresh_audit()
        except Exception as e:QMessageBox.warning(self,"المستخدم",str(e))

    def toggle_user(self):
        row=self.table.currentRow()
        if row<0:return
        uid=self.table.item(row,0).data(Qt.ItemDataRole.UserRole)
        if uid==self.current_user["id"]:QMessageBox.warning(self,"غير مسموح","لا يمكنك تعطيل حسابك الحالي."); return
        record=next((x for x in self.service.list() if x["id"]==uid),None)
        if record is None:return
        try:self.service.set_active(uid,not bool(record["active"])); self.refresh(); self.refresh_audit()
        except Exception as e:QMessageBox.warning(self,"المستخدم",str(e))
