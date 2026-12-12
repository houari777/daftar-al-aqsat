; Inno Setup script for Daftar Al-Aqsat (build on Windows after PyInstaller).
; Data lives in the per-user app-data directory (platformdirs), never in
; the install folder, so upgrades/uninstall keep shop data intact.
#define MyAppName "دفتر الأقساط"
#define MyAppExeName "DaftarAlAqsat.exe"
[Setup]
AppId={{9FB6302F-581B-5667-8338-ECBE1E3BBFCD}
AppName={#MyAppName}
AppVersion=0.2.0
DefaultDirName={autopf}\DaftarAlAqsat
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=DaftarAlAqsat-Setup
Compression=lzma
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
[Languages]
Name: "arabic"; MessagesFile: "compiler:Languages\Arabic.isl"
[Tasks]
Name: "desktopicon"; Description: "إنشاء اختصار على سطح المكتب"; GroupDescription: "اختصارات إضافية:"
[Files]
Source: "..\dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "تشغيل دفتر الأقساط"; Flags: nowait postinstall skipifsilent
