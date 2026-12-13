"""Arabic display labels for stored status codes.

Database/service codes stay stable English identifiers; every user-facing
screen translates them through here so no raw code leaks into the UI.
"""

STATUS_LABELS = {
    # Contracts / installments
    "active": "نشط",
    "completed": "مكتمل",
    "cancelled": "ملغي",
    "defaulted": "متعثر",
    "pending": "مستحق",
    "partial": "جزئي",
    "paid": "مدفوع",
    "late": "متأخر",
    "overdue": "متأخر",
    "waived": "معفى",
    "draft": "مسودة",
    # Cash sales / returns
    "partially_returned": "مرتجع جزئيًا",
    "returned": "مرتجع",
    # Warranties
    "expired": "منتهي",
    "claimed": "مطالبة ضمان",
    "resolved": "تم الحل",
    # Documents / OCR
    "reviewed": "تمت مراجعته",
    "unreviewed": "بانتظار المراجعة",
    # Cash sessions / generic
    "open": "مفتوح",
    "closed": "مغلق",
    "inactive": "غير نشط",
}

DOCUMENT_TYPE_LABELS = {
    "national_id": "بطاقة التعريف",
    "residence_certificate": "شهادة الإقامة",
    "crossed_cheque": "صك مشطوب",
    "salary_slip": "كشف راتب",
    "other": "وثيقة أخرى",
}

PAYMENT_METHOD_LABELS = {
    "cash": "نقداً",
    "bank_transfer": "تحويل بنكي",
    "cheque": "صك",
    "other": "أخرى",
    "postal_deduction": "اقتطاع بريدي (CCP)",
}

AUDIT_ACTION_LABELS = {
    "insert": "إضافة",
    "update": "تعديل",
    "delete": "حذف",
    "login": "تسجيل دخول",
    "logout": "تسجيل خروج",
    "login_failed": "دخول فاشل",
    "login_locked": "دخول أثناء القفل",
    "session_locked": "قفل خمول",
    "session_unlocked": "فك قفل",
    "password_changed": "تغيير كلمة مرور",
    "reversal": "عكس موثق",
    "finance_exported": "تصدير مالي",
    "report_exported": "تصدير تقرير",
    "backup_created": "نسخة احتياطية",
    "backup_restored": "استرجاع نسخة",
    "settings_changed": "تغيير إعدادات",
    "contract_cancelled": "إلغاء عقد",
    "installment_waived": "إعفاء قسط",
    "user_created": "إنشاء مستخدم",
    "user_activated": "تفعيل مستخدم",
    "user_deactivated": "تعطيل مستخدم",
    "legacy_imported": "استيراد قوائم قديمة",
    "postal_pointage": "مطابقة اقتطاعات البريد",
}

AUDIT_ENTITY_LABELS = {
    "customers": "زبون",
    "products": "منتج",
    "contracts": "عقد",
    "installments": "قسط",
    "payments": "تحصيل",
    "cash_sales": "بيع نقدي",
    "cash_sale_returns": "مرتجع بيع",
    "expenses": "مصروف",
    "supplier_payments": "تسديد مورد",
    "purchases": "فاتورة شراء",
    "suppliers": "مورد",
    "users": "مستخدم",
    "user": "مستخدم",
    "app_settings": "إعدادات",
    "cash_sessions": "جلسة صندوق",
    "customer_documents": "وثيقة زبون",
    "warranties": "ضمان",
    "imports": "استيراد ومطابقة",
}


def status_label(code) -> str:
    """Arabic label for a stored status code; unknown codes stay visible."""
    text = str(code or "").strip()
    return STATUS_LABELS.get(text, text or "—")


def document_type_label(code) -> str:
    text = str(code or "").strip()
    return DOCUMENT_TYPE_LABELS.get(text, text or "—")


def payment_method_label(code) -> str:
    text = str(code or "").strip()
    return PAYMENT_METHOD_LABELS.get(text, text or "—")


def audit_action_label(code) -> str:
    text = str(code or "").strip()
    return AUDIT_ACTION_LABELS.get(text, text or "—")


def audit_entity_label(code) -> str:
    text = str(code or "").strip()
    return AUDIT_ENTITY_LABELS.get(text, text or "—")
