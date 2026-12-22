@echo off
cd /d "%~dp0"
where pythonw >nul 2>&1
if errorlevel 1 goto console
start "" pythonw run.py >nul 2>&1
exit /b 0

:console
where python >nul 2>&1
if errorlevel 1 goto missing
rem python.exe needs a console of its own; keep it minimised.
start "Lumen" /min python run.py
exit /b 0

:missing
echo Python was not found on PATH. Install Python 3.12 and try again.
pause
exit /b 1
