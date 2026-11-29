@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0run-smart-attendance.ps1" %*
if errorlevel 1 (
  echo.
  echo Khoi dong that bai. Kiem tra thong bao o tren hoac thu muc run_logs.
  pause
)
endlocal
