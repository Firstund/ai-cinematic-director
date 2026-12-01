@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
where python >nul 2>&1
if %errorlevel%==0 (
  python scripts\start_app.py
  goto done
)
where py >nul 2>&1
if %errorlevel%==0 (
  py -3 scripts\start_app.py
  goto done
)
echo Python was not found.
echo Install Python 3.10 or newer from https://www.python.org/downloads/
echo and check "Add python.exe to PATH". Then double-click start.bat again.
echo The Korean steps are in README.md.
pause
exit /b 1
:done
echo.
echo The program stopped. You can close this window.
pause
