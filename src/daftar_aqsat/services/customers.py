"""Customer operations with validation and duplicate-ID protection."""
from dataclasses import dataclass
from pathlib import Path
import re
import sqlite3

from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.core.local_time import local_now_str
from daftar_aqsat.core.pagination import DEFAULT_PAGE_SIZE, Page, normalize_page
from daftar_aqsat.database.connection import connect


@dataclass(frozen=True)
class Customer:
    id: int
    customer_code: str
    full_name: str
    national_id: str | None
    phone: str | None
    address: str | None
    employment: str | None
    notes: str | None
    ccp_account: str | None = None


class CustomerValidationError(ValueError):
    """Raised when customer input is incomplete or invalid."""


class DuplicateNationalIdError(CustomerValidationError):
    """Raised when a national ID is already assigned to another customer."""


def _clean(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def _validate(full_name: str, national_id: str | None, phone: str | None) -> tuple[str, str | None, str | None]:
    name = (full_name or "").strip()
    if len(name) < 3:
        raise CustomerValidationError("يجب إدخال الاسم واللقب بشكل صحيح.")
    identity = _clean(national_id)
    if identity and not re.fullmatch(r"[0-9]{8,18}", identity):
        raise CustomerValidationError("رقم التعريف يجب أن يحتوي على 8 إلى 18 رقماً.")
    telephone = _clean(phone)
    if telephone and not re.fullmatch(r"[0-9+() .-]{7,20}", telephone):
        raise CustomerValidationError("رقم الهاتف غير صالح.")
    return name, identity, telephone


def _row_to_customer(row: sqlite3.Row) -> Customer:
    return Customer(
        id=row["id"], customer_code=row["customer_code"], full_name=row["full_name"],
        national_id=row["national_id"], phone=row["phone"], address=row["address"],
        employment=row["employment"], notes=row["notes"],
        ccp_account=row["ccp_account"] if "ccp_account" in row.keys() else None,
    )


class CustomerService:
    """CRUD operations; amounts and sensitive documents are deliberately out of this service."""

    def __init__(self, database_path: str | Path, actor=None):
        self.actor = actor
        self.database_path = Path(database_path)

    def create(
        self, full_name: str, national_id: str | None = None,
        phone: str | None = None, address: str | None = None,
        employment: str | None = None, notes: str | None = None,
        ccp_account: str | None = None,
    ) -> Customer:
        require(self.actor, "customers.create")
        name, identity, telephone = _validate(full_name, national_id, phone)
        code = self._next_code()
        try:
            with connect(self.database_path) as db:
                cursor = db.execute(
                    """INSERT INTO customers
                    (customer_code, full_name, national_id, phone, address, employment, notes, ccp_account)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (code, name, identity, telephone, _clean(address), _clean(employment), _clean(notes), _clean(ccp_account)),
                )
                row = db.execute("SELECT * FROM customers WHERE id = ?", (cursor.lastrowid,)).fetchone()
                return _row_to_customer(row)
        except sqlite3.IntegrityError as exc:
            if identity:
                raise DuplicateNationalIdError("يوجد زبون مسجل بنفس رقم التعريف.") from exc
            raise

    def update(
        self, customer_id: int, full_name: str, national_id: str | None = None,
        phone: str | None = None, address: str | None = None,
        employment: str | None = None, notes: str | None = None,
        ccp_account: str | None = None,
    ) -> Customer:
        require(self.actor, "customers.update")
        name, identity, telephone = _validate(full_name, national_id, phone)
        try:
            with connect(self.database_path) as db:
                cursor = db.execute(
                    """UPDATE customers SET full_name=?, national_id=?, phone=?, address=?,
                    employment=?, notes=?, ccp_account=?, updated_at=? WHERE id=?""",
                    (name, identity, telephone, _clean(address), _clean(employment), _clean(notes), _clean(ccp_account), local_now_str(), customer_id),
                )
                if cursor.rowcount == 0:
                    raise LookupError("الزبون المطلوب غير موجود.")
                row = db.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
                return _row_to_customer(row)
        except sqlite3.IntegrityError as exc:
            if identity:
                raise DuplicateNationalIdError("يوجد زبون آخر مسجل بنفس رقم التعريف.") from exc
            raise

    def get(self, customer_id: int) -> Customer:
        require(self.actor, "customers.view")
        with connect(self.database_path) as db:
            row = db.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
        if row is None:
            raise LookupError("الزبون المطلوب غير موجود.")
        return _row_to_customer(row)

    _SEARCH_WHERE = """(? = '%%' OR full_name LIKE ? OR customer_code LIKE ?
                       OR COALESCE(national_id, '') LIKE ? OR COALESCE(phone, '') LIKE ?
                       OR COALESCE(ccp_account, '') LIKE ?)"""

    def count(self, search: str = "") -> int:
        require(self.actor, "customers.view")
        term = f"%{search.strip()}%"
        with connect(self.database_path) as db:
            return int(db.execute(
                f"SELECT COUNT(*) FROM customers WHERE {self._SEARCH_WHERE}",
                (term,) * 6).fetchone()[0])

    def list_page(self, search: str = "", page: int = 1,
                  page_size: int = DEFAULT_PAGE_SIZE) -> Page[Customer]:
        total = self.count(search)
        current, size, offset = normalize_page(page, page_size, total)
        return Page(self.list(search, limit=size, offset=offset),
                    total, current, size)

    def list(self, search: str = "", limit: int = 500, offset: int = 0) -> list[Customer]:
        require(self.actor, "customers.view")
        term = f"%{search.strip()}%"
        with connect(self.database_path) as db:
            rows = db.execute(
                f"""SELECT * FROM customers
                WHERE {self._SEARCH_WHERE}
                ORDER BY full_name COLLATE NOCASE LIMIT ? OFFSET ?""",
                (term, term, term, term, term, term, max(1, min(limit, 1000)), max(0, offset)),
            ).fetchall()
        return [_row_to_customer(row) for row in rows]

    def delete(self, customer_id: int) -> None:
        require(self.actor, "customers.delete")
        with connect(self.database_path) as db:
            try:
                cursor = db.execute("DELETE FROM customers WHERE id=?", (customer_id,))
            except sqlite3.IntegrityError as exc:
                raise CustomerValidationError(
                    "لا يمكن حذف هذا الزبون لوجود عقود أو عمليات مرتبطة به. يمكنك تعطيله أو أرشفة ملفه."
                ) from exc
            if cursor.rowcount == 0:
                raise LookupError("الزبون المطلوب غير موجود.")

    def _next_code(self) -> str:
        with connect(self.database_path) as db:
            row = db.execute(
                "SELECT COALESCE(MAX(id), 0) + 1 AS next_id FROM customers"
            ).fetchone()
        return f"CUS-{row['next_id']:06d}"
