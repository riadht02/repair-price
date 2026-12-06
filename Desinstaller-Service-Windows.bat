@echo off
chcp 65001 >nul
setlocal EnableExtensions

:: Auto-elevation Administrateur (UAC)
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Demande des droits Administrateur pour desinstaller le service Windows...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b 0
)

set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
set "SVC_NAME=StationMDevisRapide"

:: Sortir du dossier pour ne pas le verrouiller pendant la suppression
cd /d "%TEMP%"

echo ==============================================================
echo   STATION M - Desinstallation complete du Service Windows
echo ==============================================================
echo.

echo [1/5] Arret et suppression du service Windows "%SVC_NAME%"...
sc.exe stop "%SVC_NAME%" >nul 2>&1
timeout /t 2 /nobreak >nul
sc.exe delete "%SVC_NAME%" >nul 2>&1

echo [2/5] Arret et suppression d'une eventuelle tache planifiee...
schtasks.exe /End /TN "%SVC_NAME%" >nul 2>&1
schtasks.exe /Delete /TN "%SVC_NAME%" /F >nul 2>&1

echo [3/5] Arret de tous les processus Python / Uvicorn lies a Station M...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$dir = [regex]::Escape($env:APP_DIR);" ^
  "Get-CimInstance Win32_Process | Where-Object {" ^
  "  ($_.Name -match '^python(w|service)?\.exe$') -and (" ^
  "    ($_.ExecutablePath -and $_.ExecutablePath -match $dir) -or" ^
  "    ($_.CommandLine -and $_.CommandLine -match ($dir + '|backend\.main:app|windows[\\/]supervisor\.py|windows[\\/]service\.py|run_local\.py'))" ^
  "  )" ^
  "} | ForEach-Object {" ^
  "  Write-Host ('    -> Arret PID ' + $_.ProcessId + ' (' + $_.Name + ')');" ^
  "  Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue" ^
  "}"
timeout /t 1 /nobreak >nul

echo [4/5] Suppression de la regle Pare-feu Windows...
netsh advfirewall firewall delete rule name="STATION M - Devis Rapide" >nul 2>&1

echo [5/5] Suppression du raccourci Bureau...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Remove-Item -Path ([Environment]::GetFolderPath('Desktop') + '\STATION M - Devis Rapide.lnk') -ErrorAction SilentlyContinue" >nul 2>&1

echo.
echo ==============================================================
echo   [OK] Service et processus arretes proprement.
echo   Le dossier est deverrouille et pret a etre supprime :
echo   %APP_DIR%
echo.
echo   (Vos donnees dans data\ n'ont pas ete touchees.)
echo ==============================================================
echo.
pause
