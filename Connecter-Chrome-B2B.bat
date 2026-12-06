@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERREUR] Environnement .venv introuvable.
    echo Lancez d'abord Installer-Service-Windows.bat ou Lancer-STATION-M.bat.
    pause
    exit /b 1
)

.venv\Scripts\python.exe windows\chrome_login.py %*
pause
