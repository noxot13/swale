@echo off
rem Swale with a console window: shows messages and errors (for troubleshooting).
setlocal
set "SWALE_DIR=%~dp0"
set "SWALE_BIN=%SWALE_DIR%bin"
set "SWALE_EXE=%SWALE_DIR%Swale.exe"
set "PATH=%SWALE_BIN%;%PATH%"
set "PYTHONIOENCODING=utf-8"
"%SWALE_DIR%python\python.exe" -I -m swale %*
echo.
echo Swale exited with code %ERRORLEVEL%.
pause
