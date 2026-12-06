@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

set "SVC_NAME=StationMDevisRapide"
set "LIVE_PORT=8765"
if exist "data\runtime_port.txt" (
    set /p LIVE_PORT=<"data\runtime_port.txt"
)

:MENU
cls
echo ==============================================================
echo   STATION M - Statut du Service Windows
echo ==============================================================
echo.

echo [1] Etat du Service Windows (%SVC_NAME%) :
sc.exe query "%SVC_NAME%" 2>nul | findstr /I "STATE"
if errorlevel 1 (
    schtasks.exe /Query /TN "%SVC_NAME%" /FO LIST 2>nul | findstr /I "Status Statut"
    if errorlevel 1 echo     Non installe ^(lancez Installer-Service-Windows.bat^).
)

echo.
echo [2] Test HTTP /api/health ^(port %LIVE_PORT%^) :
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:%LIVE_PORT%/api/health' -TimeoutSec 2; Write-Host ('    [EN LIGNE] http://127.0.0.1:%LIVE_PORT% -> ' + $r.Content) -ForegroundColor Green } catch { Write-Host '    [HORS LIGNE] Le serveur ne repond pas sur le port %LIVE_PORT%.' -ForegroundColor Red }"

echo.
echo [3] Dernieres lignes du journal ^(data\logs\station-m-service.log^) :
if exist "data\logs\station-m-service.log" (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-Content -Path 'data\logs\station-m-service.log' -Tail 15 -Encoding UTF8"
) else (
    echo     ^(Aucun journal pour le moment^)
)

echo.
echo ==============================================================
echo   [O] Ouvrir Station M   [R] Redemarrer le service
echo   [L] Ouvrir le log      [A] Actualiser   [Q] Quitter
echo ==============================================================
choice /C ORLAQ /N /M "Votre choix : "
if errorlevel 5 exit /b 0
if errorlevel 4 goto :MENU
if errorlevel 3 (
    if exist "data\logs\station-m-service.log" start notepad "data\logs\station-m-service.log"
    goto :MENU
)
if errorlevel 2 (
    echo Redemarrage en cours...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath 'cmd.exe' -ArgumentList '/c sc stop %SVC_NAME% & timeout /t 2 /nobreak >nul & sc start %SVC_NAME% & schtasks /End /TN %SVC_NAME% >nul 2>&1 & schtasks /Run /TN %SVC_NAME% >nul 2>&1' -Verb RunAs -Wait"
    timeout /t 2 /nobreak >nul
    goto :MENU
)
if errorlevel 1 (
    start "" "http://127.0.0.1:%LIVE_PORT%"
    goto :MENU
)
