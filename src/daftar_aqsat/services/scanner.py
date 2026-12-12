"""Scanner discovery and acquisition (Windows WIA, optional TWAIN).

Honesty contract: direct acquisition needs a real Windows scanner and is
only *verified* on Windows hardware.  This layer never pretends:

* discovery reports device names/ids per backend, or a clear Arabic
  reason (wrong platform, missing optional library, no device);
* a specific device can be selected by id (WIA ``DeviceID`` / TWAIN
  source name); scanning works without a dialog, or with the Windows
  WIA dialog / TWAIN UI when ``use_dialog=True``;
* resolution (dpi), colour mode and output format are applied on a
  best-effort basis -- a device that rejects one property still scans,
  and the rejection is recorded in ``ScannerService.last_warnings``;
* the image is written to a temporary file first, its content header
  is validated against the requested format, and only then moved over
  the target.  A failed scan deletes the temporary file and never
  destroys a previously existing target file;
* importing already-scanned PDF/JPG/PNG/TIFF files from a folder always
  works, with any scanner software, on any platform.

Backends are injectable (``wia_dispatch`` / ``twain_loader`` /
``system_name``) so tests can simulate COM/TWAIN without hardware.
"""
from __future__ import annotations

import os
import platform
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from daftar_aqsat.core.document_format import (
    DocumentFormatError, validate_document_file)
from daftar_aqsat.core.permissions import require


class ScannerUnavailableError(RuntimeError):
    """Scanner/platform/library/device unavailable (Arabic message)."""


class ScannerCancelledError(ScannerUnavailableError):
    """The user cancelled the scan dialog; nothing was saved."""


# --- options ------------------------------------------------------------

COLOR_MODES = ("color", "grayscale", "black_white")
COLOR_MODE_LABELS_AR = {
    "color": "ملوّن",
    "grayscale": "تدرّج رمادي",
    "black_white": "أبيض وأسود (نص)",
}
_COLOR_ALIASES = {
    "color": "color", "colour": "color", "rgb": "color",
    "grayscale": "grayscale", "greyscale": "grayscale",
    "gray": "grayscale", "grey": "grayscale",
    "black_white": "black_white", "bw": "black_white",
    "text": "black_white", "lineart": "black_white",
}
# WIA "current intent" values (WIA_IPS_CUR_INTENT).
_WIA_INTENT = {"color": 1, "grayscale": 2, "black_white": 4}
# TWAIN pixel types (TWPT_*).
_TWAIN_PIXEL_TYPE = {"black_white": 0, "grayscale": 1, "color": 2}

IMAGE_FORMATS = ("png", "jpg", "tiff", "pdf")
_FORMAT_ALIASES = {
    "png": "png", "jpg": "jpg", "jpeg": "jpg",
    "tif": "tiff", "tiff": "tiff", "pdf": "pdf",
}
_FORMAT_SUFFIX = {"png": ".png", "jpg": ".jpg", "tiff": ".tiff",
                  "pdf": ".pdf"}
# WIA image format GUIDs (wiaFormat* constants).  PDF is not a WIA
# format: it is produced by converting the scanned PNG locally.
_WIA_FORMAT_GUID = {
    "png": "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}",
    "jpg": "{B96B3CAE-0728-11D3-9D7B-0000F81EF32E}",
    "tiff": "{B96B3CB1-0728-11D3-9D7B-0000F81EF32E}",
}
# WIA item property ids.
_WIA_PROP_INTENT = "6146"     # WIA_IPS_CUR_INTENT
_WIA_PROP_XRES = "6147"       # WIA_IPS_XRES
_WIA_PROP_YRES = "6148"       # WIA_IPS_YRES

MIN_DPI, MAX_DPI = 50, 2400
BACKENDS = ("auto", "wia", "twain")


@dataclass(frozen=True)
class ScannerDevice:
    id: str
    name: str
    backend: str               # "wia" | "twain"
    manufacturer: str = ""
    description: str = ""

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "backend": self.backend,
                "manufacturer": self.manufacturer,
                "description": self.description}


