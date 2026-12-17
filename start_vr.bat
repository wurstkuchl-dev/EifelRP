@echo off
rem EifelRP Career Edition - start EifelRP, then OpenKneeboard (VR, experimental)
setlocal
title EifelRP VR - Start
set "OKB=%ProgramFiles%\OpenKneeboard\bin\OpenKneeboardApp.exe"
set "URL=http://127.0.0.1:8765/api/health"

if not exist "%OKB%" (
    echo [ERROR] OpenKneeboard is not installed. Get it from https://openkneeboard.com
    pause
    exit /b 1
)

curl.exe -s -f -o nul -m 2 %URL%
if not errorlevel 1 goto :ready
echo Starting EifelRP...
start "" "%~dp0start_eifelrp.bat"
for /l %%i in (1,1,40) do (
    curl.exe -s -f -o nul -m 1 %URL% && goto :ready
    ping -n 2 127.0.0.1 >nul
)
echo [ERROR] EifelRP does not answer on port 8765. Check the messages in the other window.
pause
exit /b 1

:ready
rem Start OpenKneeboard last: it loads the pages only once at startup.
tasklist /FI "IMAGENAME eq OpenKneeboardApp.exe" /NH | find /i "OpenKneeboardApp" >nul
if not errorlevel 1 (
    echo OpenKneeboard is already running. If the phone stays empty there, restart OpenKneeboard.
    ping -n 6 127.0.0.1 >nul
    exit /b 0
)
start "" "%OKB%"
exit /b 0
