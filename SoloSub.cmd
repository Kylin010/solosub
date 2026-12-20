@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "OPENBLAS_NUM_THREADS=1"
set "SOLOSUB_CALLER=%CD%"
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
 echo Run Setup.cmd first.
 popd
 pause
 exit /b 2
)
if /I "%~1"=="--help" (
 ".venv\Scripts\python.exe" -m solosub --domestic --help
 echo Use --classic to open the other transcription modes.
 ".venv\Scripts\python.exe" -m solosub --help
 goto :finish
)
if /I "%~1"=="--classic" goto :classic
if /I "%~1"=="--check" (
 ".venv\Scripts\python.exe" -m solosub --domestic --check
 goto :finish
)
if /I "%~1"=="--domestic" goto :domestic
".venv\Scripts\python.exe" -u -m solosub --domestic --interactive %*
goto :finish
:domestic
".venv\Scripts\python.exe" -u -m solosub %*
goto :finish
:classic
set "INPUT="
if not "%~2"=="" set "INPUT=%~f2"
if not defined INPUT (
 ".venv\Scripts\python.exe" -u -m solosub --interactive
) else (
 ".venv\Scripts\python.exe" -u -m solosub --interactive "%INPUT%"
)
:finish
set "STATUS=%ERRORLEVEL%"
popd
if not "%STATUS%"=="0" pause
exit /b %STATUS%
