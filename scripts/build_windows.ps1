$ErrorActionPreference = "Stop"
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install pyinstaller
if (Test-Path "build") { Remove-Item "build" -Recurse -Force }
if (Test-Path "dist") { Remove-Item "dist" -Recurse -Force }
pyinstaller --noconfirm --clean --windowed --onefile --name "DaftarAlAqsat" --paths "src" --add-data "src/daftar_aqsat/database/schema.sql;daftar_aqsat/database" --collect-all PySide6 --collect-all reportlab run_app.py
Write-Host "Build complete: dist\DaftarAlAqsat.exe"
