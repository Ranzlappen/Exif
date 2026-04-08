@echo off
REM ============================================================
REM  MetaTable v0.1.0 - Build Script (Windows)
REM  Produces a single portable MetaTable.exe (~15-20 MB)
REM ============================================================

echo.
echo  MetaTable Build Script
echo  ======================
echo.

REM --- Check Python ---
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python not found in PATH. Install Python 3.11+ first.
    pause
    exit /b 1
)

REM --- Check exiftool.exe ---
if not exist "exiftool.exe" (
    echo [ERROR] exiftool.exe not found in project root.
    echo         Download from: https://exiftool.org
    echo         Rename the executable to exiftool.exe and place it here.
    pause
    exit /b 1
)

REM --- Install dependencies ---
echo [1/3] Installing dependencies...
pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)

REM --- Clean previous build ---
echo [2/3] Cleaning previous build artifacts...
if exist "dist" rmdir /s /q dist
if exist "build" rmdir /s /q build
if exist "MetaTable.spec" del MetaTable.spec

REM --- Build with PyInstaller ---
echo [3/3] Building MetaTable.exe with PyInstaller...
pyinstaller ^
    --onefile ^
    --windowed ^
    --name MetaTable ^
    --add-data "exiftool.exe;." ^
    --icon NONE ^
    --clean ^
    --noconfirm ^
    main.py

if %errorlevel% neq 0 (
    echo [ERROR] PyInstaller build failed.
    pause
    exit /b 1
)

echo.
echo  ========================================
echo   BUILD SUCCESSFUL!
echo   Output: dist\MetaTable.exe
echo  ========================================
echo.

REM --- Show file size ---
for %%A in (dist\MetaTable.exe) do echo  File size: %%~zA bytes

pause