@dataclass(frozen=True)
class ScanOptions:
    """Validated scan settings; invalid values raise Arabic errors."""

    dpi: int = 300
    color_mode: str = "color"
    image_format: str | None = None   # None = infer from target suffix
    backend: str = "auto"
    device_id: str | None = None
    use_dialog: bool = False

    def __post_init__(self):
        dpi = int(self.dpi)
        if not MIN_DPI <= dpi <= MAX_DPI:
            raise ScannerUnavailableError(
                f"الدقة يجب أن تكون بين {MIN_DPI} و{MAX_DPI} نقطة/بوصة.")
        object.__setattr__(self, "dpi", dpi)
        color = _COLOR_ALIASES.get(str(self.color_mode).strip().lower())
        if color is None:
            raise ScannerUnavailableError(
                "وضع اللون غير معروف؛ الخيارات: ملوّن، تدرّج رمادي، "
                "أبيض وأسود.")
        object.__setattr__(self, "color_mode", color)
        if self.image_format is not None:
            fmt = _FORMAT_ALIASES.get(
                str(self.image_format).strip().lower().lstrip("."))
            if fmt is None:
                raise ScannerUnavailableError(
                    "صيغة المسح غير مدعومة؛ الصيغ: PNG وJPG وTIFF وPDF.")
            object.__setattr__(self, "image_format", fmt)
        backend = str(self.backend).strip().lower()
        if backend not in BACKENDS:
            raise ScannerUnavailableError(
                "محرك المسح غير معروف؛ الخيارات: تلقائي، WIA، TWAIN.")
        object.__setattr__(self, "backend", backend)


@dataclass
class _BackendStatus:
    devices: list = field(default_factory=list)
    message: str = ""


def _normalise_format(value, target: Path) -> str:
    if value:
        return value
    fmt = _FORMAT_ALIASES.get(target.suffix.lower().lstrip("."))
    if fmt is None:
        raise ScannerUnavailableError(
            "امتداد ملف الهدف غير مدعوم للمسح؛ استعمل .png أو .jpg "
            "أو .tiff أو .pdf.")
    return fmt


# --- COM helpers (tolerant of pywin32 collection shapes) -----------------

def _collection_items(collection) -> list:
    try:
        return list(collection)
    except Exception:
        pass
    items = []
    count = getattr(collection, "Count", None)
    if isinstance(count, int):
        for index in range(1, count + 1):
            try:
                items.append(collection(index))
            except Exception:
                try:
                    items.append(collection[index])
                except Exception:
                    break
    return items


def _property_value(properties, key):
    """Read a WIA property by name/id; None when absent/unreadable."""
    for getter in (lambda: properties(key),
                   lambda: properties.Item(key),
                   lambda: properties[key]):
        try:
            prop = getter()
        except Exception:
            continue
        value = getattr(prop, "Value", prop)
        return value
    return None


def _set_property(properties, key, value) -> bool:
    for getter in (lambda: properties(key),
                   lambda: properties.Item(key),
                   lambda: properties[key]):
        try:
            prop = getter()
        except Exception:
            continue
        try:
            prop.Value = value
            return True
        except Exception:
            return False
    return False


