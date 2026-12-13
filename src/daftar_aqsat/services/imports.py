"""Excel import of legacy lists and postal (CCP) deduction pointage.

Two seller workflows requested by Houari:

1. When starting with the program, the seller enters his OLD lists from
   Excel: one row per legacy contract (customer, CCP account, monthly
   installment, remaining installments, first remaining due date).  The
   remaining schedule is generated; no stock is deducted and the already
   paid down payment is recorded on the contract only, never as a new
   receipt, so current-period collections are not inflated.
2. When postal deductions (اقتطاعات البريد) arrive, the seller imports
   the deduction list and does pointage (بالياج): each deduction is
   matched to a customer by CCP account, then by normalized name, and
   allocated to the oldest unpaid installments.  The preview shows who
   paid (سدد), who paid partially / a different amount, who did not pay
   (لم يسدد), unknown deductions and duplicates.  Nothing is posted
   until the seller confirms; re-importing the same file never posts a
   deduction twice (unique external reference).

The exact Algérie Poste file layout is not known, so column headers are
matched flexibly in Arabic, French and English, in .xlsx or .csv.
"""
from __future__ import annotations

import csv
import hashlib
import re
import sqlite3
import unicodedata
from datetime import date, datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from daftar_aqsat.core.local_time import local_today
from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.database.connection import (
    connect, next_document_number, write_transaction,
)
from daftar_aqsat.services.audit import record_audit
from daftar_aqsat.services.contracts import add_months
from daftar_aqsat.services.excel_safety import safe_excel_row


class ImportValidationError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Normalization / parsing helpers
# ---------------------------------------------------------------------------

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_DIACRITICS = re.compile(r"[ً-ٰٟـ]")


def normalize_name(value) -> str:
    """Normalize an Arabic/French name for matching (not for display)."""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = _DIACRITICS.sub("", text)
    text = (text.replace("إ", "ا").replace("أ", "ا").replace("آ", "ا")
            .replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و")
            .replace("ئ", "ي"))
    text = re.sub(r"[^0-9a-zA-Z؀-ۿ]+", " ", text.lower())
    return " ".join(text.split())


def normalize_ccp(value) -> str:
    """CCP account key: digits/letters only, no spaces or dashes."""
    text = str(value or "").translate(_ARABIC_DIGITS)
    return re.sub(r"[^0-9A-Za-z]+", "", text).upper()


def normalize_phone(value) -> str:
    text = str(value or "").translate(_ARABIC_DIGITS)
    digits = re.sub(r"\D+", "", text)
    if digits.startswith("213") and len(digits) > 9:
        digits = "0" + digits[3:]
    return digits


def parse_amount(value) -> int:
    """Parse a dinar amount: 10000, '10 000 دج', '10.000,00', '10,000'."""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ImportValidationError("المبلغ فارغ.")
    if isinstance(value, bool):
        raise ImportValidationError("المبلغ غير صالح.")
    if isinstance(value, (int, float)):
        amount = round(float(value))
    else:
        text = str(value).translate(_ARABIC_DIGITS).strip()
        text = re.sub(r"(دج|DA|DZD|دينار)", "", text, flags=re.IGNORECASE)
        text = text.replace("\u00a0", " ").replace(" ", "").replace("'", "")
        if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", text):
            text = text.replace(",", "")
        elif "," in text and "." in text:
            text = text.replace(".", "").replace(",", ".")
        elif "," in text:
            text = text.replace(",", ".")
        try:
            amount = round(float(text))
        except ValueError as exc:
            raise ImportValidationError(f"المبلغ غير صالح: {value}") from exc
    return int(amount)


_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d",
                 "%d.%m.%Y", "%d/%m/%y", "%Y-%m-%d %H:%M:%S",
                 "%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S")


