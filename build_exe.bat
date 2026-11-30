@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (set PY=py -3) else (set PY=python)
%PY% -m pip install --upgrade pyinstaller
%PY% -m PyInstaller --noconfirm --clean --onefile --windowed --name ProjectLauncher launcher.py
if errorlevel 1 (
  echo Build failed.
  pause
  exit /b 1
)
echo.
echo Готово: dist\ProjectLauncher.exe
pause