class ScannerService:
    """Discover scanners and scan documents to validated files.

    ``wia_dispatch`` is a ``win32com.client.Dispatch``-compatible
    callable and ``twain_loader`` returns the optional ``twain`` module;
    both exist for tests/simulation.  In production they default to the
    real optional libraries, imported lazily so the app runs without
    them (file import keeps working).
    """

    def __init__(self, actor=None, *, system_name=None,
                 wia_dispatch=None, twain_loader=None):
        self.actor = actor
        self._system = system_name or platform.system()
        self._wia_dispatch = wia_dispatch
        self._twain_loader = twain_loader
        self.last_warnings: list[str] = []

    # -- discovery ------------------------------------------------------
    def discover(self, backend: str = "auto") -> dict:
        """Device list + Arabic status; never raises for absence."""
        require(self.actor, "documents.view")
        backend = ScanOptions(backend=backend).backend
        statuses = {}
        if backend in ("auto", "wia"):
            statuses["wia"] = self._discover_wia()
        if backend in ("auto", "twain"):
            statuses["twain"] = self._discover_twain()
        devices = [d for s in statuses.values() for d in s.devices]
        if devices:
            names = "، ".join(d.name for d in devices)
            message = f"تم العثور على ماسح: {names}"
        else:
            message = " ".join(
                s.message for s in statuses.values() if s.message) or \
                "لا يوجد ماسح متصل."
        return {
            "available": bool(devices),
            "devices": [d.as_dict() for d in devices],
            "device_names": [d.name for d in devices],
            "backends": {
                name: {"available": bool(s.devices),
                       "devices": [d.as_dict() for d in s.devices],
                       "message": s.message}
                for name, s in statuses.items()},
            "message": message,
        }

    def list_devices(self, backend: str = "auto") -> list[ScannerDevice]:
        require(self.actor, "documents.view")
        backend = ScanOptions(backend=backend).backend
        devices = []
        if backend in ("auto", "wia"):
            devices += self._discover_wia().devices
        if backend in ("auto", "twain"):
            devices += self._discover_twain().devices
        return devices

    def _platform_problem(self, label: str) -> str | None:
        if self._system != "Windows":
            return (f"المسح المباشر {label} متاح على Windows فقط "
                    f"(النظام الحالي: {self._system or 'غير معروف'})؛ "
                    "استورد الملف الممسوح يدويًا.")
        return None

    def _load_wia_dispatch(self):
        if self._wia_dispatch is not None:
            return self._wia_dispatch
        try:
            import win32com.client  # type: ignore  # pywin32, Windows
        except Exception as exc:
            raise ScannerUnavailableError(
                "مكتبة WIA (pywin32) غير مثبتة؛ ثبّتها على Windows أو "
                "استورد الملف الممسوح يدويًا.") from exc
        return win32com.client.Dispatch

    def _load_twain(self):
        if self._twain_loader is not None:
            module = self._twain_loader()
            if module is None:
                raise ScannerUnavailableError(
                    "مكتبة TWAIN الاختيارية (pytwain) غير مثبتة؛ "
                    "ثبّتها أو استعمل WIA أو استورد الملف يدويًا.")
            return module
        try:
            import twain  # type: ignore  # pytwain, optional
        except Exception as exc:
            raise ScannerUnavailableError(
                "مكتبة TWAIN الاختيارية (pytwain) غير مثبتة؛ ثبّتها "
                "أو استعمل WIA أو استورد الملف الممسوح يدويًا.") from exc
        return twain

    @contextmanager
    def _com_session(self):
        """Initialise COM on this thread when using real pywin32."""
        pythoncom = None
        if self._wia_dispatch is None and self._system == "Windows":
            try:
                import pythoncom  # type: ignore
                pythoncom.CoInitialize()
            except Exception:
                pythoncom = None
        try:
            yield
        finally:
            if pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    pass

    def _discover_wia(self) -> _BackendStatus:
        problem = self._platform_problem("WIA")
        if problem:
            return _BackendStatus(message=problem)
        try:
            dispatch = self._load_wia_dispatch()
        except ScannerUnavailableError as exc:
            return _BackendStatus(message=str(exc))
        try:
            with self._com_session():
                manager = dispatch("WIA.DeviceManager")
                devices = []
                for info in _collection_items(manager.DeviceInfos):
                    device_type = _property_value(info.Properties, "Type")
                    # StiDeviceTypeScanner == 1; cameras/video are not
                    # document scanners.  Unknown type stays listed.
                    if device_type is not None:
                        try:
                            if int(device_type) != 1:
                                continue
                        except (TypeError, ValueError):
                            pass
                    name = str(_property_value(info.Properties, "Name")
                               or "ماسح WIA")
                    device_id = str(getattr(info, "DeviceID", "") or name)
                    devices.append(ScannerDevice(
                        id=device_id, name=name, backend="wia",
                        manufacturer=str(_property_value(
                            info.Properties, "Manufacturer") or ""),
                        description=str(_property_value(
                            info.Properties, "Description") or "")))
        except Exception as exc:
            return _BackendStatus(
                message=f"تعذر اكتشاف الماسح عبر WIA: {exc}")
        if not devices:
            return _BackendStatus(
                message="لا يوجد ماسح WIA متصل؛ تأكد من تشغيل الماسح "
                        "وتثبيت تعريفه ثم أعد الاكتشاف.")
        return _BackendStatus(devices=devices, message="ماسح WIA جاهز.")

    def _discover_twain(self) -> _BackendStatus:
        problem = self._platform_problem("TWAIN")
        if problem:
            return _BackendStatus(message=problem)
        try:
            twain = self._load_twain()
        except ScannerUnavailableError as exc:
            return _BackendStatus(message=str(exc))
        manager = None
        try:
            manager = _twain_source_manager(twain)
            names = _twain_source_names(manager)
            devices = [ScannerDevice(id=name, name=name, backend="twain")
                       for name in names if str(name).strip()]
        except Exception as exc:
            return _BackendStatus(
                message=f"تعذر اكتشاف الماسح عبر TWAIN: {exc}")
        finally:
            _twain_destroy(manager)
        if not devices:
            return _BackendStatus(
                message="لا يوجد مصدر TWAIN متاح؛ تأكد من تثبيت تعريف "
                        "الماسح ثم أعد الاكتشاف.")
        return _BackendStatus(devices=devices, message="ماسح TWAIN جاهز.")

    # -- acquisition ----------------------------------------------------
    def scan_to_file(self, target_path, *, device_id=None, backend="auto",
                     dpi=300, color_mode="color", image_format=None,
                     use_dialog=False, options: ScanOptions | None = None
                     ) -> Path:
        """Scan one page to ``target_path``; validated, atomic replace.

        Raises :class:`ScannerUnavailableError` (Arabic) when the
        platform/library/device is missing, the user cancels, or the
        produced file does not match the requested format.  On any
        failure the temporary file is removed and an existing target
        file is left untouched.
        """
        require(self.actor, "documents.manage")
        opts = options or ScanOptions(
            dpi=dpi, color_mode=color_mode, image_format=image_format,
            backend=backend, device_id=device_id, use_dialog=use_dialog)
        target = Path(target_path)
        fmt = _normalise_format(opts.image_format, target)
        if target.suffix and _FORMAT_ALIASES.get(
                target.suffix.lower().lstrip(".")) != fmt:
            raise ScannerUnavailableError(
                f"امتداد ملف الهدف ({target.suffix}) لا يطابق صيغة "
                f"المسح المطلوبة ({fmt.upper()}).")
        self.last_warnings = []
        target.parent.mkdir(parents=True, exist_ok=True)
        # WIA/TWAIN produce an image; PDF is a local conversion of it.
        capture_fmt = "png" if fmt == "pdf" else fmt
        handle, temp_name = tempfile.mkstemp(
            prefix=".scan-", suffix=_FORMAT_SUFFIX[capture_fmt],
            dir=str(target.parent))
        os.close(handle)
        temp = Path(temp_name)
        converted = None
        try:
            self._acquire(temp, capture_fmt, opts)
            self._validate_scan(temp, capture_fmt)
            final = temp
            if fmt == "pdf":
                converted = temp.with_suffix(".pdf")
                _image_to_pdf(temp, converted)
                self._validate_scan(converted, "pdf")
                final = converted
            os.replace(final, target)
            return target
        except ScannerUnavailableError:
            raise
        except Exception as exc:
            raise ScannerUnavailableError(
                f"فشل المسح: {exc}") from exc
        finally:
            for leftover in (temp, converted):
                if leftover is not None:
                    try:
                        leftover.unlink(missing_ok=True)
                    except OSError:
                        pass

    @staticmethod
    def _validate_scan(path: Path, fmt: str) -> None:
        if not path.is_file() or path.stat().st_size <= 0:
            raise ScannerUnavailableError(
                "لم يُرجع الماسح ملفًا صالحًا (ملف فارغ أو مفقود).")
        try:
            validate_document_file(path)
        except (DocumentFormatError, OSError) as exc:
            raise ScannerUnavailableError(
                f"محتوى الملف الممسوح لا يطابق صيغة {fmt.upper()} "
                f"المطلوبة؛ رُفض وحُذف الملف المؤقت. ({exc})") from exc

    def _acquire(self, temp: Path, capture_fmt: str,
                 opts: ScanOptions) -> None:
        order = ("wia", "twain") if opts.backend == "auto" \
            else (opts.backend,)
        problems = []
        for backend in order:
            status = self._discover_wia() if backend == "wia" \
                else self._discover_twain()
            if not status.devices:
                problems.append(status.message)
                continue
            device = self._select_device(status.devices, opts, backend)
            if backend == "wia":
                self._scan_wia(temp, capture_fmt, opts, device)
            else:
                self._scan_twain(temp, capture_fmt, opts, device)
            return
        raise ScannerUnavailableError(
            " ".join(p for p in problems if p)
            or "لا يوجد ماسح متاح للمسح.")

    def _select_device(self, devices, opts, backend):
        if opts.device_id:
            for device in devices:
                if device.id == opts.device_id or \
                        device.name == opts.device_id:
                    return device
            raise ScannerUnavailableError(
                f"الماسح المحدد غير موجود بين أجهزة {backend.upper()} "
                f"المتصلة: {opts.device_id}؛ أعد اكتشاف الأجهزة واختر "
                "ماسحًا متاحًا.")
        if len(devices) > 1 and not opts.use_dialog:
            self.last_warnings.append(
                f"وُجدت {len(devices)} ماسحات {backend.upper()} ولم "
                f"يُحدَّد جهاز؛ استُعمل الأول: {devices[0].name}.")
        return devices[0]

    # WIA ----------------------------------------------------------------
    def _scan_wia(self, temp: Path, capture_fmt: str,
                  opts: ScanOptions, device: ScannerDevice) -> None:
        dispatch = self._load_wia_dispatch()
        guid = _WIA_FORMAT_GUID[capture_fmt]
        try:
            with self._com_session():
                if opts.use_dialog and not opts.device_id:
                    # Windows picker + settings dialog.
                    dialog = dispatch("WIA.CommonDialog")
                    image = dialog.ShowAcquireImage(
                        1, _WIA_INTENT[opts.color_mode], 0, guid,
                        True, True, False)
                    if image is None:
                        raise ScannerCancelledError(
                            "أُلغي المسح من حوار Windows أو لم يُرجع "
                            "الماسح صورة.")
                    self._save_wia_image(image, temp)
                    return
                manager = dispatch("WIA.DeviceManager")
                info = self._find_wia_info(manager, device)
                if info is None:
                    raise ScannerUnavailableError(
                        f"الماسح المحدد غير متصل الآن: {device.name}؛ "
                        "أعد الاكتشاف وحاول مجددًا.")
                connected = info.Connect()
                items = _collection_items(connected.Items)
                if not items:
                    raise ScannerUnavailableError(
                        f"الماسح {device.name} لا يعرض وحدة مسح قابلة "
                        "للاستعمال.")
                item = items[0]
                self._apply_wia_settings(item, opts)
                if opts.use_dialog:
                    dialog = dispatch("WIA.CommonDialog")
                    image = dialog.ShowTransfer(item, guid, False)
                else:
                    image = item.Transfer(guid)
                if image is None:
                    raise ScannerCancelledError(
                        "أُلغي المسح أو لم يُرجع الماسح صورة.")
                self._save_wia_image(image, temp)
        except ScannerUnavailableError:
            raise
        except Exception as exc:
            raise ScannerUnavailableError(
                f"فشل المسح عبر WIA من {device.name}: {exc}") from exc

    @staticmethod
    def _find_wia_info(manager, device: ScannerDevice):
        for info in _collection_items(manager.DeviceInfos):
            info_id = str(getattr(info, "DeviceID", "") or "")
            name = str(_property_value(info.Properties, "Name") or "")
            if info_id == device.id or name == device.name:
                return info
        return None

    def _apply_wia_settings(self, item, opts: ScanOptions) -> None:
        properties = getattr(item, "Properties", None)
        if properties is None:
            self.last_warnings.append(
                "الماسح لا يعرض خصائص قابلة للضبط؛ استُعملت إعداداته "
                "الافتراضية.")
            return
        wanted = (
            (_WIA_PROP_INTENT, _WIA_INTENT[opts.color_mode],
             "وضع اللون"),
            (_WIA_PROP_XRES, opts.dpi, "الدقة الأفقية"),
            (_WIA_PROP_YRES, opts.dpi, "الدقة العمودية"),
        )
        for key, value, label in wanted:
            if not _set_property(properties, key, value):
                self.last_warnings.append(
                    f"رفض الماسح ضبط {label}؛ تابع المسح بإعداداته.")

    @staticmethod
    def _save_wia_image(image, temp: Path) -> None:
        # WIA SaveFile refuses to overwrite an existing file.
        temp.unlink(missing_ok=True)
        image.SaveFile(str(temp))

    # TWAIN --------------------------------------------------------------
    def _scan_twain(self, temp: Path, capture_fmt: str,
                    opts: ScanOptions, device: ScannerDevice) -> None:
        twain = self._load_twain()
        manager = None
        source = None
        bmp_temp = temp.with_suffix(".bmp")
        try:
            manager = _twain_source_manager(twain)
            source = _twain_open_source(manager, device.id)
            if source is None:
                raise ScannerUnavailableError(
                    f"تعذر فتح مصدر TWAIN: {device.name}.")
            self._apply_twain_settings(twain, source, opts)
            _twain_request_acquire(source, show_ui=opts.use_dialog)
            handle = _twain_transfer(twain, source)
            if handle is None:
                raise ScannerCancelledError(
                    "أُلغي المسح عبر TWAIN أو لم يُرجع الماسح صورة.")
            _twain_save_bmp(twain, handle, bmp_temp)
            _convert_image(bmp_temp, temp, capture_fmt)
        except ScannerUnavailableError:
            raise
        except Exception as exc:
            raise ScannerUnavailableError(
                f"فشل المسح عبر TWAIN من {device.name}: {exc}") from exc
        finally:
            bmp_temp.unlink(missing_ok=True)
            _twain_destroy(source)
            _twain_destroy(manager)

    def _apply_twain_settings(self, twain, source,
                              opts: ScanOptions) -> None:
        # Capability ids / types fall back to the TWAIN spec numbers
        # when the optional library does not expose the constants.
        caps = (
            (getattr(twain, "ICAP_PIXELTYPE", 0x0101),
             getattr(twain, "TWTY_UINT16", 4),
             _TWAIN_PIXEL_TYPE[opts.color_mode], "وضع اللون"),
            (getattr(twain, "ICAP_XRESOLUTION", 0x1018),
             getattr(twain, "TWTY_FIX32", 7),
             float(opts.dpi), "الدقة الأفقية"),
            (getattr(twain, "ICAP_YRESOLUTION", 0x1019),
             getattr(twain, "TWTY_FIX32", 7),
             float(opts.dpi), "الدقة العمودية"),
        )
        setter = getattr(source, "SetCapability", None) or \
            getattr(source, "set_capability", None)
        if setter is None:
            self.last_warnings.append(
                "مكتبة TWAIN لا تعرض ضبط القدرات؛ استُعملت إعدادات "
                "الماسح الافتراضية.")
            return
        for cap, cap_type, value, label in caps:
            try:
                setter(cap, cap_type, value)
            except Exception:
                self.last_warnings.append(
                    f"رفض الماسح ضبط {label} عبر TWAIN؛ تابع المسح "
                    "بإعداداته.")

    # -- watched folder ---------------------------------------------------
    def import_from_folder(self, folder) -> list[Path]:
        """List valid scanned documents waiting in a watched folder."""
        require(self.actor, "documents.view")
        root = Path(folder)
        if not root.is_dir():
            raise ScannerUnavailableError(
                "مجلد الملفات الممسوحة غير موجود.")
        found = []
        for path in sorted(root.iterdir()):
            if path.is_file() and path.suffix.lower() in {
                    ".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff"}:
                try:
                    validate_document_file(path)
                except Exception:
                    continue
                found.append(path)
        return found


