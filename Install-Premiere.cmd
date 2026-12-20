@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B tools\install_premiere.py
) else (
  py -3.10 -B tools\install_premiere.py
)
set "result=%ERRORLEVEL%"
popd
pause
exit /b %result%
