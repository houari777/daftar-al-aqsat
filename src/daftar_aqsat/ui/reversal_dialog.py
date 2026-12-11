"""Shared documented-reversal confirmation for Mizan pages."""
from PySide6.QtWidgets import QInputDialog, QMessageBox


def ask_reversal_reason(parent, title: str, summary: str) -> str | None:
    """Confirm a reversal and collect its mandatory documented reason."""
    answer = QMessageBox.question(
        parent, title,
        f"{summary}\n\nسيُسجَّل قيد مقابل موثق ولن يُحذف السجل الأصلي. "
        "هل تريد المتابعة؟",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No)
    if answer != QMessageBox.StandardButton.Yes:
        return None
    reason, ok = QInputDialog.getMultiLineText(
        parent, title, "سبب العكس (إلزامي وسيظهر في سجل التدقيق):")
    if not ok or len(reason.strip()) < 3:
        if ok:
            QMessageBox.warning(parent, title, "سبب العكس إلزامي.")
        return None
    return reason.strip()
