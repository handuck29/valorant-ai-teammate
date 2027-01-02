# Đóng gói May thành 1 file .exe trên Windows (một cửa sổ app, không console).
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
    --noconfirm --onefile --windowed `
    --name MayValorant `
    --icon "assets/may.ico" `
    --paths src `
    --add-data "src/vat/ui/static;vat/ui/static" `
    --add-data "assets/may.ico;assets" `
    --collect-submodules uvicorn `
    --collect-submodules vat `
    --collect-all webview `
    --collect-all clr_loader `
    --collect-all pythonnet `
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

if ($LASTEXITCODE -ne 0) { throw "PyInstaller thất bại: $LASTEXITCODE" }

Write-Host ""
Write-Host "Kiểm tra nhanh bản .exe..."
& .\dist\MayValorant.exe --check-desktop
if ($LASTEXITCODE -ne 0) { throw "MayValorant.exe --check-desktop lỗi: $LASTEXITCODE" }
& .\dist\MayValorant.exe --check-libs
if ($LASTEXITCODE -ne 0) { throw "MayValorant.exe --check-libs lỗi: $LASTEXITCODE" }

Write-Host ""
Write-Host "Xong: dist\MayValorant.exe"
Write-Host "Đặt file exe vào một thư mục riêng (vd D:\May) rồi chạy MayValorant.exe."
Write-Host "config.toml, persona.md và logs\ sẽ được tạo cạnh file exe."
Write-Host "Lần đầu chạy, May tự tạo cấu hình/persona và tự cài WebView2/VB-Cable còn thiếu."
