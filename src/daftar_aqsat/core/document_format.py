"""Content sniffing for customer document scans.

The extension alone is never trusted: the file header must match the
format the extension claims, both when a document is archived and when
a backup is validated before restore.
"""
from __future__ import annotations

from pathlib import Path

_SIGNATURES = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".tif": (b"II*\x00", b"MM\x00*"),
    ".tiff": (b"II*\x00", b"MM\x00*"),
}

ALLOWED_DOCUMENT_EXTENSIONS = frozenset(_SIGNATURES)


class DocumentFormatError(ValueError):
    pass


def validate_document_header(header: bytes, suffix: str) -> None:
    suffix = suffix.lower()
    signatures = _SIGNATURES.get(suffix)
    if signatures is None:
        raise DocumentFormatError("الصيغ المسموحة: PDF وPNG وJPG وTIFF.")
    if not any(header.startswith(signature) for signature in signatures):
        raise DocumentFormatError(
            "محتوى الملف لا يطابق صيغته المعلنة؛ رُفضت الوثيقة لحماية الأرشيف.")


def validate_document_file(path: str | Path) -> None:
    candidate = Path(path)
    with candidate.open("rb") as handle:
        header = handle.read(16)
    validate_document_header(header, candidate.suffix)
