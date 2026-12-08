@echo off
setlocal
cd /d "%~dp0"
echo ===============================================
echo ECO-DC Simple Control - Windows setup
echo ===============================================
if exist ".venv\Scripts\python.exe" goto install
py -3.12 -m venv .venv >nul 2>nul
if not errorlevel 1 goto install
py -3.11 -m venv .venv >nul 2>nul
if not errorlevel 1 goto install
echo Python 3.11 or 3.12 was not found. Install Python 3.12 x64, then run this file again.
pause
exit /b 1
:install
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo.
echo Setup complete. Next run run_tests.bat, then run_dashboard.bat.
pause
exit /b 0
:failed
echo Setup failed. Keep this window open and share the error text.
pause
exit /b 1
