@echo off
title Manhwa Recap AI Dashboard
cd /d "%~dp0"
set "PYTHONPATH=%CD%;%PYTHONPATH%"

echo ==============================================
echo   Building React Frontend (Vite)...
echo ==============================================
cd react_web
call npm run build
if errorlevel 1 goto :build_error
cd ..

echo.
echo ==============================================
echo   Starting Manhwa Recap AI Local Web App...
echo   Server running at: http://localhost:8000
echo ==============================================
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://localhost:8000"
python -u web_server.py
pause
goto :eof

:build_error
cd ..
echo.
echo Frontend build failed. Fix the Vite errors above and run this launcher again.
pause
