@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion

:: Auto-elevation Administrateur (UAC)
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Demande des droits Administrateur pour installer le service Windows...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b 0
)

cd /d "%~dp0"
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
set "SVC_NAME=StationMDevisRapide"

echo ==============================================================
echo   STATION M - Installation du Service Windows (Boot Auto)
echo ==============================================================
echo.
echo Dossier d'installation : %APP_DIR%
echo.

:: 1. Detection Python 3
set "PY_CMD="
where py >nul 2>&1 && (
    py -3 --version >nul 2>&1 && set "PY_CMD=py -3"
)
if "%PY_CMD%"=="" (
    where python >nul 2>&1 && set "PY_CMD=python"
)
if "%PY_CMD%"=="" (
    echo [ERREUR] Python 3 est introuvable.
    echo Telechargez Python 3 sur https://www.python.org/downloads/
    echo ^(cochez "Add Python to PATH" lors de l'installation^).
    pause
    exit /b 1
)

:: 2. Creation / mise a jour de .venv
if not exist "%APP_DIR%\.venv\Scripts\python.exe" (
    echo [1/5] Creation de l'environnement virtuel local ^(.venv^)...
    %PY_CMD% -m venv "%APP_DIR%\.venv"
    if errorlevel 1 (
        echo [ERREUR] Impossible de creer .venv.
        pause
        exit /b 1
    )
) else (
    echo [1/5] Environnement virtuel .venv deja present.
)

echo [2/5] Installation des dependances ^(FastAPI, Uvicorn, pywin32^)...
"%APP_DIR%\.venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
"%APP_DIR%\.venv\Scripts\python.exe" -m pip install -r "%APP_DIR%\requirements.txt"
if errorlevel 1 (
    echo [ERREUR] Echec d'installation de requirements.txt.
    pause
    exit /b 1
)

set "PYWIN32_OK=0"
"%APP_DIR%\.venv\Scripts\python.exe" -m pip install pywin32 >nul 2>&1
if not errorlevel 1 (
    "%APP_DIR%\.venv\Scripts\python.exe" "%APP_DIR%\windows\service.py" --setup-dlls
    if not errorlevel 1 set "PYWIN32_OK=1"
)

:: 3. Arret et nettoyage d'une eventuelle installation precedente
echo [3/5] Configuration du demarrage automatique Windows...
sc.exe stop "%SVC_NAME%" >nul 2>&1
timeout /t 2 /nobreak >nul
sc.exe delete "%SVC_NAME%" >nul 2>&1
schtasks.exe /End /TN "%SVC_NAME%" >nul 2>&1
schtasks.exe /Delete /TN "%SVC_NAME%" /F >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$dir = [regex]::Escape($env:APP_DIR);" ^
  "Get-CimInstance Win32_Process | Where-Object {" ^
  "  ($_.Name -match '^python(w|service)?\.exe$') -and (" ^
  "    ($_.ExecutablePath -and $_.ExecutablePath -match $dir) -or" ^
  "    ($_.CommandLine -and $_.CommandLine -match ($dir + '|backend\.main:app|windows[\\/]supervisor\.py|windows[\\/]service\.py|run_local\.py'))" ^
  "  )" ^
  "} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
timeout /t 1 /nobreak >nul

set "MODE_INSTALLED=NONE"

if "%PYWIN32_OK%"=="1" (
    echo     Installation du service Windows natif "%SVC_NAME%"...
    "%APP_DIR%\.venv\Scripts\python.exe" "%APP_DIR%\windows\service.py" --startup auto install
    if not errorlevel 1 (
        :: Reprise automatique sur erreur : 5s, 10s, 30s (compteur remis a zero apres 24h)
        sc.exe failure "%SVC_NAME%" reset= 86400 actions= restart/5000/restart/10000/restart/30000 >nul 2>&1
        sc.exe failureflag "%SVC_NAME%" 1 >nul 2>&1
        sc.exe config "%SVC_NAME%" start= auto >nul 2>&1
        sc.exe start "%SVC_NAME%" >nul 2>&1
        if not errorlevel 1 (
            set "MODE_INSTALLED=SERVICE"
        ) else (
            echo     [INFO] Demarrage du service natif impossible, bascule vers Tache Planifiee SYSTEM...
            sc.exe delete "%SVC_NAME%" >nul 2>&1
        )
    )
)

:: Fallback automatique robuste (Tache Planifiee SYSTEM au demarrage machine, sans fenetre)
if "%MODE_INSTALLED%"=="NONE" (
    echo     Installation de la tache systeme resilient au demarrage Windows...
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
      "$action = New-ScheduledTaskAction -Execute '%APP_DIR%\.venv\Scripts\pythonw.exe' -Argument '\"%APP_DIR%\windows\supervisor.py\"' -WorkingDirectory '%APP_DIR%';" ^
      "$trigger = New-ScheduledTaskTrigger -AtStartup;" ^
      "$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest;" ^
      "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Days 0) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1);" ^
      "Register-ScheduledTask -TaskName '%SVC_NAME%' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null;" ^
      "Start-ScheduledTask -TaskName '%SVC_NAME%'"
    if not errorlevel 1 set "MODE_INSTALLED=TASK"
)

if "%MODE_INSTALLED%"=="NONE" (
    echo [ERREUR] Impossible d'enregistrer le service Windows.
    pause
    exit /b 1
)

:: 4. Regle Pare-feu Windows (tablette / telephone sur le Wi-Fi atelier)
echo [4/5] Ouverture du Pare-feu Windows ^(port 8765 - reseau local^)...
netsh advfirewall firewall delete rule name="STATION M - Devis Rapide" >nul 2>&1
netsh advfirewall firewall add rule name="STATION M - Devis Rapide" dir=in action=allow protocol=TCP localport=8765 profile=private,domain >nul 2>&1

:: 5. Raccourci Bureau + verification /api/health
echo [5/5] Creation du raccourci Bureau et verification sante...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s = (New-Object -COM WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop') + '\STATION M - Devis Rapide.lnk');" ^
  "$s.TargetPath = '%APP_DIR%\Ouvrir-STATION-M.bat';" ^
  "$s.WorkingDirectory = '%APP_DIR%';" ^
  "$s.Description = 'Ouvrir STATION M - Devis Rapide';" ^
  "$s.Save()" >nul 2>&1

set "LIVE_PORT=8765"
set "HEALTH_OK=0"
for /L %%i in (1,1,20) do (
    call :CHECK_PORT
    if "!HEALTH_OK!"=="1" goto :HEALTH_DONE
    timeout /t 1 /nobreak >nul
)
goto :HEALTH_DONE

:CHECK_PORT
if exist "%APP_DIR%\data\runtime_port.txt" (
    set /p LIVE_PORT=<"%APP_DIR%\data\runtime_port.txt"
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri ('http://127.0.0.1:' + $env:LIVE_PORT + '/api/health') -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
if not errorlevel 1 set "HEALTH_OK=1"
exit /b 0

:HEALTH_DONE
echo.
echo ==============================================================
if "%HEALTH_OK%"=="1" (
    echo   [OK] Service STATION M installe et ACTIF !
    echo   Mode      : %MODE_INSTALLED% ^(demarrage auto au boot Windows^)
    echo   Adresse   : http://127.0.0.1:%LIVE_PORT%
    echo   Logs      : %APP_DIR%\data\logs\station-m-service.log
    echo   Raccourci : Bureau ^> "STATION M - Devis Rapide"
    echo ==============================================================
    start "" "http://127.0.0.1:%LIVE_PORT%"
) else (
    echo   [ATTENTION] Le service est installe mais ne repond pas encore.
    echo   Consultez le journal : %APP_DIR%\data\logs\station-m-service.log
    echo   Ou lancez Statut-Service-Windows.bat pour diagnostiquer.
    echo ==============================================================
)
echo.
pause
