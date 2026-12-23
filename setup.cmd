@echo off
rem One-time setup on Windows: creates .venv and installs the dependencies. Safe to run again.
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3.12 -m venv .venv 2>nul || py -3.11 -m venv .venv 2>nul || py -3 -m venv .venv 2>nul || python -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
  echo Could not create .venv. Install Python 3.11 or newer from python.org, then run setup.cmd again. 1>&2
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --upgrade pip || exit /b 1
".venv\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
if not exist ".env" copy ".env.example" ".env" >nul
echo.
echo Done. Next:  run.cmd doctor   then   run.cmd serve
