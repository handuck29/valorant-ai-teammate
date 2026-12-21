@echo off
rem Chay May tren Windows. Dung file nay sau khi da cai dat (xem README).
setlocal
cd /d "%~dp0\.."

if not exist ".venv\Scripts\python.exe" (
  echo Chua co .venv. Chay: py -3.12 -m venv .venv  roi  .venv\Scripts\pip install -e ".[windows]"
  pause
  exit /b 1
)

".venv\Scripts\python.exe" -m vat --config config.toml %*
if errorlevel 1 pause
endlocal
