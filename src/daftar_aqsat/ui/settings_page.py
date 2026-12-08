"""Local backup and restore tools."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QFileDialog,QMessageBox,QLineEdit,QFormLayout
from daftar_aqsat.database.connection import backup_application, restore_application
from daftar_aqsat.services.settings import SettingsService


class SettingsPage(QWidget):
    def __init__(self,database_path,parent=None):
        super().__init__(parent); self.database_path=Path(database_path); self.settings=SettingsService(database_path); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root=QVBoxLayout(self); title=QLabel("إعدادات المحل والنسخ الاحتياطي"); title.setObjectName("pageTitle"); root.addWidget(title)
        info=QLabel("تُحفظ بيانات المحل والوثائق وقاعدة البيانات على هذا الجهاز. احتفظ بنسخة احتياطية آمنة خارج الحاسوب.")
        info.setWordWrap(True); root.addWidget(info)
        form=QFormLayout(); values=self.settings.all()
        self.shop_name=QLineEdit(values.get("shop_name","")); self.shop_phone=QLineEdit(values.get("shop_phone",""))
        self.shop_address=QLineEdit(values.get("shop_address","")); self.tesseract=QLineEdit(values.get("tesseract_cmd",""))
        browse=QPushButton("اختيار tesseract.exe"); browse.clicked.connect(self.choose_tesseract)
        ocrrow=QHBoxLayout(); ocrrow.addWidget(self.tesseract,1); ocrrow.addWidget(browse)
        form.addRow("اسم المحل",self.shop_name); form.addRow("هاتف المحل",self.shop_phone); form.addRow("عنوان المحل",self.shop_address); form.addRow("مسار محرك OCR",ocrrow)
        save=QPushButton("حفظ الإعدادات"); save.clicked.connect(self.save_settings); root.addLayout(form); root.addWidget(save)
        row=QHBoxLayout(); backup=QPushButton("إنشاء نسخة احتياطية"); backup.clicked.connect(self.create_backup)
        restore=QPushButton("استرجاع نسخة احتياطية"); restore.clicked.connect(self.restore_backup)
        row.addWidget(backup); row.addWidget(restore); root.addLayout(row); root.addStretch(1)

    def choose_tesseract(self):
        path,_=QFileDialog.getOpenFileName(self,"اختيار Tesseract","","Executable (*.exe)")
        if path:self.tesseract.setText(path)

    def save_settings(self):
        self.settings.set_many({"shop_name":self.shop_name.text().strip(),"shop_phone":self.shop_phone.text().strip(),
            "shop_address":self.shop_address.text().strip(),"tesseract_cmd":self.tesseract.text().strip()})
        QMessageBox.information(self,"تم الحفظ","تم حفظ إعدادات المحل محلياً.")

    def create_backup(self):
        path,_=QFileDialog.getSaveFileName(self,"حفظ النسخة الاحتياطية","daftar-backup.zip","Backup archive (*.zip)")
        if not path:return
        try:
            backup_application(self.database_path,self.database_path.parent,path)
            QMessageBox.information(self,"اكتملت العملية",f"تم إنشاء النسخة الاحتياطية في:\n{path}")
        except Exception as exc: QMessageBox.critical(self,"فشل النسخ",str(exc))

    def restore_backup(self):
        path,_=QFileDialog.getOpenFileName(self,"اختيار النسخة الاحتياطية","","Backup archive (*.zip)")
        if not path:return
        answer=QMessageBox.warning(self,"تأكيد الاسترجاع","سيتم استبدال قاعدة البيانات الحالية. أنشئ نسخة احتياطية أولاً. هل تريد المتابعة؟",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
        if answer!=QMessageBox.StandardButton.Yes:return
        try:
            restore_application(path,self.database_path,self.database_path.parent)
            QMessageBox.information(self,"اكتمل الاسترجاع","تم استرجاع قاعدة البيانات والوثائق بنجاح. أعد تشغيل التطبيق لتحديث جميع الشاشات.")
        except Exception as exc: QMessageBox.critical(self,"فشل الاسترجاع",str(exc))
