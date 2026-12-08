"""Local-only document storage linked to customer records."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import mimetypes
import shutil
import uuid

from daftar_aqsat.database.connection import connect


ALLOWED_TYPES = {"national_id", "residence_certificate", "crossed_cheque", "salary_slip", "other"}
ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}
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
    def __init__(self, database_path: str | Path, data_directory: str | Path):
        self.database_path = Path(database_path)
        self.data_directory = Path(data_directory).resolve()
        self.documents_directory = self.data_directory / "documents"

    def add(self, customer_id: int, document_type: str, source_path: str | Path) -> StoredDocument:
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
                    (customer_id, document_type, relative_path, original_name, ocr_status)
                    VALUES (?, ?, ?, ?, 'pending')""",
                    (customer_id, document_type, relative, source.name),
                )
                document_id = cursor.lastrowid
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return StoredDocument(document_id, customer_id, document_type, relative, source.name, digest, size)

    def resolve(self, relative_path: str) -> Path:
        candidate = (self.data_directory / relative_path).resolve()
        if self.data_directory not in candidate.parents:
            raise DocumentStorageError("مسار الوثيقة غير صالح.")
        if not candidate.is_file():
            raise DocumentStorageError("ملف الوثيقة غير موجود في مخزن البيانات.")
        return candidate

    def list_for_customer(self, customer_id: int) -> list[dict]:
        with connect(self.database_path) as db:
            rows = db.execute(
                """SELECT id, customer_id, document_type, relative_path, original_name,
                issue_date, expiry_date, ocr_status, created_at
                FROM customer_documents WHERE customer_id=? ORDER BY created_at DESC""",
                (customer_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_ocr_result(self, document_id: int, extracted_text: str, reviewed: bool = False) -> None:
        status = "reviewed" if reviewed else "pending"
        with connect(self.database_path) as db:
            cur = db.execute(
                "UPDATE customer_documents SET ocr_text=?, ocr_status=?, verified_at=CASE WHEN ?=1 THEN CURRENT_TIMESTAMP ELSE NULL END WHERE id=?",
                (extracted_text, status, int(reviewed), document_id),
            )
            if cur.rowcount == 0:
                raise DocumentStorageError("الوثيقة غير موجودة.")
