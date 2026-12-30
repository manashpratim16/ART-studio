@echo off
title Vellora server - keep this window open
cd /d "%~dp0"

rem If the site is already running, just open it
netstat -ano | findstr /r /c:":5002 .*LISTENING" >nul
if not errorlevel 1 (
    start "" http://localhost:5002
    exit /b
)

if not exist "venv\Scripts\python.exe" (
    echo Could not find venv\Scripts\python.exe in this folder.
    pause
    exit /b 1
)

echo Starting Vellora. Keep this window open while you use the site.
echo Close it to stop the site.
echo.

rem Open the browser once the server answers
start "" /b powershell -NoProfile -Command "foreach ($i in 1..30) { try { Invoke-WebRequest http://localhost:5002/ -UseBasicParsing -TimeoutSec 3 | Out-Null; Start-Process http://localhost:5002; break } catch { Start-Sleep 1 } }"

venv\Scripts\python.exe app.py

echo.
echo The server has stopped.
pause
