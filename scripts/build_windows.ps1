<#
.SYNOPSIS
  Build the Daftar Al-Aqsat Windows executable (and optionally the
  Inno Setup installer) with PyInstaller.

.DESCRIPTION
  The release version comes from ONE place: pyproject.toml.  It is
  written into the EXE version resource and passed to Inno Setup as
  /DMyAppVersion, so the EXE, installer and in-app version never drift.

  Shop data is never part of the build: the app keeps its database and
  documents in the per-user app-data directory, so upgrading or
  uninstalling cannot delete shop data.  This script only removes the
  local build/ and dist/ output folders.

.PARAMETER TesseractDir
  Directory containing tesseract.exe and tessdata\ara/fra/eng.traineddata
  to bundle for fully offline OCR. The directory is verified file by
  file; a missing executable or language file fails the build clearly
  instead of silently shipping incomplete OCR.

.PARAMETER RequireTesseract
  Fail the build when no usable Tesseract directory is available.
  Without it the build proceeds but prints a loud warning that OCR
  will need a separately installed Tesseract on the shop computer.

.PARAMETER IncludeTwain
  Also install/collect the optional pytwain library for TWAIN scanners.
  WIA support (pywin32) is a Windows runtime dependency and is always
  collected when present.

.PARAMETER BuildInstaller
  After the EXE, compile scripts\installer.iss with Inno Setup 6
  (ISCC.exe from PATH or -InnoSetupCompiler).

.EXAMPLE
  ./scripts/build_windows.ps1 -RequireTesseract -TesseractDir "C:\Program Files\Tesseract-OCR" -BuildInstaller

.NOTES
  The produced EXE is unsigned. Signing requires a purchased code
  signing certificate; see docs/WINDOWS_MANUAL_TEST.md.  Build on
  64-bit Windows with 64-bit Python 3.10+; PyInstaller cannot
  cross-compile a Windows EXE from Linux/macOS.
