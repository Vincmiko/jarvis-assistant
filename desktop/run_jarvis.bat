@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Virtual environment belum ada. Menjalankan setup_windows.bat dulu...
    call setup_windows.bat
)

start "" ".venv\Scripts\pythonw.exe" main.py
if %errorlevel% neq 0 (
    ".venv\Scripts\python.exe" main.py
    pause
)
