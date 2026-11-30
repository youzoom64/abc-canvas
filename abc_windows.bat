@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if defined ABC_CANVAS_PYTHON goto explicit
if exist "%~dp0.venv\Scripts\python.exe" goto venv
py -3 -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 goto py
python -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 goto python
echo Python 3.10 or newer was not found.
echo Install Python from https://www.python.org/downloads/windows/
echo Select "Add python.exe to PATH", then double-click this BAT again.
goto failed
:explicit
"%ABC_CANVAS_PYTHON%" "%~dp0launcher.py" %*
goto result
:venv
"%~dp0.venv\Scripts\python.exe" "%~dp0launcher.py" %*
goto result
:py
py -3 "%~dp0launcher.py" %*
goto result
:python
python "%~dp0launcher.py" %*
:result
if errorlevel 1 goto failed
exit /b 0
:failed
if not defined ABC_CANVAS_NONINTERACTIVE pause
exit /b 1
