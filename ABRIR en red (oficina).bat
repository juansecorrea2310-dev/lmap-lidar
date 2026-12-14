@echo off
title LMap LiDAR - modo red
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Primero ejecuta "INSTALAR (primera vez).bat"
  pause
  exit /b 1
)
echo Motor de LMap LiDAR para toda la oficina. Deja esta ventana abierta.
echo Si Windows pregunta por el firewall, permite el acceso en redes privadas.
echo.
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do for /f "tokens=1" %%b in ("%%a") do echo   Desde otros PCs entra a:  http://%%b:8765
echo.
.venv\Scripts\python.exe LMap_LiDAR.py --red --navegador
pause