#>
param(
    [string]$TesseractDir = $env:DAFTAR_TESSERACT_BUILD_DIR,
    [switch]$RequireTesseract,
    [switch]$IncludeTwain,
    [switch]$BuildInstaller,
    [string]$InnoSetupCompiler = "ISCC.exe"
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

# --- platform / interpreter checks (fail clearly, never half-build) ---
if ($env:OS -ne "Windows_NT") {
    throw "This script builds the Windows EXE and must run on Windows; PyInstaller does not cross-compile."
}
$pythonInfo = python -c "import struct,sys;print(sys.version_info[0],sys.version_info[1],struct.calcsize('P')*8)"
if ($LASTEXITCODE -ne 0) { throw "python not found on PATH; install 64-bit Python 3.10+." }
$pyMajor, $pyMinor, $pyBits = $pythonInfo -split " "
if ([int]$pyBits -ne 64) { throw "64-bit Python is required (found $pyBits-bit)." }
if ([int]$pyMajor -lt 3 -or ([int]$pyMajor -eq 3 -and [int]$pyMinor -lt 10)) {
    throw "Python 3.10+ is required (found $pyMajor.$pyMinor)."
}

# --- single-source version from pyproject.toml ---
$versionLine = Select-String -Path "pyproject.toml" -Pattern '^\s*version\s*=\s*"([^"]+)"' |
    Select-Object -First 1
if (-not $versionLine) { throw "version not found in pyproject.toml" }
$appVersion = $versionLine.Matches[0].Groups[1].Value
$versionParts = @($appVersion -split "\." | ForEach-Object { [int]$_ })
while ($versionParts.Count -lt 4) { $versionParts += 0 }
$versionTuple = ($versionParts[0..3] -join ", ")
Write-Host "Daftar Al-Aqsat $appVersion (from pyproject.toml)"

python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
if ($IncludeTwain) {
    python -m pip install "pytwain>=2.0"
    if ($LASTEXITCODE -ne 0) { throw "Installing optional pytwain failed." }
}

# --- required inputs must exist before PyInstaller starts ---
foreach ($required in @(
        "src\daftar_aqsat\ui\assets\app.ico",
        "src\daftar_aqsat\database\schema.sql",
        "src\daftar_aqsat\ui\assets\fonts\NotoSansArabic-Regular.ttf",
        "src\daftar_aqsat\ui\assets\fonts\OFL.txt")) {
    if (-not (Test-Path $required)) { throw "Required build input missing: $required" }
}

function Test-TesseractDir([string]$Dir) {
    if (-not $Dir) { return @("no Tesseract directory given") }
    $problems = @()
    $exe = Join-Path $Dir "tesseract.exe"
    if (-not (Test-Path $exe)) {
        $problems += "tesseract.exe not found in $Dir"
    } elseif ((Get-Item $exe).Length -eq 0) {
        $problems += "tesseract.exe in $Dir is empty"
    }
    foreach ($lang in @("ara", "fra", "eng")) {
        $data = Join-Path $Dir "tessdata\$lang.traineddata"
        if (-not (Test-Path $data)) {
            $problems += "missing OCR language file: tessdata\$lang.traineddata"
        } elseif ((Get-Item $data).Length -eq 0) {
            $problems += "empty OCR language file: tessdata\$lang.traineddata"
        }
    }
    return $problems
}

$tesseractArgs = @()
$problems = Test-TesseractDir $TesseractDir
if ($problems.Count -eq 0) {
    Write-Host "Bundling verified Tesseract from $TesseractDir (ara+fra+eng)."
    $tesseractArgs = @("--add-data", "$TesseractDir;tesseract")
} elseif ($RequireTesseract) {
    throw ("Offline OCR bundling required but Tesseract is unusable:`n - " +
           ($problems -join "`n - ") +
           "`nInstall Tesseract with ara/fra/eng language data from its " +
           "official distribution and pass -TesseractDir.")
} else {
    Write-Warning ("Building WITHOUT bundled Tesseract: " +
        ($problems -join "; ") +
        ". OCR will need Tesseract installed separately on the shop " +
        "computer. Use -RequireTesseract for an offline-complete build.")
}

# Optional scanner libraries: collect only what is actually installed,
# so a missing optional library never breaks the build.
$scannerArgs = @()
python -c "import win32com.client" 2>$null
if ($LASTEXITCODE -eq 0) {
    Write-Host "Collecting pywin32 (WIA scanner support)."
    $scannerArgs += @("--hidden-import", "win32com.client",
                      "--hidden-import", "win32com",
                      "--collect-submodules", "win32com")
} else {
    Write-Warning "pywin32 not importable: this build will have no WIA scanner support (file import still works)."
}
if ($IncludeTwain) {
    $scannerArgs += @("--hidden-import", "twain",
                      "--collect-all", "twain")
}

if (Test-Path "build") { Remove-Item "build" -Recurse -Force }
if (Test-Path "dist") { Remove-Item "dist" -Recurse -Force }
New-Item -ItemType Directory -Path "build" | Out-Null

# EXE version resource (Properties > Details in Explorer).
$versionInfo = @"
# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($versionTuple), prodvers=($versionTuple)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Houari'),
      StringStruct('FileDescription', 'Daftar Al-Aqsat - installment sales management'),
      StringStruct('FileVersion', '$appVersion'),
      StringStruct('InternalName', 'DaftarAlAqsat'),
      StringStruct('OriginalFilename', 'DaftarAlAqsat.exe'),
      StringStruct('ProductName', 'Daftar Al-Aqsat'),
      StringStruct('ProductVersion', '$appVersion')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@
Set-Content -Path "build\version_info.txt" -Value $versionInfo -Encoding UTF8

# Safe exclusions: GUI/data stacks this app never imports.  Nothing the
# app uses (PySide6, Pillow, PyMuPDF, reportlab, openpyxl, cryptography,
# argon2, arabic-reshaper, python-bidi, platformdirs) is excluded.
pyinstaller --noconfirm --clean --windowed --onefile --noupx `
    --name "DaftarAlAqsat" `
    --icon "src/daftar_aqsat/ui/assets/app.ico" `
    --version-file "build\version_info.txt" `
    --paths "src" `
    --add-data "src/daftar_aqsat/database/schema.sql;daftar_aqsat/database" `
    --add-data "src/daftar_aqsat/ui/assets;daftar_aqsat/ui/assets" `
    --collect-all PySide6 --collect-all reportlab `
    --exclude-module tkinter --exclude-module matplotlib `
    --exclude-module IPython --exclude-module pytest `
    @scannerArgs @tesseractArgs `
    run_app.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

if (-not (Test-Path "dist\DaftarAlAqsat.exe")) { throw "EXE missing after PyInstaller" }
$exeItem = Get-Item "dist\DaftarAlAqsat.exe"
$sizeMb = [math]::Round($exeItem.Length / 1MB, 1)
$hash = (Get-FileHash "dist\DaftarAlAqsat.exe" -Algorithm SHA256).Hash
"$hash  DaftarAlAqsat.exe" | Set-Content "dist\DaftarAlAqsat.exe.sha256" -Encoding ASCII
Write-Host "Build complete: dist\DaftarAlAqsat.exe ($sizeMb MB, unsigned, SHA256 $hash)"

if ($BuildInstaller) {
    $iscc = Get-Command $InnoSetupCompiler -ErrorAction SilentlyContinue
    if (-not $iscc) {
        throw "Inno Setup compiler not found ($InnoSetupCompiler). Install Inno Setup 6 or pass -InnoSetupCompiler."
    }
    & $iscc.Source "/DMyAppVersion=$appVersion" "scripts\installer.iss"
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed with exit code $LASTEXITCODE" }
    $setup = Get-ChildItem "dist\DaftarAlAqsat-Setup-*.exe" |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $setup) { throw "Installer EXE missing after Inno Setup" }
    $setupMb = [math]::Round($setup.Length / 1MB, 1)
    Write-Host "Installer complete: dist\$($setup.Name) ($setupMb MB, unsigned)"
} else {
    Write-Host "Optional installer: re-run with -BuildInstaller (Inno Setup 6), or compile scripts\installer.iss with /DMyAppVersion=$appVersion."
}
Write-Host "Reminder: test on a real Windows machine (docs/WINDOWS_MANUAL_TEST.md) before calling this a release."
