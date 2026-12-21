@echo off
rem Mo cong dieu khien (PC Agent) de tro ly ket noi, chay test va sua code tren may nay.
rem Mac dinh chi nghe tren localhost. Them --host 0.0.0.0 de mo trong LAN (van can token).
setlocal
cd /d "%~dp0\.."

if not exist ".venv\Scripts\python.exe" (
  echo Chua co .venv. Chay: py -3.12 -m venv .venv  roi  .venv\Scripts\pip install -e ".[windows,dev]"
  pause
  exit /b 1
)

".venv\Scripts\python.exe" -m vat.pc_agent --root "." --port 8790 %*
echo.
echo Token nam trong agent_token.txt (cung thu muc) va o dong Token phia tren.
pause
endlocal
