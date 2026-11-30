@echo off
setlocal
cd /d "%~dp0"
if not exist "dist\ProjectLauncher.exe" (
  echo First run build_exe.bat to create dist\ProjectLauncher.exe.
  pause
  exit /b 1
)
set OUT=release_stage
if exist "%OUT%" rmdir /s /q "%OUT%"
mkdir "%OUT%"
copy /Y "dist\ProjectLauncher.exe" "%OUT%\ProjectLauncher.exe" >nul
copy /Y "README_RU.md" "%OUT%\README_RU.md" >nul
copy /Y "VERSION.txt" "%OUT%\VERSION.txt" >nul
if not exist "release" mkdir "release"
powershell -NoProfile -Command "Compress-Archive -Path '%OUT%\*' -DestinationPath 'release\ProjectLauncher-Windows.zip' -CompressionLevel Optimal -Force"
if errorlevel 1 (
  echo Failed to create release ZIP.
  pause
  exit /b 1
)
rmdir /s /q "%OUT%"
echo.
echo Ready: release\ProjectLauncher-Windows.zip
 echo Upload this file to the Assets section of a GitHub Release in the launcher's own repository.
pause
