"""Local backup and restore tools."""
from pathlib import Path
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QFileDialog,QMessageBox,QLineEdit,QFormLayout,QSpinBox,QInputDialog,QComboBox
from daftar_aqsat.database.connection import (
    backup_application, initialize_database, inspect_backup, restore_application)
from daftar_aqsat.services.settings import SettingsService


class SettingsPage(QWidget):
    restored = Signal()
    def __init__(self,database_path,actor=None,parent=None):
        super().__init__(parent); self.actor=actor; self.database_path=Path(database_path); self.settings=SettingsService(database_path, actor=actor); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root=QVBoxLayout(self); title=QLabel("إعدادات المحل والنسخ الاحتياطي"); title.setObjectName("pageTitle"); root.addWidget(title)
        info=QLabel("تُحفظ بيانات المحل والوثائق وقاعدة البيانات على هذا الجهاز. النسخ الاحتياطية مشفرة بكلمة مرور تختارها، وفقدان كلمة المرور يعني فقدان النسخة نهائيًا. انسخ النسخة المشفرة إلى وسيط خارج الجهاز، واحفظ كلمة المرور في مكان آمن منفصل، واختبر استعادة نسخة دوريًا على بيانات تجريبية.")
        info.setWordWrap(True); root.addWidget(info)
        form=QFormLayout(); values=self.settings.all()
        self.shop_name=QLineEdit(values.get("shop_name","")); self.shop_phone=QLineEdit(values.get("shop_phone",""))
        self.shop_address=QLineEdit(values.get("shop_address","")); self.tesseract=QLineEdit(values.get("tesseract_cmd",""))
        browse=QPushButton("اختيار tesseract.exe"); browse.clicked.connect(self.choose_tesseract)
        ocrrow=QHBoxLayout(); ocrrow.addWidget(self.tesseract,1); ocrrow.addWidget(browse)
        form.addRow("اسم المحل",self.shop_name); form.addRow("هاتف المحل",self.shop_phone); form.addRow("عنوان المحل",self.shop_address); form.addRow("مسار محرك OCR",ocrrow)
        self.idle_lock=QSpinBox(); self.idle_lock.setRange(0,1440); self.idle_lock.setSuffix(" دقيقة")
        self.idle_lock.setValue(self.settings.idle_lock_minutes())
        form.addRow("القفل التلقائي عند الخمول (0 = تعطيل)",self.idle_lock)
        self.shop_logo=QLineEdit(values.get("shop_logo_path","")); form.addRow("مسار شعار المحل",self.shop_logo)
        self.invoice_footer=QLineEdit(values.get("invoice_footer","")); form.addRow("تذييل الفاتورة",self.invoice_footer)
        self.receipt_paper=QComboBox(); self.receipt_paper.addItems(["A5","A4","80mm","58mm"]); self.receipt_paper.setCurrentText(values.get("receipt_paper","A5")); form.addRow("مقاس ورق الوصل",self.receipt_paper)
        self.print_copies=QSpinBox(); self.print_copies.setRange(1,10); self.print_copies.setValue(int(values.get("print_copies","1") or 1)); form.addRow("نسخ الطباعة",self.print_copies)
        self.backup_days=QSpinBox(); self.backup_days.setRange(0,365); self.backup_days.setValue(int(values.get("backup_reminder_days","7") or 7)); form.addRow("تذكير النسخ الاحتياطي (أيام)",self.backup_days)
        self.warranty_days=QSpinBox(); self.warranty_days.setRange(0,365); self.warranty_days.setValue(int(values.get("warranty_alert_days","30") or 30)); form.addRow("تنبيه انتهاء الضمان قبل (أيام)",self.warranty_days)
        save=QPushButton("حفظ الإعدادات"); save.clicked.connect(self.save_settings); root.addLayout(form); root.addWidget(save)
        row=QHBoxLayout(); backup=QPushButton("إنشاء نسخة احتياطية"); backup.clicked.connect(self.create_backup)
        restore=QPushButton("استرجاع نسخة احتياطية"); restore.clicked.connect(self.restore_backup)
        row.addWidget(backup); row.addWidget(restore); root.addLayout(row); root.addStretch(1)

    def refresh(self):
        values=self.settings.all()
        self.shop_name.setText(values.get("shop_name",""))
        self.shop_phone.setText(values.get("shop_phone",""))
        self.shop_address.setText(values.get("shop_address",""))
        self.tesseract.setText(values.get("tesseract_cmd",""))
        self.idle_lock.setValue(self.settings.idle_lock_minutes())
        self.shop_logo.setText(values.get("shop_logo_path","")); self.invoice_footer.setText(values.get("invoice_footer",""))
        self.receipt_paper.setCurrentText(values.get("receipt_paper","A5"))

    def choose_tesseract(self):
        path,_=QFileDialog.getOpenFileName(self,"اختيار Tesseract","","Executable (*.exe)")
        if path:self.tesseract.setText(path)

    def save_settings(self):
        try:
            self.settings.set_many({"shop_name":self.shop_name.text().strip(),"shop_phone":self.shop_phone.text().strip(),
            "shop_address":self.shop_address.text().strip(),"tesseract_cmd":self.tesseract.text().strip(),
                "idle_lock_minutes":str(self.idle_lock.value()),
                "shop_logo_path":self.shop_logo.text().strip(),"invoice_footer":self.invoice_footer.text().strip(),
                "receipt_paper":self.receipt_paper.currentText(),"print_copies":str(self.print_copies.value()),
                "backup_reminder_days":str(self.backup_days.value()),"warranty_alert_days":str(self.warranty_days.value()),
                "currency":"DZD"})
        except Exception as exc:
            QMessageBox.warning(self,"تعذر الحفظ",str(exc)); return
        QMessageBox.information(self,"تم الحفظ","تم حفظ إعدادات المحل محلياً.")

    def _ask_new_backup_password(self,title):
        password,ok=QInputDialog.getText(self,title,"كلمة مرور النسخة المشفرة (10 أحرف على الأقل). فقدانها يعني فقدان النسخة نهائيًا:",QLineEdit.EchoMode.Password)
        if not ok:return None
        if len(password)<10:
            QMessageBox.warning(self,"كلمة مرور قصيرة","كلمة مرور النسخة الاحتياطية يجب أن تكون 10 أحرف على الأقل.");return None
        confirm,ok=QInputDialog.getText(self,title,"أعد إدخال كلمة المرور للتأكيد:",QLineEdit.EchoMode.Password)
        if not ok:return None
        if confirm!=password:
            QMessageBox.warning(self,"عدم تطابق","كلمتا المرور غير متطابقتين؛ لم تُنشأ أي نسخة.");return None
        return password

    def create_backup(self):
        path,_=QFileDialog.getSaveFileName(self,"حفظ النسخة الاحتياطية المشفرة","daftar-backup.daftar-backup","نسخة دفتر الأقساط المشفرة (*.daftar-backup)")
        if not path:return
        if not path.lower().endswith(".daftar-backup"):path+=".daftar-backup"
        password=self._ask_new_backup_password("تشفير النسخة الاحتياطية")
        if password is None:return
        try:
            backup_application(self.database_path,self.database_path.parent,path,actor=self.actor,password=password)
            QMessageBox.information(self,"اكتملت العملية",f"تم إنشاء النسخة الاحتياطية المشفرة في:\n{path}\n\nانسخها إلى وسيط خارج الجهاز، واحفظ كلمة المرور في مكان آمن منفصل، واختبر استعادتها دوريًا.")
        except Exception as exc: QMessageBox.critical(self,"فشل النسخ",str(exc))

    def restore_backup(self):
        path,_=QFileDialog.getOpenFileName(self,"اختيار النسخة الاحتياطية","","نسخ دفتر الأقساط (*.daftar-backup *.zip)")
        if not path:return
        try:
            info=inspect_backup(path)
        except Exception as exc:
            QMessageBox.critical(self,"نسخة غير صالحة",str(exc));return
        password=None; safety_password=None
        if info.encrypted:
            password,ok=QInputDialog.getText(self,"فك تشفير النسخة","كلمة مرور النسخة الاحتياطية المشفرة:",QLineEdit.EchoMode.Password)
            if not ok:return
        else:
            answer=QMessageBox.warning(self,"نسخة قديمة غير مشفرة","هذه نسخة احتياطية قديمة غير مشفرة؛ أي شخص يحصل على ملفها يستطيع قراءة بيانات الزبائن والوثائق. هل تريد استرجاعها رغم ذلك؟",
                QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
            if answer!=QMessageBox.StandardButton.Yes:return
            safety_password=self._ask_new_backup_password("تشفير نسخة الأمان قبل الاسترجاع")
            if safety_password is None:return
        answer=QMessageBox.warning(self,"تأكيد الاسترجاع","سيتم التحقق الكامل من النسخة أولًا، وإنشاء نسخة أمان تلقائية من البيانات الحالية، ثم استبدال قاعدة البيانات والوثائق. هل تريد المتابعة؟",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
        if answer!=QMessageBox.StandardButton.Yes:return
        try:
            result=restore_application(path,self.database_path,self.database_path.parent,actor=self.actor,password=password,safety_password=safety_password)
            initialize_database(self.database_path, Path(__file__).resolve().parent.parent / "database" / "schema.sql")
            details="تم استرجاع قاعدة البيانات والوثائق بنجاح. سيُسجَّل خروجك الآن وتسجّل الدخول من جديد حتى لا تبقى جلسة بهوية من القاعدة القديمة."
            if result.safety_backup_path:
                details+=f"\n\nنسخة الأمان قبل الاسترجاع:\n{result.safety_backup_path}"
            if result.warnings:
                details+="\n\nتنبيهات:\n" + "\n".join("• "+warning for warning in result.warnings)
            QMessageBox.information(self,"اكتمل الاسترجاع",details)
            self.restored.emit()
        except Exception as exc: QMessageBox.critical(self,"فشل الاسترجاع",str(exc))
