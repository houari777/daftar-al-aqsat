<#
.SYNOPSIS
  Build the Daftar Al-Aqsat Windows executable with PyInstaller.

.PARAMETER TesseractDir
  Directory containing tesseract.exe and tessdata\ara/fra/eng.traineddata
  to bundle for fully offline OCR. The directory is verified file by
  file; a missing executable or language file fails the build clearly
  instead of silently shipping incomplete OCR.

.PARAMETER RequireTesseract
  Fail the build when no usable Tesseract directory is available.
  Without it the build proceeds but prints a loud warning that OCR
  will need a separately installed Tesseract on the shop computer.

.EXAMPLE
  ./scripts/build_windows.ps1 -RequireTesseract -TesseractDir "C:\Program Files\Tesseract-OCR"

.NOTES
  The produced EXE is unsigned. Signing requires a purchased code
  signing certificate; see docs/WINDOWS_MANUAL_TEST.md.
#>
param(
    [string]$TesseractDir = $env:DAFTAR_TESSERACT_BUILD_DIR,
    [switch]$RequireTesseract
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt

function Test-TesseractDir([string]$Dir) {
    if (-not $Dir) { return @("no Tesseract directory given") }
    $problems = @()
    if (-not (Test-Path (Join-Path $Dir "tesseract.exe"))) {
        $problems += "tesseract.exe not found in $Dir"
    }
    foreach ($lang in @("ara", "fra", "eng")) {
        $data = Join-Path $Dir "tessdata\$lang.traineddata"
        if (-not (Test-Path $data)) {
            $problems += "missing OCR language file: tessdata\$lang.traineddata"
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

if (Test-Path "build") { Remove-Item "build" -Recurse -Force }
if (Test-Path "dist") { Remove-Item "dist" -Recurse -Force }

pyinstaller --noconfirm --clean --windowed --onefile --name "DaftarAlAqsat" `
    --icon "src/daftar_aqsat/ui/assets/app.ico" `
    --paths "src" `
    --add-data "src/daftar_aqsat/database/schema.sql;daftar_aqsat/database" `
    --add-data "src/daftar_aqsat/ui/assets;daftar_aqsat/ui/assets" `
    --collect-all PySide6 --collect-all reportlab `
    @tesseractArgs `
    run_app.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

if (-not (Test-Path "dist\DaftarAlAqsat.exe")) { throw "EXE missing after PyInstaller" }
$sizeMb = [math]::Round((Get-Item "dist\DaftarAlAqsat.exe").Length / 1MB, 1)
Write-Host "Build complete: dist\DaftarAlAqsat.exe ($sizeMb MB, unsigned)"
Write-Host "Optional installer: compile scripts\installer.iss with Inno Setup 6 (data stays in per-user app-data across upgrades)."
