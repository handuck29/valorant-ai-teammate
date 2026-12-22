# Đóng gói May thành 1 file .exe trên Windows.
# Chạy trong PowerShell tại thư mục gốc dự án:  .\scripts\build_exe.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

if (-not (Test-Path ".venv")) {
    py -3.12 -m venv .venv
}
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install -e ".[windows,bundle]"

& $py -m PyInstaller `
    --noconfirm --onefile `
    --name MayValorant `
    --paths src `
    --add-data "src/vat/ui/static;vat/ui/static" `
    --collect-submodules uvicorn `
    --collect-submodules vat `
    --collect-all pyaudiowpatch `
    --collect-all sounddevice `
    --collect-all soxr `
    --collect-all webrtcvad `
    --collect-all edge_tts `
    --collect-all imageio_ffmpeg `
    --collect-all PIL `
    --collect-all mss `
    --collect-all dxcam `
    --collect-all comtypes `
    src/vat/__main__.py

Write-Host ""
Write-Host "Xong: dist\MayValorant.exe"
Write-Host "Dat file exe vao mot thu muc rieng (vd D:\May) roi chay MayValorant.exe."
Write-Host "config.toml, persona.md va logs\ se duoc tao canh file exe."
