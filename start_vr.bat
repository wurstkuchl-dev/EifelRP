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

rem Only the Career Edition reports "edition". Anything else is the original EifelRP with its own save.
curl.exe -s -f -o nul -m 2 %URL%
if errorlevel 1 goto :launch
curl.exe -s -f -m 2 %URL% | "%SystemRoot%\System32\find.exe" "edition" >nul
if not errorlevel 1 goto :ready
echo [ERROR] Another EifelRP version is already running, with its own save.
echo         Close its console window first, then start this file again.
pause
exit /b 1

:launch
echo Starting EifelRP...
cd /d "%~dp0"
rem The other window asks about updates in its console. An update may replace this file while it runs:
rem cmd reads a block in brackets completely before running it, and the label "ready" has to stay.
rem 150 tries are about 5 minutes, enough for the question and the download.
set "EIFELRP_UPDATE_CONSOLE=1"
start "" .\start_eifelrp.bat %*
(
    for /l %%i in (1,1,150) do (
        curl.exe -s -f -m 1 %URL% | "%SystemRoot%\System32\find.exe" "edition" >nul && goto :ready
        ping -n 2 127.0.0.1 >nul
    )
    echo [ERROR] EifelRP does not answer on port 8765. Check the messages in the other window.
    pause
    exit /b 1
)

:ready
rem Start OpenKneeboard last: it loads the pages only once at startup.
tasklist /FI "IMAGENAME eq OpenKneeboardApp.exe" /NH | "%SystemRoot%\System32\find.exe" /i "OpenKneeboardApp" >nul
if not errorlevel 1 (
    echo OpenKneeboard is already running. If the phone stays empty there, restart OpenKneeboard.
    ping -n 6 127.0.0.1 >nul
    exit /b 0
)
start "" "%OKB%"
exit /b 0
