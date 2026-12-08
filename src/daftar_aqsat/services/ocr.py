"""Offline OCR for customer scans; OCR output always requires human review."""
from pathlib import Path

from PIL import Image
import pytesseract
import fitz


class OCRError(RuntimeError):
    pass


class LocalOCR:
    def __init__(self, tesseract_cmd: str | None = None, languages: str = "ara+fra+eng"):
        if tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
        self.languages = languages

    def extract(self, file_path: str | Path) -> str:
        path = Path(file_path)
        if not path.is_file():
            raise OCRError("ملف الوثيقة غير موجود.")
        try:
            if path.suffix.lower() == ".pdf":
                return self._extract_pdf(path)
            with Image.open(path) as image:
                return pytesseract.image_to_string(image, lang=self.languages).strip()
        except pytesseract.TesseractNotFoundError as exc:
            raise OCRError(
                "لم يتم العثور على Tesseract. ثبّت محرك OCR محلياً وحدد مساره في الإعدادات."
            ) from exc
        except pytesseract.TesseractError as exc:
            raise OCRError(f"تعذر تحليل الصورة بواسطة OCR: {exc}") from exc
        except Exception as exc:
            raise OCRError(f"تعذر قراءة الوثيقة: {exc}") from exc

    def _extract_pdf(self, path: Path) -> str:
        pages_text = []
        with fitz.open(path) as document:
            if document.is_encrypted:
                raise OCRError("ملف PDF محمي بكلمة مرور.")
            if len(document) > 10:
                raise OCRError("الحد الأقصى لمعالجة OCR هو 10 صفحات في كل وثيقة.")
            for page in document:
                text = page.get_text("text").strip()
                if len(text) < 20:
                    pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                    image = Image.frombytes("RGB", [pixmap.width, pixmap.height], pixmap.samples)
                    text = pytesseract.image_to_string(image, lang=self.languages).strip()
                pages_text.append(text)
        return "\n\n".join(pages_text).strip()
