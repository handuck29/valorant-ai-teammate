# Đóng gói May thành 1 file .exe trên Windows.
# Chạy trong PowerShell tại thư mục gốc dự án:  .\scripts\build_exe.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

if (-not (Test-Path ".venv")) {
    py -3.12 -m venv .venv
}
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install -e ".[windows,dev]" pyinstaller

& $py -m PyInstaller `
    --noconfirm --onefile `
    --name MayValorant `
    --paths src `
    --add-data "src/vat/ui/static;vat/ui/static" `
    --collect-submodules uvicorn `
    src/vat/__main__.py

Write-Host ""
Write-Host "Xong: dist\MayValorant.exe"
Write-Host "Chep config.toml va persona.md (neu co) canh file exe, roi chay MayValorant.exe"
