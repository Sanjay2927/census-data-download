@echo off
cd /d "%~dp0"

if exist ".venv\installed.ok" goto run

echo === First-time setup: this takes 1-3 minutes ===
if not exist ".venv\Scripts\python.exe" (
    py -3.13 -m venv .venv
    if errorlevel 1 goto fail
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
echo ok > ".venv\installed.ok"

:run
echo === Starting the app - your browser will open. Close this window to stop it. ===
".venv\Scripts\python.exe" -m streamlit run app.py
pause
exit /b

:fail
echo.
echo *** Setup failed. Copy the error text above and send it for help. ***
pause
