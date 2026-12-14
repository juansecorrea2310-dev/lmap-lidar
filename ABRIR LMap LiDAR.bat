@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\pythonw.exe (
  echo Primero ejecuta "INSTALAR (primera vez).bat"
  pause
  exit /b 1
)
start "" .venv\Scripts\pythonw.exe LMap_LiDAR.py %*