# --- TWAIN adapter (pytwain old/new API shapes) ---------------------------

def _twain_source_manager(twain):
    factory = getattr(twain, "SourceManager", None)
    if factory is None:
        raise ScannerUnavailableError(
            "مكتبة TWAIN المثبتة لا تعرض SourceManager؛ حدّث pytwain "
            "أو استعمل WIA.")
    try:
        return factory(0)
    except TypeError:
        return factory()


def _twain_source_names(manager) -> list:
    for name in ("GetSourceList", "get_source_list", "source_list"):
        method = getattr(manager, name, None)
        if callable(method):
            return list(method() or [])
    raise ScannerUnavailableError(
        "مكتبة TWAIN لا تعرض قائمة المصادر؛ حدّث pytwain أو استعمل WIA.")


def _twain_open_source(manager, source_name):
    for name in ("OpenSource", "open_source"):
        method = getattr(manager, name, None)
        if callable(method):
            return method(source_name)
    raise ScannerUnavailableError(
        "مكتبة TWAIN لا تعرض فتح مصدر؛ حدّث pytwain أو استعمل WIA.")


def _twain_request_acquire(source, *, show_ui: bool) -> None:
    for name in ("RequestAcquire", "request_acquire"):
        method = getattr(source, name, None)
        if callable(method):
            try:
                method(1 if show_ui else 0, 0)
            except TypeError:
                method(show_ui=show_ui)
            return
    raise ScannerUnavailableError(
        "مكتبة TWAIN لا تعرض بدء المسح؛ حدّث pytwain أو استعمل WIA.")


