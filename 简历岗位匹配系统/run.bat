@echo off
chcp 936 > nul 2>&1
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
cd /d "%~dp0"

REM ============================================================
REM  Resume-Job Matching System - Windows Launcher
REM  Double-click this file to start the system.
REM  NOTE: This file intentionally uses ASCII characters only.
REM        Chinese text in .bat files causes encoding errors
REM        because cmd.exe parses batch files with the system
REM        ANSI codepage (GBK/936 on Chinese Windows), not UTF-8.
REM        All Chinese messages are printed by app.py instead.
REM ============================================================

set MIRROR1=https://mirrors.aliyun.com/pypi/simple/
set MIRROR2=https://pypi.tuna.tsinghua.edu.cn/simple
set MIRROR3=https://pypi.org/simple

echo.
echo   ==========================================
echo     Resume-Job Matching System
echo     Launcher
echo   ==========================================
echo.

if exist "venv\Scripts\python.exe" goto start_app

echo [1/2] First run: creating virtual environment...
echo.
python -m venv venv

if not exist "venv\Scripts\python.exe" (
    echo.
    echo [ERROR] Failed to create virtual environment.
    echo.
    echo Please check:
    echo   1. Python is installed  ->  run: python --version
    echo   2. "Add Python to PATH" was checked during install
    echo      Download: https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

echo.
echo [2/2] Installing dependencies, please wait 1-5 minutes...
echo.

echo [Try 1/3] Aliyun mirror...
venv\Scripts\python.exe -m pip install -r requirements.txt -i %MIRROR1% --default-timeout=120
if %errorlevel%==0 goto install_done

echo.
echo [Try 2/3] Aliyun failed, trying Tsinghua mirror...
venv\Scripts\python.exe -m pip install -r requirements.txt -i %MIRROR2% --default-timeout=120
if %errorlevel%==0 goto install_done

echo.
echo [Try 3/3] Mirrors unavailable, using official PyPI (slow)...
venv\Scripts\python.exe -m pip install -r requirements.txt -i %MIRROR3% --default-timeout=180
if %errorlevel%==0 goto install_done

echo.
echo [ERROR] Dependency installation failed.
echo.
echo Troubleshooting:
echo   1. Check your internet connection and run this file again
echo   2. Check Python version   ->  run: python --version
echo      Recommended: Python 3.9 ~ 3.13
echo   3. Run this command manually to see the full error:
echo      venv\Scripts\python.exe -m pip install -r requirements.txt
echo.
pause
exit /b 1

:install_done
echo.
echo [OK] Dependencies installed successfully.
echo.

:start_app
echo   Open your browser and visit:  http://127.0.0.1:5000
echo   Press Ctrl+C to stop the server.
echo.
venv\Scripts\python.exe app.py

echo.
echo System stopped. Press any key to close...
pause > nul