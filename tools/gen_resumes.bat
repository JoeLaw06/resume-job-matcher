@echo off
chcp 936 > nul 2>&1
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
cd /d "%~dp0.."

REM ============================================================
REM  JD Image -> txt -> 12 Resumes  (one-click pipeline)
REM  Usage:
REM    gen_resumes.bat  image1.png
REM    gen_resumes.bat  image1.png image2.jpg image3.png
REM
REM  Steps:
REM    1. Recognize JD images with GLM-4V-Flash, save txt to resources/jobs/
REM    2. Generate 12 resumes (4 high / 4 mid / 4 low) into resources/resumes/
REM ============================================================

echo.
echo   ==========================================
echo     JD Image to Resume Pipeline
echo   ==========================================
echo.

if "%~1"=="" (
    echo [ERROR] No image specified.
    echo.
    echo Usage:
    echo    gen_resumes.bat  path\to\image1.png
    echo    gen_resumes.bat  path\to\image1.png path\to\image2.jpg
    echo.
    echo Tip: you can also run the python script directly:
    echo    venv\Scripts\python.exe tools\gen\jd_image_to_txt.py --generate image.png
    echo.
    pause
    exit /b 1
)

if exist "venv\Scripts\python.exe" (
    venv\Scripts\python.exe tools\gen\jd_image_to_txt.py --generate %*
) else (
    echo [ERROR] Virtual environment not found.
    echo Please run run.bat first to create it.
    echo.
    pause
    exit /b 1
)

echo.
echo Pipeline finished. Check the resources\jobs\ and resources\resumes\ folders.
pause > nul
