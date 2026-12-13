; Inno Setup 6 script for Daftar Al-Aqsat.
; Build the EXE first (scripts\build_windows.ps1), then compile this
; script -- ideally via:  build_windows.ps1 -BuildInstaller
; which passes the version from pyproject.toml (single source of
; truth).  Compiling by hand:  ISCC.exe /DMyAppVersion=0.2.0 installer.iss
;
; DATA SAFETY: shop data (SQLite database, customer documents, backups)
; lives in the per-user app-data directory (%LOCALAPPDATA%\Houari\
; دفتر الأقساط), never in the install folder.  This installer only
; writes program files under {app}; upgrades replace the EXE in place
; (same AppId) and uninstalling removes only program files/shortcuts.
; There is deliberately NO [UninstallDelete] for app-data: uninstall
; must never delete the shop's database or customer documents.
#ifndef MyAppVersion
  #define MyAppVersion "0.2.0"
#endif
#define MyAppName "دفتر الأقساط"
#define MyAppExeName "DaftarAlAqsat.exe"
#define MyAppPublisher "Houari"

[Setup]
; Stable AppId: upgrades are recognised as the same product.
AppId={{9FB6302F-581B-5667-8338-ECBE1E3BBFCD}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion={#MyAppVersion}
VersionInfoProductName=Daftar Al-Aqsat
VersionInfoDescription=Daftar Al-Aqsat installer
; Per-user install (no admin rights needed on the shop computer);
; {autopf} resolves to %LOCALAPPDATA%\Programs for lowest privileges.
PrivilegesRequired=lowest
DefaultDirName={autopf}\DaftarAlAqsat
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
UsePreviousAppDir=yes
UsePreviousTasks=yes
; Ask to close a running copy before upgrading its EXE; never force-kill
; (the app may be mid-sale) and never restart it automatically.
CloseApplications=yes
RestartApplications=no
OutputDir=..\dist
OutputBaseFilename=DaftarAlAqsat-Setup-{#MyAppVersion}
SetupIconFile=..\src\daftar_aqsat\ui\assets\app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; Code signing (when a certificate is purchased): configure a SignTool
; named "daftar" in Inno Setup and uncomment the next line.
; SignTool=daftar

[Languages]
Name: "arabic"; MessagesFile: "compiler:Languages\Arabic.isl"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"
Name: "english"; MessagesFile: "compiler:Languages\Default.isl"

[Tasks]
Name: "desktopicon"; Description: "إنشاء اختصار على سطح المكتب"; GroupDescription: "اختصارات إضافية:"

[Files]
; ignoreversion: always replace the program EXE on upgrade.  Only the
; EXE is installed; data folders are created by the app itself in
; app-data on first run and are untouched here.
Source: "..\dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\إلغاء تثبيت {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "تشغيل دفتر الأقساط"; Flags: nowait postinstall skipifsilent
