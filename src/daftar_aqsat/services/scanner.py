"""Scanner discovery/import layer (Windows WIA when available).

Direct WIA/TWAIN acquisition needs a real Windows scanner and is verified
only on Windows hardware.  This layer never pretends: discovery returns a
clear status, acquisition raises a clear Arabic error when the platform,
library, or device is absent, and a watched-folder import path always
works with any scanner software that saves PDF/JPG/PNG files.
"""
from __future__ import annotations

import platform
import shutil
from pathlib import Path

from daftar_aqsat.core.document_format import validate_document_file
from daftar_aqsat.core.permissions import require


class ScannerUnavailableError(RuntimeError):
    pass


class ScannerService:
    def __init__(self, actor=None):
        self.actor = actor

    def discover(self) -> dict:
        require(self.actor, "documents.view")
        if platform.system() != "Windows":
            return {"available": False, "devices": [],
                    "message": "المسح المباشر WIA متاح على Windows فقط؛ استورد الملف الممسوح يدويًا."}
        try:
            import win32com.client  # type: ignore  # pywin32, optional on Windows
        except Exception:
            return {"available": False, "devices": [],
                    "message": "مكتبة WIA (pywin32) غير مثبتة؛ استورد الملف الممسوح يدويًا أو ثبّت pywin32."}
        try:
            manager = win32com.client.Dispatch("WIA.DeviceManager")
            devices = [str(info.Properties("Name").Value)
                       for info in manager.DeviceInfos]
        except Exception as exc:
            return {"available": False, "devices": [],
                    "message": f"تعذر اكتشاف الماسح عبر WIA: {exc}"}
        return {"available": bool(devices), "devices": devices,
                "message": "تم العثور على ماسح." if devices else "لا يوجد ماسح WIA متصل."}

    def scan_to_file(self, target_path) -> Path:
        require(self.actor, "documents.manage")
        status = self.discover()
        if not status["available"]:
            raise ScannerUnavailableError(status["message"])
        # Acquisition itself is exercised only on Windows hardware with a
        # real device; keep the call isolated and fail clearly otherwise.
        try:
            import win32com.client  # type: ignore
            dialog = win32com.client.Dispatch("WIA.CommonDialog")
            image = dialog.ShowAcquireImage()
            if image is None:
                raise ScannerUnavailableError("أُلغي المسح أو لم يُرجع الماسح صورة.")
            target = Path(target_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                target.unlink()
            image.SaveFile(str(target))
            validate_document_file(target)
            return target
        except ScannerUnavailableError:
            raise
        except Exception as exc:
            raise ScannerUnavailableError(f"فشل المسح عبر WIA: {exc}") from exc

    def import_from_folder(self, folder) -> list[Path]:
        """List valid scanned documents waiting in a watched folder."""
        require(self.actor, "documents.view")
        root = Path(folder)
        if not root.is_dir():
            raise ScannerUnavailableError("مجلد الملفات الممسوحة غير موجود.")
        found = []
        for path in sorted(root.iterdir()):
            if path.is_file() and path.suffix.lower() in {".pdf", ".jpg", ".jpeg", ".png"}:
                try:
                    validate_document_file(path)
                except Exception:
                    continue
                found.append(path)
        return found