def parse_date_value(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").translate(_ARABIC_DIGITS).strip()
    if not text:
        raise ImportValidationError("التاريخ فارغ.")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ImportValidationError(f"التاريخ غير صالح: {value}")


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


# ---------------------------------------------------------------------------
# Flexible table reading (.xlsx / .csv) with Arabic/French/English headers
# ---------------------------------------------------------------------------

def _header_key(value) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    text = _DIACRITICS.sub("", text)
    text = (text.replace("إ", "ا").replace("أ", "ا").replace("آ", "ا")
            .replace("ة", "ه").replace("ى", "ي"))
    return re.sub(r"[^0-9a-z؀-ۿ]+", "", text)


_LEGACY_ALIASES = {
    "full_name": ["اسم الزبون", "الزبون", "الاسم واللقب", "الاسم", "nom du client",
                  "client", "nom", "customer", "customer name", "name"],
    "phone": ["رقم الهاتف", "الهاتف", "téléphone", "telephone", "phone", "tel", "mobile"],
    "ccp_account": ["رقم الحساب البريدي CCP", "رقم الحساب البريدي", "الحساب البريدي",
                    "حساب CCP", "CCP", "compte CCP", "compte postal", "n° CCP",
                    "numero CCP", "postal account", "ccp account"],
    "contract_number": ["رقم العقد القديم", "رقم العقد", "العقد", "n° contrat",
                        "numero contrat", "contrat", "contract number", "contract"],
    "contract_date": ["تاريخ العقد", "date du contrat", "date contrat",
                      "contract date"],
    "description": ["وصف المنتج", "المنتج", "السلعة", "produit", "article",
                    "designation", "product", "description"],
    "total_da": ["المبلغ الإجمالي", "الإجمالي", "المجموع", "montant total",
                 "total", "prix total", "total amount"],
    "down_payment_da": ["المقدم المدفوع", "المقدم", "الدفعة الأولى", "apport",
                        "acompte", "versement initial", "down payment"],
    "monthly_da": ["مبلغ القسط الشهري", "القسط الشهري", "القسط", "mensualité",
                   "mensualite", "montant mensuel", "monthly installment",
                   "installment amount"],
    "remaining_count": ["عدد الأقساط المتبقية", "الأقساط المتبقية", "عدد الأقساط",
                        "nombre de mensualités restantes", "mensualités restantes",
                        "remaining installments", "installments left"],
    "first_due_date": ["تاريخ أول قسط متبقٍ", "تاريخ أول قسط متبقي",
                       "تاريخ أول قسط", "أول استحقاق",
                       "première échéance restante", "première échéance",
                       "premiere echeance", "echeance",
                       "first due date", "next due date"],
    "notes": ["ملاحظات", "ملاحظة", "notes", "note", "remarques", "observations"],
}

_DEDUCTION_ALIASES = {
    "ccp_account": _LEGACY_ALIASES["ccp_account"] + [
        "رقم الحساب", "compte", "account", "rib", "رقم حساب الزبون"],
    "full_name": _LEGACY_ALIASES["full_name"] + ["المستفيد", "bénéficiaire",
                                                "beneficiaire"],
    "amount_da": ["المبلغ المقتطع", "مبلغ الاقتطاع", "الاقتطاع", "المبلغ",
                  "montant prélevé", "montant preleve", "montant",
                  "prélèvement", "prelevement", "deduction amount", "amount"],
    "deduction_date": ["تاريخ الاقتطاع", "التاريخ", "date du prélèvement",
                       "date prelevement", "date", "deduction date"],
    "reference": ["مرجع الاقتطاع", "المرجع", "référence", "reference", "ref",
                  "n° opération", "numero operation", "operation"],
    "notes": _LEGACY_ALIASES["notes"],
}


def _alias_index(aliases: dict) -> dict:
    index = {}
    for canonical, names in aliases.items():
        for name in names:
            index.setdefault(_header_key(name), canonical)
    return index


def _rows_from_grid(grid: list[list], aliases: dict) -> list[dict] | None:
    """Find the header row in a grid; return canonical dicts or None."""
    index = _alias_index(aliases)
    for header_row in range(min(len(grid), 10)):
        mapping = {}
        for col, cell in enumerate(grid[header_row]):
            canonical = index.get(_header_key(cell))
            if canonical and canonical not in mapping.values():
                mapping[col] = canonical
        if len(mapping) < 2:
            continue
        rows = []
        for offset, raw in enumerate(grid[header_row + 1:]):
            if raw is None or all(
                    cell is None or str(cell).strip() == "" for cell in raw):
                continue
            record = {"_row": header_row + offset + 2}
            for col, canonical in mapping.items():
                record[canonical] = raw[col] if col < len(raw) else None
            rows.append(record)
        return rows
    return None


def read_import_table(path: str | Path, kind: str) -> list[dict]:
    """Read a legacy-list or deduction file into canonical row dicts."""
    aliases = _LEGACY_ALIASES if kind == "legacy" else _DEDUCTION_ALIASES
    target = Path(path)
    if not target.is_file():
        raise ImportValidationError("الملف غير موجود.")
    suffix = target.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        try:
            workbook = load_workbook(target, read_only=True, data_only=True)
        except Exception as exc:
            raise ImportValidationError(
                "تعذر قراءة ملف Excel؛ تأكد أنه ملف .xlsx صالح.") from exc
        try:
            sheets = sorted(
                workbook.worksheets,
                key=lambda ws: 0 if any(
                    key in ws.title for key in
                    (("قوائم", "قديمة", "legacy", "clients") if kind == "legacy"
                     else ("اقتطاع", "بريد", "ccp", "postal", "prelevement")))
                else 1)
            for sheet in sheets:
                if "تعليمات" in sheet.title or "instructions" in sheet.title.lower():
                    continue
                grid = [list(row) for row in sheet.iter_rows(values_only=True)]
                rows = _rows_from_grid(grid, aliases)
                if rows is not None:
                    return rows
        finally:
            workbook.close()
        raise ImportValidationError(
            "لم أجد أعمدة مفهومة في الملف؛ استعمل القالب أو عناوين واضحة "
            "(الزبون، القسط، التاريخ...).")
    if suffix in (".csv", ".txt"):
        raw = target.read_bytes()
        for encoding in ("utf-8-sig", "cp1256", "latin-1"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        sample = text[:4096]
        delimiter = max(";\t,", key=sample.count)
        grid = list(csv.reader(text.splitlines(), delimiter=delimiter))
        rows = _rows_from_grid(grid, aliases)
        if rows is None:
            raise ImportValidationError(
                "لم أجد أعمدة مفهومة في ملف CSV؛ استعمل القالب أو عناوين واضحة.")
        return rows
    raise ImportValidationError("صيغة الملف غير مدعومة؛ استعمل .xlsx أو .csv.")


def _is_example(record: dict) -> bool:
    blob = normalize_name(
        f"{record.get('full_name') or ''} {record.get('notes') or ''}")
    return any(word in blob for word in ("مثال", "example", "exemple"))


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

LEGACY_HEADERS = ["اسم الزبون*", "رقم الهاتف", "رقم الحساب البريدي CCP",
                  "رقم العقد القديم", "تاريخ العقد", "وصف المنتج",
                  "المبلغ الإجمالي", "المقدم المدفوع", "مبلغ القسط الشهري*",
                  "عدد الأقساط المتبقية*", "تاريخ أول قسط متبقٍ*", "ملاحظات"]
DEDUCTION_HEADERS = ["رقم الحساب البريدي CCP", "اسم الزبون", "المبلغ المقتطع*",
                     "تاريخ الاقتطاع*", "مرجع الاقتطاع", "ملاحظات"]

CATEGORY_LABELS = {
    "paid": "سدد",
    "partial": "سدد جزئيًا / مبلغ مختلف",
    "unpaid": "لم يسدد",
    "unknown": "غير معروف",
    "duplicate": "مكرر",
    "error": "خطأ",
}


class ImportService:
    """Legacy Excel import + postal deduction pointage (owner/manager)."""

    def __init__(self, database_path: str | Path, actor: Actor | None = None):
        self.database_path = Path(database_path)
        self.actor = actor

    # -- template ---------------------------------------------------------
    def create_template(self, path: str | Path) -> Path:
        require(self.actor, "imports.manage")
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        workbook = Workbook()
        instructions = workbook.active
        instructions.title = "تعليمات"
        instructions.sheet_view.rightToLeft = True
        lines = [
            "قالب دفتر الأقساط — القوائم القديمة واقتطاعات البريد",
            "",
            "1) ورقة «القوائم القديمة»: سطر لكل عقد قديم عند بداية العمل بالبرنامج.",
            "   الأعمدة بعلامة * إجبارية. املأ رقم الحساب البريدي CCP لكل زبون",
            "   حتى تُطابَق اقتطاعات البريد تلقائيًا لاحقًا.",
            "   المبلغ المتبقي = القسط الشهري × عدد الأقساط المتبقية، ويُولَّد",
            "   جدول الأقساط من تاريخ أول قسط متبقٍ. المقدم المدفوع سابقًا",
            "   يُسجَّل على العقد فقط ولا يُحسب تحصيلًا جديدًا.",
            "   إعادة استيراد نفس الملف لا تكرر العقود (رقم العقد القديم).",
            "",
            "2) ورقة «اقتطاعات البريد»: انسخ اقتطاعات CCP كما وصلت من البريد",
            "   (الحساب أو الاسم، المبلغ، التاريخ، المرجع إن وجد)، ثم من",
            "   البرنامج: التحصيلات ← مطابقة اقتطاعات البريد (بالياج).",
            "   تظهر المعاينة: من سدد، من لم يسدد، غير المعروف والمكرر،",
            "   ولا يُسجَّل شيء قبل تأكيدك. إعادة نفس الملف لا تسجل مرتين.",
            "",
            "سطر «مثال» في كل ورقة للتوضيح فقط ويُتجاهل عند الاستيراد.",
            "التواريخ بصيغة يوم/شهر/سنة أو سنة-شهر-يوم، والمبالغ بالدينار.",
        ]
        for line in lines:
            instructions.append(safe_excel_row([line]))
        instructions.column_dimensions["A"].width = 95
        instructions["A1"].font = Font(bold=True, size=14)

        legacy = workbook.create_sheet("القوائم القديمة")
        self._fill_sheet(legacy, LEGACY_HEADERS, [
            "مثال: أحمد بن يوسف", "0550123456", "123456789012", "OLD-001",
            "01/06/2026", "ثلاجة", 120000, 20000, 10000, 10, "01/01/2027",
            "مثال — احذف هذا السطر أو اتركه، يُتجاهل عند الاستيراد"])
        deductions = workbook.create_sheet("اقتطاعات البريد")
        self._fill_sheet(deductions, DEDUCTION_HEADERS, [
            "123456789012", "مثال: أحمد بن يوسف", 10000, "05/01/2027",
            "CCP-2027-001", "مثال — يُتجاهل عند الاستيراد"])
        workbook.active = workbook.index(legacy)
        workbook.save(target)
        return target

    @staticmethod
    def _fill_sheet(sheet, headers, example):
        sheet.sheet_view.rightToLeft = True
        sheet.append(safe_excel_row(headers))
        sheet.append(safe_excel_row(example))
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="0E7569")
            cell.alignment = Alignment(horizontal="center", wrap_text=True)
        for col in sheet.columns:
            letter = get_column_letter(col[0].column)
            width = min(34, max(14, max(
                len(str(c.value or "")) for c in col) + 3))
            sheet.column_dimensions[letter].width = width

    # -- shared customer matching ----------------------------------------
    @staticmethod
    def _customers(db) -> list[dict]:
        return [dict(row) for row in db.execute(
            "SELECT id, customer_code, full_name, phone, ccp_account "
            "FROM customers")]

    @staticmethod
    def _match_customer(customers, ccp="", phone="", name=""):
        """Return (customer|None, how, ambiguous)."""
        ccp_key = normalize_ccp(ccp)
        if ccp_key:
            hits = [c for c in customers
                    if normalize_ccp(c.get("ccp_account")) == ccp_key]
            if len(hits) == 1:
                return hits[0], "ccp", False
            if len(hits) > 1:
                return None, "ccp", True
        phone_key = normalize_phone(phone)
        if phone_key:
            hits = [c for c in customers
                    if normalize_phone(c.get("phone")) == phone_key]
            if len(hits) == 1:
                return hits[0], "phone", False
            if len(hits) > 1:
                return None, "phone", True
        name_key = normalize_name(name)
        if name_key:
            hits = [c for c in customers
                    if normalize_name(c["full_name"]) == name_key]
            if len(hits) == 1:
                return hits[0], "name", False
            if len(hits) > 1:
                return None, "name", True
        return None, "", False

    # -- legacy import -----------------------------------------------------
    def preview_legacy(self, path: str | Path) -> dict:
        require(self.actor, "imports.manage")
        records = read_import_table(path, "legacy")
        with connect(self.database_path) as db:
            return self._preview_legacy(db, records)

    def _preview_legacy(self, db, records) -> dict:
        customers = self._customers(db)
        existing_numbers = {row[0] for row in db.execute(
            "SELECT contract_number FROM contracts")}
        seen_numbers: set[str] = set()
        rows = []
        for record in records:
            if _is_example(record):
                continue
            row = {"row": record["_row"], "errors": [], "warnings": [],
                   "status": "ready"}
            name = _text(record.get("full_name"))
            row["full_name"] = name
            if len(name) < 3:
                row["errors"].append("اسم الزبون ناقص.")
            row["phone"] = _text(record.get("phone")) or None
            row["ccp_account"] = _text(record.get("ccp_account")) or None
            row["description"] = _text(record.get("description")) or None
            row["notes"] = _text(record.get("notes")) or None
            try:
                row["monthly_da"] = parse_amount(record.get("monthly_da"))
                if row["monthly_da"] <= 0:
                    row["errors"].append("مبلغ القسط الشهري يجب أن يكون أكبر من صفر.")
            except ImportValidationError:
                row["monthly_da"] = 0
                row["errors"].append("مبلغ القسط الشهري ناقص أو غير صالح.")
            try:
                row["remaining_count"] = parse_amount(
                    record.get("remaining_count"))
                if not 1 <= row["remaining_count"] <= 120:
                    row["errors"].append("عدد الأقساط المتبقية يجب أن يكون بين 1 و120.")
            except ImportValidationError:
                row["remaining_count"] = 0
                row["errors"].append("عدد الأقساط المتبقية ناقص أو غير صالح.")
            try:
                row["first_due_date"] = parse_date_value(
                    record.get("first_due_date")).isoformat()
            except ImportValidationError:
                row["first_due_date"] = None
                row["errors"].append("تاريخ أول قسط متبقٍ ناقص أو غير صالح.")
            row["down_payment_da"] = 0
            if _text(record.get("down_payment_da")):
                try:
                    row["down_payment_da"] = parse_amount(
                        record.get("down_payment_da"))
                    if row["down_payment_da"] < 0:
                        row["errors"].append("المقدم المدفوع لا يمكن أن يكون سالبًا.")
                except ImportValidationError:
                    row["errors"].append("المقدم المدفوع غير صالح.")
            row["financed_da"] = row["monthly_da"] * row["remaining_count"]
            row["total_da"] = row["down_payment_da"] + row["financed_da"]
            if _text(record.get("total_da")):
                try:
                    given_total = parse_amount(record.get("total_da"))
                    if given_total != row["total_da"]:
                        row["warnings"].append(
                            f"المبلغ الإجمالي في الملف ({given_total:,}) لا يطابق "
                            f"المقدم + القسط×العدد ({row['total_da']:,})؛ "
                            "سيُستعمل المحسوب.")
                except ImportValidationError:
                    row["warnings"].append("المبلغ الإجمالي في الملف غير صالح؛ سيُستعمل المحسوب.")
            if _text(record.get("contract_date")):
                try:
                    row["contract_date"] = parse_date_value(
                        record.get("contract_date")).isoformat()
                except ImportValidationError:
                    row["contract_date"] = None
                    row["errors"].append("تاريخ العقد غير صالح.")
            elif row["first_due_date"]:
                first_due = date.fromisoformat(row["first_due_date"])
                row["contract_date"] = min(
                    add_months(first_due, -1), local_today()).isoformat()
                row["warnings"].append(
                    "لا يوجد تاريخ عقد؛ اعتُبر قبل أول قسط متبقٍ بشهر.")
            else:
                row["contract_date"] = None
            if (row["contract_date"] and row["first_due_date"]
                    and row["first_due_date"] < row["contract_date"]):
                row["errors"].append("تاريخ أول قسط يسبق تاريخ العقد.")
            number = _text(record.get("contract_number"))
            if not number:
                seed = "|".join([
                    normalize_ccp(row["ccp_account"]),
                    normalize_phone(row["phone"]), normalize_name(name),
                    str(row["monthly_da"]), str(row["remaining_count"]),
                    row["first_due_date"] or "", row["description"] or ""])
                number = "OLD-" + hashlib.sha256(
                    seed.encode("utf-8")).hexdigest()[:12].upper()
                row["warnings"].append(
                    "لا يوجد رقم عقد قديم؛ وُلّد رقم ثابت من بيانات السطر "
                    "حتى لا يتكرر عند إعادة الاستيراد.")
            row["contract_number"] = number
            customer, how, ambiguous = self._match_customer(
                customers, row["ccp_account"], row["phone"], name)
            row["customer_id"] = customer["id"] if customer else None
            row["customer_match"] = how or "new"
            if ambiguous:
                row["errors"].append(
                    "يوجد أكثر من زبون مطابق؛ صحّح رقم CCP أو الهاتف.")
            if number in existing_numbers or number in seen_numbers:
                row["status"] = "duplicate"
                row["warnings"].append(
                    "رقم العقد موجود أصلًا؛ سيُتخطى هذا السطر.")
            seen_numbers.add(number)
            if row["errors"]:
                row["status"] = "error"
            rows.append(row)
        summary = {
            "total": len(rows),
            "ready": sum(r["status"] == "ready" for r in rows),
            "duplicates": sum(r["status"] == "duplicate" for r in rows),
            "errors": sum(r["status"] == "error" for r in rows),
            "new_customers": sum(
                r["status"] == "ready" and r["customer_match"] == "new"
                for r in rows),
            "financed_da": sum(r["financed_da"] for r in rows
                               if r["status"] == "ready"),
        }
        return {"rows": rows, "summary": summary}

    def apply_legacy(self, path: str | Path) -> dict:
        actor = require(self.actor, "imports.manage")
        records = read_import_table(path, "legacy")
        created_customers = created_contracts = 0
        with write_transaction(self.database_path) as db:
            preview = self._preview_legacy(db, records)
            customers = self._customers(db)
            for row in preview["rows"]:
                if row["status"] != "ready":
                    continue
                customer, _how, _amb = self._match_customer(
                    customers, row["ccp_account"], row["phone"],
                    row["full_name"])
                if customer is None:
                    next_id = db.execute(
                        "SELECT COALESCE(MAX(id),0)+1 FROM customers"
                    ).fetchone()[0]
                    code = f"CUS-{next_id:06d}"
                    while db.execute(
                            "SELECT 1 FROM customers WHERE customer_code=?",
                            (code,)).fetchone():
                        next_id += 1
                        code = f"CUS-{next_id:06d}"
                    cur = db.execute(
                        """INSERT INTO customers
                           (customer_code, full_name, phone, ccp_account, notes)
                           VALUES (?,?,?,?,?)""",
                        (code, row["full_name"], row["phone"],
                         row["ccp_account"],
                         "أُنشئ من استيراد القوائم القديمة"))
                    customer = {"id": int(cur.lastrowid),
                                "customer_code": code,
                                "full_name": row["full_name"],
                                "phone": row["phone"],
                                "ccp_account": row["ccp_account"]}
                    customers.append(customer)
                    created_customers += 1
                else:
                    # Fill missing identifiers so future pointage matches.
                    db.execute(
                        """UPDATE customers
                           SET ccp_account=COALESCE(NULLIF(ccp_account,''), ?),
                               phone=COALESCE(NULLIF(phone,''), ?)
                           WHERE id=?""",
                        (row["ccp_account"], row["phone"], customer["id"]))
                    if not customer.get("ccp_account"):
                        customer["ccp_account"] = row["ccp_account"]
                    if not customer.get("phone"):
                        customer["phone"] = row["phone"]
                notes = "عقد مستورد من القوائم القديمة"
                if row["notes"]:
                    notes += f" — {row['notes']}"
                cur = db.execute(
                    """INSERT INTO contracts
                       (contract_number, customer_id, contract_date,
                        total_price_da, down_payment_da, down_payment_method,
                        financed_amount_da, installment_count,
                        monthly_installment_da, status, notes)
                       VALUES (?,?,?,?,?,'other',?,?,?,'active',?)""",
                    (row["contract_number"], customer["id"],
                     row["contract_date"], row["total_da"],
                     row["down_payment_da"], row["financed_da"],
                     row["remaining_count"], row["monthly_da"], notes))
                contract_id = int(cur.lastrowid)
                created_contracts += 1
                if row["description"]:
                    db.execute(
                        """INSERT INTO contract_items
                           (contract_id, product_id, description, quantity,
                            unit_price_da, unit_cost_da)
                           VALUES (?,NULL,?,1,?,0)""",
                        (contract_id, row["description"], row["total_da"]))
                first_due = date.fromisoformat(row["first_due_date"])
                for index in range(row["remaining_count"]):
                    db.execute(
                        """INSERT INTO installments
                           (contract_id, installment_no, due_date,
                            amount_due_da, status)
                           VALUES (?,?,?,?,'pending')""",
                        (contract_id, index + 1,
                         add_months(first_due, index).isoformat(),
                         row["monthly_da"]))
            record_audit(
                db, actor, "legacy_imported", "imports", None,
                f"استيراد قوائم قديمة من {Path(path).name}: "
                f"{created_contracts} عقد، {created_customers} زبون جديد، "
                f"{preview['summary']['duplicates']} مكرر متخطى، "
                f"{preview['summary']['errors']} سطر خاطئ")
        return {**preview["summary"],
                "created_customers": created_customers,
                "created_contracts": created_contracts,
                "rows": preview["rows"]}

    # -- postal deduction pointage -----------------------------------------
    def preview_pointage(self, path: str | Path) -> dict:
        require(self.actor, "imports.manage")
        records = read_import_table(path, "deductions")
        with connect(self.database_path) as db:
            return self._preview_pointage(db, records)

    def _preview_pointage(self, db, records) -> dict:
        customers = self._customers(db)
        # Open installments per customer, oldest first, with live balances.
        open_by_customer: dict[int, list[dict]] = {}
        for row in db.execute(
                """SELECT i.id AS installment_id, i.installment_no,
                          i.due_date, i.amount_due_da, c.id AS contract_id,
                          c.contract_number, c.contract_date, c.customer_id,
                          COALESCE((SELECT SUM(p.amount_da) FROM payments p
                                    WHERE p.installment_id=i.id),0) AS paid_da
                   FROM installments i
                   JOIN contracts c ON c.id=i.contract_id
                   WHERE c.status='active' AND i.status<>'waived'
                   ORDER BY i.due_date, i.id"""):
            item = dict(row)
            item["remaining_da"] = item["amount_due_da"] - item["paid_da"]
            if item["remaining_da"] > 0:
                open_by_customer.setdefault(
                    item["customer_id"], []).append(item)
        existing_refs = [row[0] for row in db.execute(
            "SELECT external_reference FROM payments "
            "WHERE external_reference IS NOT NULL "
            "AND trim(external_reference) <> ''")]
        existing_postal = [dict(row) for row in db.execute(
            """SELECT p.amount_da, date(p.payment_date) AS day,
                      cu.ccp_account, cu.full_name
               FROM payments p JOIN customers cu ON cu.id=p.customer_id
               WHERE p.payment_method='postal_deduction'""")]

        rows = []
        seen_refs: set[str] = set()
        matched_customer_ids: set[int] = set()
        deduction_dates: list[date] = []
        for record in records:
            if _is_example(record):
                continue
            row = {"row": record["_row"], "errors": [], "warnings": [],
                   "allocations": [], "allocated_da": 0, "excess_da": 0,
                   "customer_id": None, "customer_name": None}
            row["ccp_account"] = _text(record.get("ccp_account")) or None
            row["full_name"] = _text(record.get("full_name")) or None
            row["notes"] = _text(record.get("notes")) or None
            try:
                row["amount_da"] = parse_amount(record.get("amount_da"))
                if row["amount_da"] <= 0:
                    row["errors"].append("المبلغ المقتطع يجب أن يكون أكبر من صفر.")
            except ImportValidationError:
                row["amount_da"] = 0
                row["errors"].append("المبلغ المقتطع ناقص أو غير صالح.")
            try:
                deduction_date = parse_date_value(
                    record.get("deduction_date"))
                row["deduction_date"] = deduction_date.isoformat()
                deduction_dates.append(deduction_date)
            except ImportValidationError:
                row["deduction_date"] = None
                row["errors"].append("تاريخ الاقتطاع ناقص أو غير صالح.")
            given_reference = _text(record.get("reference"))
            row["given_reference"] = bool(given_reference)
            if given_reference:
                row["reference"] = given_reference
            else:
                seed = "|".join([
                    normalize_ccp(row["ccp_account"]),
                    normalize_name(row["full_name"]),
                    str(row["amount_da"]), row["deduction_date"] or ""])
                row["reference"] = "CCP-" + hashlib.sha256(
                    seed.encode("utf-8")).hexdigest()[:16].upper()
            if row["errors"]:
                row["category"] = "error"
                rows.append(row)
                continue
            reference = row["reference"]
            duplicate = (
                reference in seen_refs
                or any(ref == reference or ref.startswith(reference + "#")
                       for ref in existing_refs)
                or (not row["given_reference"] and any(
                    p["amount_da"] == row["amount_da"]
                    and p["day"] == row["deduction_date"]
                    and ((row["ccp_account"] and normalize_ccp(
                            p["ccp_account"]) == normalize_ccp(
                            row["ccp_account"]))
                         or (row["full_name"] and normalize_name(
                            p["full_name"]) == normalize_name(
                            row["full_name"])))
                    for p in existing_postal)))
            seen_refs.add(reference)
            customer, how, ambiguous = self._match_customer(
                customers, row["ccp_account"], "", row["full_name"] or "")
            if customer is not None:
                row["customer_id"] = customer["id"]
                row["customer_name"] = customer["full_name"]
                row["customer_match"] = how
            if duplicate:
                row["category"] = "duplicate"
                row["warnings"].append("هذا الاقتطاع مسجل أصلًا؛ لن يُسجَّل مرتين.")
                if customer is not None:
                    matched_customer_ids.add(customer["id"])
                rows.append(row)
                continue
            if customer is None:
                row["category"] = "unknown"
                row["warnings"].append(
                    "أكثر من زبون مطابق؛ صحّح رقم CCP." if ambiguous else
                    "لا يوجد زبون بهذا الحساب أو الاسم.")
                rows.append(row)
                continue
            matched_customer_ids.add(customer["id"])
            left = row["amount_da"]
            partial_tail = False
            for item in open_by_customer.get(customer["id"], []):
                if left <= 0:
                    break
                if item["remaining_da"] <= 0:
                    continue
                if item["contract_date"] > row["deduction_date"]:
                    continue
                take = min(left, item["remaining_da"])
                row["allocations"].append({
                    "installment_id": item["installment_id"],
                    "contract_id": item["contract_id"],
                    "contract_number": item["contract_number"],
                    "installment_no": item["installment_no"],
                    "due_date": item["due_date"],
                    "amount_da": take,
                    "installment_remaining_da": item["remaining_da"],
                })
                if take < item["remaining_da"]:
                    partial_tail = True
                item["remaining_da"] -= take
                left -= take
            row["allocated_da"] = row["amount_da"] - left
            row["excess_da"] = left
            if row["allocated_da"] == 0:
                row["category"] = "partial"
                row["warnings"].append(
                    "لا توجد أقساط متبقية لهذا الزبون؛ المبلغ كله زائد "
                    "ولن يُسجَّل.")
            elif left > 0 or partial_tail:
                row["category"] = "partial"
                if left > 0:
                    row["warnings"].append(
                        f"المبلغ أكبر من المتبقي؛ سيُسجَّل "
                        f"{row['allocated_da']:,} دج ويبقى {left:,} دج زائدًا "
                        "لا يُسجَّل.")
                else:
                    row["warnings"].append(
                        "المبلغ لا يغطي القسط كاملًا؛ سيُسجَّل جزئيًا.")
            else:
                row["category"] = "paid"
            rows.append(row)

        period_end = max(deduction_dates) if deduction_dates else local_today()
        unpaid = []
        for customer in customers:
            if customer["id"] in matched_customer_ids:
                continue
            due = [item for item in open_by_customer.get(customer["id"], [])
                   if item["due_date"] <= period_end.isoformat()
                   and item["remaining_da"] > 0]
            if due:
                unpaid.append({
                    "customer_id": customer["id"],
                    "customer_name": customer["full_name"],
                    "ccp_account": customer.get("ccp_account"),
                    "phone": customer.get("phone"),
                    "due_da": sum(i["remaining_da"] for i in due),
                    "installments": len(due),
                    "oldest_due_date": min(i["due_date"] for i in due),
                    "category": "unpaid",
                })
        unpaid.sort(key=lambda u: (u["oldest_due_date"], u["customer_name"]))
        summary = {
            "total": len(rows),
            "paid": sum(r["category"] == "paid" for r in rows),
            "partial": sum(r["category"] == "partial" for r in rows),
            "unpaid": len(unpaid),
            "unknown": sum(r["category"] == "unknown" for r in rows),
            "duplicates": sum(r["category"] == "duplicate" for r in rows),
            "errors": sum(r["category"] == "error" for r in rows),
            "allocated_da": sum(r["allocated_da"] for r in rows),
            "period_end": period_end.isoformat(),
        }
        return {"rows": rows, "unpaid": unpaid, "summary": summary}

    def apply_pointage(self, path: str | Path) -> dict:
        actor = require(self.actor, "imports.manage")
        records = read_import_table(path, "deductions")
        posted_payments = posted_da = 0
        with write_transaction(self.database_path) as db:
            preview = self._preview_pointage(db, records)
            for row in preview["rows"]:
                if row["category"] not in ("paid", "partial"):
                    continue
                allocations = row["allocations"]
                for allocation in allocations:
                    reference = row["reference"]
                    if len(allocations) > 1:
                        reference = f"{reference}#{allocation['installment_id']}"
                    receipt = next_document_number(
                        db, "payment_receipt", "REC",
                        row["deduction_date"].replace("-", ""))
                    notes = "اقتطاع بريدي (CCP) — مطابقة بالياج"
                    if row["notes"]:
                        notes += f" — {row['notes']}"
                    db.execute(
                        """INSERT INTO payments
                           (contract_id, installment_id, customer_id,
                            cash_session_id, receipt_number, payment_date,
                            amount_da, payment_method, notes,
                            external_reference)
                           VALUES (?,?,?,NULL,?,?,?,'postal_deduction',?,?)""",
                        (allocation["contract_id"],
                         allocation["installment_id"], row["customer_id"],
                         receipt, f"{row['deduction_date']} 12:00:00",
                         allocation["amount_da"], notes, reference))
                    posted_payments += 1
                    posted_da += allocation["amount_da"]
                    paid_total = db.execute(
                        "SELECT COALESCE(SUM(amount_da),0) FROM payments "
                        "WHERE installment_id=?",
                        (allocation["installment_id"],)).fetchone()[0]
                    due = db.execute(
                        "SELECT amount_due_da FROM installments WHERE id=?",
                        (allocation["installment_id"],)).fetchone()[0]
                    db.execute(
                        "UPDATE installments SET status=? WHERE id=?",
                        ("paid" if paid_total >= due else "partial",
                         allocation["installment_id"]))
                    remaining = db.execute(
                        """SELECT COUNT(*) FROM installments
                           WHERE contract_id=? AND status NOT IN
                                 ('paid','waived')""",
                        (allocation["contract_id"],)).fetchone()[0]
                    if remaining == 0:
                        db.execute(
                            "UPDATE contracts SET status='completed' "
                            "WHERE id=? AND status='active'",
                            (allocation["contract_id"],))
            record_audit(
                db, actor, "postal_pointage", "imports", None,
                f"مطابقة اقتطاعات بريد من {Path(path).name}: "
                f"{posted_payments} تحصيل بمبلغ {posted_da:,} دج، "
                f"{preview['summary']['unpaid']} لم يسدد، "
                f"{preview['summary']['unknown']} غير معروف، "
                f"{preview['summary']['duplicates']} مكرر")
        return {**preview["summary"],
                "posted_payments": posted_payments,
                "posted_da": posted_da,
                "rows": preview["rows"], "unpaid": preview["unpaid"]}

    def export_pointage_report(self, preview: dict,
                               path: str | Path) -> Path:
        require(self.actor, "imports.manage")
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        workbook = Workbook()
        workbook.remove(workbook.active)
        headers = ["السطر", "الزبون", "رقم الحساب البريدي CCP", "المبلغ",
                   "التاريخ", "المرجع", "الحالة", "ملاحظة"]
        groups = [
            ("من سدد", [r for r in preview["rows"]
                        if r["category"] in ("paid", "partial")]),
            ("من لم يسدد", []),
            ("غير معروف", [r for r in preview["rows"]
                           if r["category"] == "unknown"]),
            ("مكرر", [r for r in preview["rows"]
                      if r["category"] == "duplicate"]),
        ]
        errors = [r for r in preview["rows"] if r["category"] == "error"]
        if errors:
            groups.append(("أخطاء", errors))
        for title, group_rows in groups:
            sheet = workbook.create_sheet(title)
            sheet.sheet_view.rightToLeft = True
            sheet.append(safe_excel_row(headers))
            if title == "من لم يسدد":
                for item in preview["unpaid"]:
                    sheet.append(safe_excel_row([
                        "", item["customer_name"], item["ccp_account"] or "",
                        item["due_da"], item["oldest_due_date"], "",
                        CATEGORY_LABELS["unpaid"],
                        f"{item['installments']} قسط مستحق"]))
            else:
                for row in group_rows:
                    note = " ".join(row["warnings"] + row["errors"])
                    sheet.append(safe_excel_row([
                        row["row"], row.get("customer_name")
                        or row.get("full_name") or "",
                        row.get("ccp_account") or "", row["amount_da"],
                        row.get("deduction_date") or "",
                        row.get("reference") or "",
                        CATEGORY_LABELS[row["category"]], note]))
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
            for cell in sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="0E7569")
                cell.alignment = Alignment(horizontal="center")
            for col in sheet.columns:
                letter = get_column_letter(col[0].column)
                width = min(40, max(13, max(
                    len(str(c.value or "")) for c in col) + 3))
                sheet.column_dimensions[letter].width = width
        workbook.save(target)
        return target
