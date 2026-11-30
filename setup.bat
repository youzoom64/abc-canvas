@echo off
call "%~dp0abc_windows.bat" setup %*
if errorlevel 1 exit /b 1
if not defined ABC_CANVAS_NONINTERACTIVE pause
