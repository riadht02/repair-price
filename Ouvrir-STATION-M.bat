@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo Lancez Lancer-STATION-M.bat une premiere fois.
    pause
    exit /b 1
)

start "" ".venv\Scripts\pythonw.exe" "windows\devis.py"
