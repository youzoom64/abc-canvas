@echo off
call "%~dp0abc_windows.bat" codex-setup %*
if errorlevel 1 exit /b 1
if not defined ABC_CANVAS_NONINTERACTIVE pause
