@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 launcher.py
) else (
  python launcher.py
)
if errorlevel 1 (
  echo.
  echo Не удалось запустить лаунчер. Установите Python 3.10+ с python.org и включите Tcl/Tk.
  pause
)
