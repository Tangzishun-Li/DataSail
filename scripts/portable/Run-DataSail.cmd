@echo off
setlocal
cd /d "%~dp0" || exit /b 1
"python\python.exe" -I -B -X utf8 launch.py %*
if errorlevel 1 (
  echo DataSail stopped with an error.
  pause
  exit /b 1
)
