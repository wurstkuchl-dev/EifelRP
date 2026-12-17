@echo off
setlocal
title EifelRP - Companion Server (Browser Only)
cd /d "%~dp0"

set "PY_EXE="
set "PY_ARGS="

call :try_py "py" "-3"
if not defined PY_EXE call :try_py "python" ""
if not defined PY_EXE call :try_py "python3" ""
if not defined PY_EXE for %%V in (315 314 313 312 311 310) do call :check_ver %%V

if not defined PY_EXE goto :no_python

echo Starting EifelRP Companion Server (zero-dependency browser mode)...
echo.
"%PY_EXE%" %PY_ARGS% backend\update_check.py
"%PY_EXE%" %PY_ARGS% backend\server.py %*
set "EXIT_CODE=%errorlevel%"
pause
exit /b %EXIT_CODE%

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
