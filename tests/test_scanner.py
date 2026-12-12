"""Scanner layer tests with simulated COM/TWAIN (no real hardware).

These tests prove the service logic -- discovery, device selection,
settings, dialog/no-dialog flows, format validation and failure
cleanup -- against fakes.  They do NOT prove a physical scanner works;
that remains a Windows manual test (docs/WINDOWS_MANUAL_TEST.md).
"""
from types import SimpleNamespace

import pytest
from PIL import Image

from daftar_aqsat.core.permissions import Actor, PermissionDenied
from daftar_aqsat.services.scanner import (
    ScanOptions, ScannerCancelledError, ScannerService,
    ScannerUnavailableError)

PNG_GUID = "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}"
JPG_GUID = "{B96B3CAE-0728-11D3-9D7B-0000F81EF32E}"
_GUID_FORMAT = {PNG_GUID: "PNG",
                JPG_GUID: "JPEG",
                "{B96B3CB1-0728-11D3-9D7B-0000F81EF32E}": "TIFF"}


# --- fake WIA COM ---------------------------------------------------------

class FakeProperty:
    def __init__(self, value, reject_set=False):
        self._value = value
        self.reject_set = reject_set

    @property
    def Value(self):
        return self._value

    @Value.setter
    def Value(self, value):
        if self.reject_set:
            raise OSError("device rejected the value")
        self._value = value


class FakeProperties:
    def __init__(self, values):
        self._props = {k: v if isinstance(v, FakeProperty)
                       else FakeProperty(v) for k, v in values.items()}

    def __call__(self, key):
        return self._props[str(key)]


class FakeImage:
    def __init__(self, guid=PNG_GUID, corrupt=False):
        self.guid = guid
        self.corrupt = corrupt

    def SaveFile(self, path):
        if self.corrupt:
            with open(path, "wb") as handle:
                handle.write(b"this is not an image")
            return
        Image.new("RGB", (8, 8), "white").save(
            path, format=_GUID_FORMAT[self.guid])


class FakeItem:
    def __init__(self, reject_dpi=False):
        self.Properties = FakeProperties({
            "6146": 1,
            "6147": FakeProperty(200, reject_set=reject_dpi),
            "6148": 200,
        })
        self.transfers = []

    def Transfer(self, guid):
        self.transfers.append(guid)
        return FakeImage(guid)


class FakeDeviceInfo:
    def __init__(self, device_id, name, device_type=1, item=None):
        self.DeviceID = device_id
        self.Properties = FakeProperties({
            "Name": name, "Manufacturer": "ACME",
            "Description": f"{name} desc", "Type": device_type})
        self.item = item or FakeItem()
        self.connected = False

    def Connect(self):
        self.connected = True
        return SimpleNamespace(Items=[self.item])


class FakeDialog:
    def __init__(self, image="default"):
        self.image = FakeImage() if image == "default" else image
        self.acquire_calls = []
        self.transfer_calls = []

    def ShowAcquireImage(self, *args):
        self.acquire_calls.append(args)
        if isinstance(self.image, FakeImage) and len(args) > 3:
            self.image.guid = args[3]
        return self.image

    def ShowTransfer(self, item, guid, cancel_error):
        self.transfer_calls.append((item, guid, cancel_error))
        return FakeImage(guid) if self.image is not None else None


def make_wia(infos, dialog=None):
    dialog = dialog or FakeDialog()
    manager = SimpleNamespace(DeviceInfos=infos)

    def dispatch(prog_id):
        if prog_id == "WIA.DeviceManager":
            return manager
        if prog_id == "WIA.CommonDialog":
            return dialog
        raise AssertionError(prog_id)

    return dispatch, dialog


def wia_service(infos, dialog=None, **kwargs):
    dispatch, dialog = make_wia(infos, dialog)
    service = ScannerService(system_name="Windows", wia_dispatch=dispatch,
                             twain_loader=lambda: None, **kwargs)
    return service, dialog


# --- fake TWAIN -----------------------------------------------------------

class FakeTwainSource:
    def __init__(self, name):
        self.name = name
        self.capabilities = []
        self.acquire_calls = []
        self.destroyed = False

    def SetCapability(self, cap, cap_type, value):
        self.capabilities.append((cap, cap_type, value))

    def RequestAcquire(self, show_ui, modal):
        self.acquire_calls.append((show_ui, modal))

    def XferImageNatively(self):
        return ("fake-handle", 0)

    def destroy(self):
        self.destroyed = True


def make_twain(names=("TWAIN Scanner",)):
    created = {}

    class FakeSourceManager:
        def __init__(self, parent=0):
            self.destroyed = False
            created["manager"] = self

        def GetSourceList(self):
            return list(names)

        def OpenSource(self, name):
            source = FakeTwainSource(name)
            created["source"] = source
            return source

        def destroy(self):
            self.destroyed = True

    def dib_to_bm_file(handle, path):
        assert handle == "fake-handle"
        Image.new("RGB", (8, 8), "white").save(path, format="BMP")

    module = SimpleNamespace(
        SourceManager=FakeSourceManager, DIBToBMFile=dib_to_bm_file,
        ICAP_PIXELTYPE=0x0101, ICAP_XRESOLUTION=0x1018,
        ICAP_YRESOLUTION=0x1019, TWTY_UINT16=4, TWTY_FIX32=7)
    return module, created


