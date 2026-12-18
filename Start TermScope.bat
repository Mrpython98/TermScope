@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv
  if errorlevel 1 goto fail
)
.venv\Scripts\python.exe -c "import textual, psutil" >nul 2>&1
if errorlevel 1 (
  .venv\Scripts\python.exe -m pip install -e .
  if errorlevel 1 goto fail
)
.venv\Scripts\python.exe -m termscope %*
exit /b %errorlevel%
:fail
echo Setup failed. Install Python 3.11+ with the Python launcher and try again.
pause
exit /b 1
