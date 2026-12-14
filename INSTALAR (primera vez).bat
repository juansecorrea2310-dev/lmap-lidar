@echo off
title Instalar LMap LiDAR
cd /d "%~dp0"
echo.
echo === Instalando LMap LiDAR (solo la primera vez, tarda unos minutos) ===
echo.
set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY (where python >nul 2>nul && set PY=python)
if defined PY (%PY% -c "import sys" >nul 2>nul || set PY=)
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY (
  echo Python no esta instalado: instalando Python 3.12 desde Microsoft winget...
  winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
  if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
)
if not defined PY (
  echo No se encontro Python. Instala Python 3.12 desde python.org
  echo y marca la casilla "Add python.exe to PATH". Luego vuelve a ejecutar este archivo.
  start https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
%PY% -c "import sys; assert (3,10)<=sys.version_info[:2]<=(3,14), sys.version" || (
  echo Se necesita Python entre 3.10 y 3.14. Version encontrada:
  %PY% --version
  pause
  exit /b 1
)
if not exist .venv %PY% -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Hubo un error instalando librerias. Revisa tu conexion a internet. Si persiste, instala Python 3.12 y vuelve a intentar.
  pause
  exit /b 1
)
echo Instalando ventana propia (opcional; si falla se usa el navegador)...
.venv\Scripts\python -m pip install pywebview
echo Creando accesos directos en el escritorio...
powershell -NoProfile -Command "$w=New-Object -ComObject WScript.Shell; $d=[Environment]::GetFolderPath('Desktop'); $s=$w.CreateShortcut($d+'\LMap LiDAR.lnk'); $s.TargetPath='%~dp0.venv\Scripts\pythonw.exe'; $s.Arguments='LMap_LiDAR.py'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0obralidar\web\lmap_icono.ico,0'; $s.Description='LMap LiDAR'; $s.Save()"
echo.
echo === Listo. Abre LMap LiDAR desde el acceso directo del escritorio. ===
pause
