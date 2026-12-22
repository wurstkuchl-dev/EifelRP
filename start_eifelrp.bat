@echo off
setlocal
title EifelRP - Smartphone Overlay ^& Companion Server
cd /d "%~dp0"

set "PY_EXE="
set "PY_ARGS="

call :try_py "py" "-3"
if not defined PY_EXE call :try_py "python" ""
if not defined PY_EXE call :try_py "python3" ""
if not defined PY_EXE for %%V in (315 314 313 312 311 310) do call :check_ver %%V

if not defined PY_EXE goto :no_python

"%PY_EXE%" %PY_ARGS% -c "import webview" >nul 2>&1
if errorlevel 1 goto :install_deps
goto :launch

:install_deps
echo First-time setup: installing pywebview for the Smartphone Overlay...
echo.
"%PY_EXE%" %PY_ARGS% -m pip install -r requirements.txt
if errorlevel 1 goto :pip_failed
echo.

:launch
echo Starting EifelRP (Smartphone Overlay + Companion Server)...
echo.
echo   [F10]   Show / Hide Smartphone Overlay (in Eifel Free Roam - customizable in Settings)
echo   [ALT+M] Toggle Mouse Click Mode vs Driving Mode (when phone is open)
echo.
set ALL_ARGS=%*
rem Delayed expansion: the values are inserted after parsing, so brackets in them cannot end the block below.
setlocal EnableDelayedExpansion
rem --no-update is only for the update check, the program itself does not know it.
set "APP_ARGS="
if defined ALL_ARGS set "APP_ARGS=!ALL_ARGS:--no-update=!"
rem An update may replace this file while it runs. cmd reads a block in brackets completely before
rem running it, so everything from here to the last "exit" has to stay inside the block.
(
    "!PY_EXE!" !PY_ARGS! backend\update_check.py --window !ALL_ARGS!
    if exist data\update\journal.json (
        echo [ERROR] An update is unfinished, so EifelRP was not started. Start this file again.
        set "EXIT_CODE=3"
    ) else (
        "!PY_EXE!" !PY_ARGS! backend\overlay.py !APP_ARGS!
        set "EXIT_CODE=!errorlevel!"
    )
    pause
    exit /b !EXIT_CODE!
)

:no_python
echo [ERROR] Python 3.10 or newer was not found on this PC.
echo.
echo 1. Download Python from https://www.python.org/downloads/
echo 2. During setup, check "Add python.exe to PATH" and restart this launcher.
echo 3. If Python is already installed, turn OFF python.exe and python3.exe in:
echo    Windows Settings - Apps - Advanced app settings - App execution aliases
echo.
pause
exit /b 1

:pip_failed
echo.
echo [ERROR] Could not install pywebview.
echo You can still run the zero-dependency browser dashboard via start_browser_only.bat.
echo.
pause
exit /b 1

:check_ver
if defined PY_EXE exit /b 0
if exist "%LocalAppData%\Programs\Python\Python%1\python.exe" call :try_py "%LocalAppData%\Programs\Python\Python%1\python.exe" ""
if defined PY_EXE exit /b 0
if exist "%ProgramFiles%\Python%1\python.exe" call :try_py "%ProgramFiles%\Python%1\python.exe" ""
if defined PY_EXE exit /b 0
if exist "%SystemDrive%\Python%1\python.exe" call :try_py "%SystemDrive%\Python%1\python.exe" ""
exit /b 0

:try_py
set "_CAND=%~1"
set "_ARGS=%~2"
"%_CAND%" %_ARGS% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "PY_EXE=%_CAND%"
    set "PY_ARGS=%_ARGS%"
)
exit /b 0