# --- platform / library absence ------------------------------------------

def test_non_windows_discovery_and_scan_messages(tmp_path):
    service = ScannerService(system_name="Linux")
    status = service.discover()
    assert status["available"] is False
    assert status["devices"] == []
    assert "Windows فقط" in status["message"]
    target = tmp_path / "scan.png"
    with pytest.raises(ScannerUnavailableError, match="Windows"):
        service.scan_to_file(target)
    assert not target.exists()


def test_windows_without_libraries_reports_both(tmp_path):
    # No injected dispatch: win32com is absent on this test machine,
    # and the TWAIN loader reports the optional library missing.
    service = ScannerService(system_name="Windows",
                             twain_loader=lambda: None)
    status = service.discover()
    assert status["available"] is False
    assert "pywin32" in status["backends"]["wia"]["message"]
    assert "pytwain" in status["backends"]["twain"]["message"]
    target = tmp_path / "scan.png"
    target.write_bytes(b"previous")
    with pytest.raises(ScannerUnavailableError):
        service.scan_to_file(target)
    assert target.read_bytes() == b"previous"  # never destroyed


def test_no_device_connected_message():
    service, _ = wia_service([])
    status = service.discover(backend="wia")
    assert status["available"] is False
    assert "لا يوجد ماسح WIA متصل" in status["message"]


# --- WIA discovery / selection / settings ---------------------------------

def test_wia_discovery_names_ids_and_camera_filter():
    infos = [FakeDeviceInfo("id-1", "Scanner One"),
             FakeDeviceInfo("id-2", "Scanner Two"),
             FakeDeviceInfo("cam", "Webcam", device_type=2)]
    service, _ = wia_service(infos)
    status = service.discover(backend="wia")
    assert status["available"] is True
    assert status["device_names"] == ["Scanner One", "Scanner Two"]
    assert status["devices"][1]["id"] == "id-2"
    assert status["devices"][0]["manufacturer"] == "ACME"
    assert status["devices"][0]["backend"] == "wia"


def test_wia_scan_selected_device_no_dialog_applies_settings(tmp_path):
    first = FakeDeviceInfo("id-1", "Scanner One")
    second = FakeDeviceInfo("id-2", "Scanner Two")
    service, dialog = wia_service([first, second])
    target = tmp_path / "doc.jpg"
    result = service.scan_to_file(
        target, device_id="id-2", backend="wia", dpi=600,
        color_mode="grayscale", image_format="jpg")
    assert result == target
    assert target.read_bytes()[:3] == b"\xff\xd8\xff"
    assert second.connected and not first.connected
    assert second.item.transfers == [JPG_GUID]
    assert second.item.Properties("6146").Value == 2      # grayscale
    assert second.item.Properties("6147").Value == 600
    assert second.item.Properties("6148").Value == 600
    assert dialog.acquire_calls == [] and dialog.transfer_calls == []
    assert service.last_warnings == []


def test_wia_scan_unknown_device_id(tmp_path):
    service, _ = wia_service([FakeDeviceInfo("id-1", "Scanner One")])
    with pytest.raises(ScannerUnavailableError, match="غير موجود"):
        service.scan_to_file(tmp_path / "s.png", device_id="nope",
                             backend="wia")
    assert list(tmp_path.iterdir()) == []


def test_wia_dialog_without_device_uses_windows_picker(tmp_path):
    service, dialog = wia_service([FakeDeviceInfo("id-1", "Scanner One")])
    target = tmp_path / "s.png"
    service.scan_to_file(target, backend="wia", use_dialog=True, dpi=300)
    assert len(dialog.acquire_calls) == 1
    assert dialog.acquire_calls[0][3] == PNG_GUID
    assert target.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_wia_dialog_with_device_uses_show_transfer(tmp_path):
    info = FakeDeviceInfo("id-1", "Scanner One")
    service, dialog = wia_service([info])
    service.scan_to_file(tmp_path / "s.png", device_id="id-1",
                         backend="wia", use_dialog=True)
    assert len(dialog.transfer_calls) == 1
    assert dialog.acquire_calls == []


def test_wia_cancelled_dialog_cleans_up_and_preserves_target(tmp_path):
    service, _ = wia_service([FakeDeviceInfo("id-1", "Scanner One")],
                             dialog=FakeDialog(image=None))
    target = tmp_path / "s.png"
    target.write_bytes(b"previous scan")
    with pytest.raises(ScannerCancelledError):
        service.scan_to_file(target, backend="wia", use_dialog=True)
    assert target.read_bytes() == b"previous scan"
    assert [p.name for p in tmp_path.iterdir()] == ["s.png"]


