@echo off
setlocal
echo ===================================================
echo   J.A.R.V.I.S. Windows Desktop - Setup Installer
echo ===================================================
echo.

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Python 3.11+ tidak ditemukan di PATH.
    echo Download Python dari https://www.python.org/downloads/ dan centang "Add Python to PATH".
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [1/3] Membuat virtual environment (.venv)...
    python -m venv .venv
)

echo [2/3] Mengupgrade pip...
.venv\Scripts\python.exe -m pip install --upgrade pip

echo [3/3] Menginstall dependencies J.A.R.V.I.S. (google-genai, PySide6, audio, Windows control)...
.venv\Scripts\pip.exe install -r requirements.txt

if %errorlevel% neq 0 (
    echo.
    echo [ERROR] Instalasi gagal. Periksa koneksi internet dan versi Python (minimal 3.11).
    pause
    exit /b 1
)

echo.
echo ===================================================
echo   Setup selesai!
echo   1. Jalankan run_jarvis.bat untuk mulai.
echo   2. (Opsional) Jalankan ".venv\Scripts\python.exe download_models.py"
echo      untuk install offline Silero VAD + Sherpa-ONNX STT Bahasa Indonesia.
echo   3. (Opsional 0 API Key) Jalankan register_antigravity_mcp.bat
echo      untuk memakai kuota Antigravity via MCP Server resmi.
echo ===================================================
pause
