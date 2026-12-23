@echo off
rem Windows launcher: run.cmd run ^| serve ^| check ^| report ^| fees-check ^| doctor ^| import-distributor ^| watch
rem Same as ./run on a Mac: runs the app from this folder's virtualenv without installing the package.
setlocal
set "DIR=%~dp0"
if not exist "%DIR%.venv\Scripts\python.exe" (
  echo No virtualenv yet. Run:  setup.cmd 1>&2
  exit /b 1
)
set "PYTHONPATH=%DIR:~0,-1%;%PYTHONPATH%"
"%DIR%.venv\Scripts\python.exe" -m arb %*
