"""Offline OCR for customer scans; OCR output always requires human review.

Safety bounds: image dimensions/pixels and rendered PDF page size are
capped before Tesseract sees them, each page is a cancellation point, and
progress is reported per page so the UI can run this on a worker thread
with a progress dialog instead of freezing.
"""
import os
from pathlib import Path
import shutil
import sys
import threading

from PIL import Image
import pytesseract
import fitz


class OCRError(RuntimeError):
    pass


class OCRCancelled(OCRError):
    """Raised when the user cancels; no partial result is saved as final."""


MAX_IMAGE_WIDTH = 6000
MAX_IMAGE_HEIGHT = 6000
MAX_IMAGE_PIXELS = 25_000_000
MAX_PDF_PAGES = 10
# Rendered at 2x; a page whose pixmap would exceed this is rejected
# before allocation rather than exhausting memory.
MAX_PAGE_PIXELS = 25_000_000
OCR_TIMEOUT_SECONDS = 120
REQUIRED_LANGUAGES = ("ara", "fra", "eng")


def bundled_tesseract_dir() -> Path | None:
    """Directory of a Tesseract bundled with the offline package, if any.

    The Windows build script copies a verified Tesseract into
    ``tesseract/`` next to the executable (``sys._MEIPASS`` when frozen).
    ``DAFTAR_TESSERACT_DIR`` overrides it for development/support.
    """
    override = os.environ.get("DAFTAR_TESSERACT_DIR")
    candidates = []
    if override:
        candidates.append(Path(override))
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "tesseract")
    candidates.append(Path(sys.executable).resolve().parent / "tesseract")
    for candidate in candidates:
        if (candidate / "tesseract.exe").is_file() or (
                candidate / "tesseract").is_file():
            return candidate
    return None


def check_tesseract_installation(directory: str | Path) -> list[str]:
    """Problems with a Tesseract directory; empty list means usable.

    Used by the build script documentation and at runtime so a missing
    language file fails clearly instead of producing empty OCR text.
    """
    root = Path(directory)
    problems = []
    if not ((root / "tesseract.exe").is_file()
            or (root / "tesseract").is_file()):
        problems.append(f"ملف tesseract التنفيذي غير موجود في {root}")
    tessdata = root / "tessdata"
    for language in REQUIRED_LANGUAGES:
        if not (tessdata / f"{language}.traineddata").is_file():
            problems.append(
                f"ملف لغة OCR مفقود: tessdata/{language}.traineddata")
    return problems


def _check_image_size(width: int, height: int, label: str = "الصورة") -> None:
    if width <= 0 or height <= 0:
        raise OCRError(f"{label} بأبعاد غير صالحة.")
    if (width > MAX_IMAGE_WIDTH or height > MAX_IMAGE_HEIGHT
            or width * height > MAX_IMAGE_PIXELS):
        raise OCRError(
            f"{label} كبيرة جدًا لمعالجة OCR ({width}×{height}). "
            f"الحد الأقصى {MAX_IMAGE_WIDTH}×{MAX_IMAGE_HEIGHT} "
            f"و{MAX_IMAGE_PIXELS:,} بكسل؛ صغّر المسح أو قصّه ثم حاول مجددًا.")


class LocalOCR:
    def __init__(self, tesseract_cmd: str | None = None,
                 languages: str = "ara+fra+eng"):
        self.tesseract_cmd = tesseract_cmd or self._discover()
        if self.tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = self.tesseract_cmd
        self.languages = languages

    @staticmethod
    def _discover() -> str | None:
        bundled = bundled_tesseract_dir()
        if bundled is not None:
            exe = bundled / "tesseract.exe"
            return str(exe if exe.is_file() else bundled / "tesseract")
        return shutil.which("tesseract")

    def extract(self, file_path: str | Path, progress=None,
                cancel_event: threading.Event | None = None) -> str:
        """Extract text; ``progress(done, total)`` and cooperative cancel.

        Cancellation is checked before each page/image.  A single
        Tesseract call is bounded by ``OCR_TIMEOUT_SECONDS``; cancelling
        during it discards the result when it returns.
        """
        path = Path(file_path)
        if not path.is_file():
            raise OCRError("ملف الوثيقة غير موجود.")
        self._check_cancel(cancel_event)
        try:
            if path.suffix.lower() == ".pdf":
                return self._extract_pdf(path, progress, cancel_event)
            with Image.open(path) as image:
                _check_image_size(image.width, image.height)
                image.load()
                if progress:
                    progress(0, 1)
                text = pytesseract.image_to_string(
                    image, lang=self.languages,
                    timeout=OCR_TIMEOUT_SECONDS).strip()
            self._check_cancel(cancel_event)
            if progress:
                progress(1, 1)
            return text
        except OCRCancelled:
            raise
        except pytesseract.TesseractNotFoundError as exc:
            raise OCRError(
                "لم يتم العثور على Tesseract. ثبّت محرك OCR محلياً وحدد مساره في الإعدادات."
            ) from exc
        except RuntimeError as exc:
            # pytesseract raises RuntimeError on timeout.
            raise OCRError(
                f"تجاوز OCR المهلة القصوى ({OCR_TIMEOUT_SECONDS} ثانية) أو تعذر: {exc}"
            ) from exc
        except pytesseract.TesseractError as exc:
            raise OCRError(f"تعذر تحليل الصورة بواسطة OCR: {exc}") from exc
        except OCRError:
            raise
        except Exception as exc:
            raise OCRError(f"تعذر قراءة الوثيقة: {exc}") from exc

    @staticmethod
    def _check_cancel(cancel_event) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise OCRCancelled("أُلغي استخراج النص بطلب المستخدم.")

    def _extract_pdf(self, path: Path, progress=None, cancel_event=None) -> str:
        pages_text = []
        with fitz.open(path) as document:
            if document.is_encrypted:
                raise OCRError("ملف PDF محمي بكلمة مرور.")
            if len(document) > MAX_PDF_PAGES:
                raise OCRError(
                    f"الحد الأقصى لمعالجة OCR هو {MAX_PDF_PAGES} صفحات في كل وثيقة.")
            total = len(document)
            for index, page in enumerate(document):
                self._check_cancel(cancel_event)
                if progress:
                    progress(index, total)
                text = page.get_text("text").strip()
                if len(text) < 20:
                    rect = page.rect
                    width = int(rect.width * 2)
                    height = int(rect.height * 2)
                    if width * height > MAX_PAGE_PIXELS:
                        raise OCRError(
                            f"صفحة PDF رقم {index + 1} كبيرة جدًا لمعالجة OCR "
                            f"({width}×{height} بعد التصيير).")
                    pixmap = page.get_pixmap(
                        matrix=fitz.Matrix(2, 2), alpha=False)
                    _check_image_size(pixmap.width, pixmap.height,
                                      f"صفحة PDF رقم {index + 1}")
                    image = Image.frombytes(
                        "RGB", [pixmap.width, pixmap.height], pixmap.samples)
                    text = pytesseract.image_to_string(
                        image, lang=self.languages,
                        timeout=OCR_TIMEOUT_SECONDS).strip()
                pages_text.append(text)
                if progress:
                    progress(index + 1, total)
        self._check_cancel(cancel_event)
        return "\n\n".join(pages_text).strip()
