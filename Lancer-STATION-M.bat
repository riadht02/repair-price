@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==================================================
echo   STATION M - Devis Rapide (Atelier Reparation)
echo ==================================================
echo.

set PY_CMD=
where py >nul 2>nul && (
    py -3 --version >nul 2>nul && set "PY_CMD=py -3"
)
if "%PY_CMD%"=="" (
    where python >nul 2>nul && set "PY_CMD=python"
)
if "%PY_CMD%"=="" (
    echo [ERREUR] Python 3 est introuvable.
    echo Telechargez Python 3 sur https://www.python.org/downloads/
    echo ^(pensez a cocher "Add Python to PATH" lors de l'installation^).
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Creation de l'environnement virtuel local...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERREUR] Impossible de creer .venv
        pause
        exit /b 1
    )
    echo [2/2] Installation des dependances ^(premier lancement uniquement^)...
    .venv\Scripts\python.exe -m pip install --upgrade pip >nul 2>&1
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERREUR] Echec d'installation des dependances.
        pause
        exit /b 1
    )
)

.venv\Scripts\python.exe run_local.py
pause
