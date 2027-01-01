@echo off
setlocal
cd /d "%~dp0"
echo ===========================================================
echo   Register J.A.R.V.I.S. MCP Server into Google Antigravity
echo ===========================================================
echo.

if exist ".venv\Scripts\python.exe" (
    .venv\Scripts\python.exe register_antigravity_mcp.py
) else (
    python register_antigravity_mcp.py
)

echo.
echo [DONE] Restart Google Antigravity sekali agar MCP server 'jarvis' terbaca.
echo Lalu jalankan run_jarvis.bat dan pilih mode 'Antigravity MCP (0 API Key)'.
echo Di chat Antigravity, cukup ketik:
echo   "Aktifkan Jarvis Voice Mode pakai MCP jarvis (jarvis_wait_inbox, jarvis_reply, jarvis_see, jarvis_find, jarvis_act, jarvis_android)."
echo.
pause
endlocal