def test_wia_corrupt_output_rejected_and_cleaned(tmp_path):
    info = FakeDeviceInfo("id-1", "Scanner One")
    info.item.Transfer = lambda guid: FakeImage(guid, corrupt=True)
    service, _ = wia_service([info])
    target = tmp_path / "s.png"
    with pytest.raises(ScannerUnavailableError, match="لا يطابق"):
        service.scan_to_file(target, backend="wia")
    assert list(tmp_path.iterdir()) == []  # temp removed, no target


def test_wia_rejected_property_warns_but_scans(tmp_path):
    info = FakeDeviceInfo("id-1", "Scanner One",
                          item=FakeItem(reject_dpi=True))
    service, _ = wia_service([info])
    target = service.scan_to_file(tmp_path / "s.png", backend="wia",
                                  dpi=300)
    assert target.exists()
    assert any("الدقة الأفقية" in w for w in service.last_warnings)


def test_wia_pdf_output_is_converted_and_validated(tmp_path):
    service, _ = wia_service([FakeDeviceInfo("id-1", "Scanner One")])
    target = service.scan_to_file(tmp_path / "s.pdf", backend="wia")
    assert target.read_bytes()[:5] == b"%PDF-"
    assert [p.name for p in tmp_path.iterdir()] == ["s.pdf"]


# --- TWAIN ------------------------------------------------------------------

def test_twain_discovery_and_scan_with_settings(tmp_path):
    module, created = make_twain()
    service = ScannerService(system_name="Windows",
                             twain_loader=lambda: module)
    status = service.discover(backend="twain")
    assert status["device_names"] == ["TWAIN Scanner"]
    target = service.scan_to_file(
        tmp_path / "s.tiff", backend="twain",
        device_id="TWAIN Scanner", dpi=200, color_mode="black_white")
    assert target.read_bytes()[:4] in (b"II*\x00", b"MM\x00*")
    source = created["source"]
    assert (0x0101, 4, 0) in source.capabilities        # TWPT_BW
    assert (0x1018, 7, 200.0) in source.capabilities
    assert source.acquire_calls == [(0, 0)]              # no UI
    assert source.destroyed and created["manager"].destroyed
    assert [p.name for p in tmp_path.iterdir()] == ["s.tiff"]


def test_twain_dialog_shows_ui(tmp_path):
    module, created = make_twain()
    service = ScannerService(system_name="Windows",
                             twain_loader=lambda: module)
    service.scan_to_file(tmp_path / "s.png", backend="twain",
                         use_dialog=True)
    assert created["source"].acquire_calls == [(1, 0)]


def test_auto_backend_falls_back_to_twain(tmp_path):
    module, _created = make_twain()
    dispatch, _dialog = make_wia([])  # WIA present but no device
    service = ScannerService(system_name="Windows", wia_dispatch=dispatch,
                             twain_loader=lambda: module)
    target = service.scan_to_file(tmp_path / "s.png")
    assert target.exists()


# --- options / permissions / folder import --------------------------------

def test_scan_options_validation():
    with pytest.raises(ScannerUnavailableError):
        ScanOptions(dpi=10)
    with pytest.raises(ScannerUnavailableError):
        ScanOptions(color_mode="sepia")
    with pytest.raises(ScannerUnavailableError):
        ScanOptions(image_format="gif")
    with pytest.raises(ScannerUnavailableError):
        ScanOptions(backend="sane")
    assert ScanOptions(color_mode="bw").color_mode == "black_white"
    assert ScanOptions(image_format=".JPEG").image_format == "jpg"


def test_suffix_format_mismatch_rejected(tmp_path):
    service, _ = wia_service([FakeDeviceInfo("id-1", "Scanner One")])
    with pytest.raises(ScannerUnavailableError, match="لا يطابق"):
        service.scan_to_file(tmp_path / "s.png", backend="wia",
                             image_format="jpg")


def test_permissions_enforced():
    viewer = Actor(3, "viewer", "viewer")
    with pytest.raises(PermissionDenied):
        ScannerService(actor=viewer, system_name="Windows").discover()
    cashier = Actor(2, "cashier", "cashier")
    with pytest.raises(PermissionDenied):
        ScannerService(actor=cashier, system_name="Windows").scan_to_file(
            "scan.png")


def test_import_from_folder_includes_tiff_skips_corrupt(tmp_path):
    Image.new("RGB", (4, 4)).save(tmp_path / "a.tiff", format="TIFF")
    Image.new("RGB", (4, 4)).save(tmp_path / "b.png", format="PNG")
    (tmp_path / "bad.jpg").write_bytes(b"not a jpeg")
    found = ScannerService().import_from_folder(tmp_path)
    assert [p.name for p in found] == ["a.tiff", "b.png"]
    with pytest.raises(ScannerUnavailableError):
        ScannerService().import_from_folder(tmp_path / "missing")