def _twain_transfer(twain, source):
    for name in ("XferImageNatively", "xfer_image_natively"):
        method = getattr(source, name, None)
        if callable(method):
            result = method()
            # pytwain returns (handle, remaining_count).
            if isinstance(result, (tuple, list)):
                return result[0] if result else None
            return result
    raise ScannerUnavailableError(
        "مكتبة TWAIN لا تعرض نقل الصورة؛ حدّث pytwain أو استعمل WIA.")


def _twain_save_bmp(twain, handle, path: Path) -> None:
    for name in ("DIBToBMFile", "dib_to_bm_file", "DIBToBMPFile"):
        method = getattr(twain, name, None)
        if callable(method):
            path.unlink(missing_ok=True)
            method(handle, str(path))
            return
    raise ScannerUnavailableError(
        "مكتبة TWAIN لا تعرض حفظ الصورة؛ حدّث pytwain أو استعمل WIA.")


def _twain_destroy(obj) -> None:
    if obj is None:
        return
    for name in ("destroy", "Destroy", "close", "Close"):
        method = getattr(obj, name, None)
        if callable(method):
            try:
                method()
            except Exception:
                pass
            return


# --- local image conversion (Pillow is a runtime dependency) --------------

def _convert_image(source: Path, target: Path, fmt: str) -> None:
    try:
        from PIL import Image
    except Exception as exc:
        raise ScannerUnavailableError(
            "مكتبة Pillow غير متاحة لتحويل صورة الماسح إلى "
            f"{fmt.upper()}.") from exc
    target.unlink(missing_ok=True)
    with Image.open(source) as image:
        image.load()
        if fmt == "jpg" and image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        image.save(target, format={"png": "PNG", "jpg": "JPEG",
                                   "tiff": "TIFF"}[fmt])


def _image_to_pdf(source: Path, target: Path) -> None:
    try:
        from PIL import Image
    except Exception as exc:
        raise ScannerUnavailableError(
            "مكتبة Pillow غير متاحة لتحويل المسح إلى PDF.") from exc
    target.unlink(missing_ok=True)
    with Image.open(source) as image:
        image.load()
        image.convert("RGB").save(target, "PDF", resolution=300.0)
