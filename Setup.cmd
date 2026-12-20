@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
 py -3.10 -m venv .venv || goto :error
)
".venv\Scripts\python.exe" -m pip --version >nul 2>&1 || ".venv\Scripts\python.exe" -m ensurepip --upgrade || goto :error
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || goto :error
".venv\Scripts\python.exe" tools\bootstrap.py %* || goto :error
".venv\Scripts\python.exe" tools\build_studio.py || goto :error
popd
exit /b 0

:error
echo Setup failed. Please check Python 3.10 x64 and network access.
popd
pause
exit /b 1
