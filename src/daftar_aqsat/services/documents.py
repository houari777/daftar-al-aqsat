"""Local-only document storage linked to customer records."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import mimetypes
import shutil
import uuid

from daftar_aqsat.core.document_format import (
    ALLOWED_DOCUMENT_EXTENSIONS, DocumentFormatError, validate_document_file)
from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.core.local_time import local_now_str
from daftar_aqsat.database.connection import connect


ALLOWED_TYPES = {"national_id", "residence_certificate", "crossed_cheque", "salary_slip", "other"}
ALLOWED_EXTENSIONS = set(ALLOWED_DOCUMENT_EXTENSIONS)
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class StoredDocument:
    id: int
    customer_id: int
    document_type: str
    relative_path: str
    original_name: str
    sha256_digest: str
    size_bytes: int


class DocumentStorageError(ValueError):
    pass


class DocumentService:
    def __init__(self, database_path: str | Path, data_directory: str | Path, actor=None):
        self.actor = actor
        self.database_path = Path(database_path)
        self.data_directory = Path(data_directory).resolve()
        self.documents_directory = self.data_directory / "documents"

    def add(self, customer_id: int, document_type: str, source_path: str | Path) -> StoredDocument:
        require(self.actor, "documents.manage")
        source = Path(source_path)
        if document_type not in ALLOWED_TYPES:
            raise DocumentStorageError("نوع الوثيقة غير معروف.")
        if not source.is_file():
            raise DocumentStorageError("ملف الوثيقة غير موجود.")
        suffix = source.suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            raise DocumentStorageError("الصيغ المسموحة: PDF وPNG وJPG وTIFF.")
        size = source.stat().st_size
        if size <= 0 or size > MAX_DOCUMENT_BYTES:
            raise DocumentStorageError("حجم الملف غير صالح أو يتجاوز 20 ميغابايت.")

        with connect(self.database_path) as db:
            if db.execute("SELECT 1 FROM customers WHERE id=?", (customer_id,)).fetchone() is None:
                raise DocumentStorageError("الزبون غير موجود.")

        try:
            validate_document_file(source)
        except DocumentFormatError as exc:
            raise DocumentStorageError(str(exc)) from exc
        digest = sha256(source.read_bytes()).hexdigest()
        target_dir = self.documents_directory / f"customer_{customer_id:08d}"
        target_dir.mkdir(parents=True, exist_ok=True)
        target_name = f"{uuid.uuid4().hex}{suffix}"
        target = target_dir / target_name
        shutil.copy2(source, target)
        relative = target.relative_to(self.data_directory).as_posix()
        try:
            with connect(self.database_path) as db:
                cursor = db.execute(
                    """INSERT INTO customer_documents
                    (customer_id, document_type, relative_path, original_name,
                     ocr_status, sha256_digest, size_bytes)
                    VALUES (?, ?, ?, ?, 'pending', ?, ?)""",
                    (customer_id, document_type, relative, source.name, digest, size),
                )
                document_id = cursor.lastrowid
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return StoredDocument(document_id, customer_id, document_type, relative, source.name, digest, size)

    def resolve(self, relative_path: str) -> Path:
        require(self.actor, "documents.manage")
        candidate = (self.data_directory / relative_path).resolve()
        # Documents live only under documents/; a tampered relative_path
        # must never point at the database or any other app file.
        if self.documents_directory.resolve() not in candidate.parents:
            raise DocumentStorageError("مسار الوثيقة غير صالح.")
        if not candidate.is_file():
            raise DocumentStorageError("ملف الوثيقة غير موجود في مخزن البيانات.")
        self._verify_stored_digest(relative_path, candidate)
        return candidate

    def _verify_stored_digest(self, relative_path: str, candidate: Path) -> None:
        with connect(self.database_path) as db:
            columns = {row[1] for row in db.execute(
                "PRAGMA table_info(customer_documents)")}
            if "sha256_digest" not in columns:
                return
            row = db.execute(
                "SELECT sha256_digest FROM customer_documents "
                "WHERE relative_path=?", (relative_path,)).fetchone()
        if row is None or not row[0]:
            return
        if sha256(candidate.read_bytes()).hexdigest() != row[0]:
            raise DocumentStorageError(
                "بصمة الوثيقة لا تطابق المسجل في قاعدة البيانات؛ "
                "قد يكون الملف استُبدل أو تلف، فلم يُفتح.")

    def verify_document(self, document_id: int) -> Path:
        """Resolve a document by id, verifying content and SHA-256."""
        require(self.actor, "documents.manage")
        with connect(self.database_path) as db:
            row = db.execute(
                "SELECT relative_path FROM customer_documents WHERE id=?",
                (document_id,)).fetchone()
        if row is None:
            raise DocumentStorageError("الوثيقة غير موجودة.")
        path = self.resolve(row[0])
        try:
            validate_document_file(path)
        except DocumentFormatError as exc:
            raise DocumentStorageError(str(exc)) from exc
        return path

    def list_for_customer(self, customer_id: int) -> list[dict]:
        require(self.actor, "documents.manage")
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT id, customer_id, document_type, relative_path, original_name,
                issue_date, expiry_date, ocr_status, verified_by, verified_at,
                sha256_digest, size_bytes, created_at
                FROM customer_documents WHERE customer_id=? ORDER BY created_at DESC""",
                (customer_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_ocr_result(self, document_id: int, extracted_text: str, reviewed: bool = False) -> None:
        require(self.actor, "documents.manage")
        status = "reviewed" if reviewed else "pending"
        with connect(self.database_path) as db:
            verified_by = self.actor.id if (reviewed and self.actor) else None
            cur = db.execute(
                "UPDATE customer_documents SET ocr_text=?, ocr_status=?, "
                "verified_by=?, "
                "verified_at=CASE WHEN ?=1 THEN ? ELSE NULL END WHERE id=?",
                (extracted_text, status, verified_by, int(reviewed),
                 local_now_str(), document_id),
            )
            if cur.rowcount == 0:
                raise DocumentStorageError("الوثيقة غير موجودة.")
