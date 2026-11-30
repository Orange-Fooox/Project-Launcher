@echo off
setlocal
cd /d "%~dp0"
where git >nul 2>nul || (echo Install Git for Windows: https://git-scm.com/download/win & pause & exit /b 1)
echo This script publishes the launcher as its own repository, separate from Architect-of-the-Abyss and Nemesis.
set /p REPO_URL=Paste the URL of the EMPTY Project-Launcher GitHub repository: 
if "%REPO_URL%"=="" exit /b 1
if not exist ".git" git init -b main
git add -A
git status
set /p CONFIRM=Continue with commit and push? (Y/N): 
if /I not "%CONFIRM%"=="Y" exit /b 0
git commit -m "Initial Project Launcher offline edition"
if errorlevel 1 (echo Commit failed. Check git user.name and git user.email. & pause & exit /b 1)
git remote remove origin >nul 2>nul
git remote add origin "%REPO_URL%"
git push -u origin main
if errorlevel 1 (echo Push failed. Check GitHub access and repo URL. & pause & exit /b 1)
echo Launcher repository uploaded.
pause
