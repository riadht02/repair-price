@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "LIVE_PORT=8765"
if exist "data\runtime_port.txt" (
    set /p LIVE_PORT=<"data\runtime_port.txt"
)

start "" "http://127.0.0.1:%LIVE_PORT%"
