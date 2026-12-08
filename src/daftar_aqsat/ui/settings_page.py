"""Local backup and restore tools."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QFileDialog,QMessageBox
from daftar_aqsat.database.connection import backup_database, restore_database


class SettingsPage(QWidget):
    def __init__(self,database_path,parent=None):
        super().__init__(parent); self.database_path=Path(database_path); self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        root=QVBoxLayout(self); title=QLabel("الإعدادات والنسخ الاحتياطي"); title.setObjectName("pageTitle"); root.addWidget(title)
        info=QLabel("تُحفظ قاعدة البيانات والوثائق على هذا الجهاز. احتفظ بنسخة احتياطية على وسيط آمن خارج الحاسوب.")
        info.setWordWrap(True); root.addWidget(info)
        row=QHBoxLayout(); backup=QPushButton("إنشاء نسخة احتياطية"); backup.clicked.connect(self.create_backup)
        restore=QPushButton("استرجاع نسخة احتياطية"); restore.clicked.connect(self.restore_backup)
        row.addWidget(backup); row.addWidget(restore); root.addLayout(row); root.addStretch(1)

    def create_backup(self):
        path,_=QFileDialog.getSaveFileName(self,"حفظ النسخة الاحتياطية","daftar-backup.sqlite3","SQLite (*.sqlite3 *.db)")
        if not path:return
        try:
            backup_database(self.database_path,path)
            QMessageBox.information(self,"اكتملت العملية",f"تم إنشاء النسخة الاحتياطية في:\n{path}")
        except Exception as exc: QMessageBox.critical(self,"فشل النسخ",str(exc))

    def restore_backup(self):
        path,_=QFileDialog.getOpenFileName(self,"اختيار النسخة الاحتياطية","","SQLite (*.sqlite3 *.db)")
        if not path:return
        answer=QMessageBox.warning(self,"تأكيد الاسترجاع","سيتم استبدال قاعدة البيانات الحالية. أنشئ نسخة احتياطية أولاً. هل تريد المتابعة؟",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
        if answer!=QMessageBox.StandardButton.Yes:return
        try:
            restore_database(path,self.database_path)
            QMessageBox.information(self,"اكتمل الاسترجاع","تم استرجاع قاعدة البيانات بنجاح. أعد تشغيل التطبيق لتحديث جميع الشاشات.")
        except Exception as exc: QMessageBox.critical(self,"فشل الاسترجاع",str(exc))
