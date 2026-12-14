@echo off
cd /d "%~dp0"
echo Generando datos de prueba (dos vuelos LiDAR y una ortofoto) en la carpeta "demo"...
.venv\Scripts\python pruebas\generar_demo.py demo
pause
