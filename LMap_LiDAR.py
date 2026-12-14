"""LMap LiDAR — motor de procesamiento + interfaz web.

  python LMap_LiDAR.py                 abre la app en una ventana propia
  python LMap_LiDAR.py --navegador     la abre en el navegador predeterminado
  python LMap_LiDAR.py --red           permite entrar desde otros PCs de la red (http://IP:8765)
  python LMap_LiDAR.py --puerto 9000   cambia el puerto
"""
import argparse
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path


def puerto_libre(p):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def _sin_consola():
    """Con pythonw.exe no hay consola: mandar los mensajes a un archivo de registro."""
    if sys.stdout is None or sys.stderr is None:
        from pathlib import Path
        d = Path.home() / "LMap_LiDAR"
        d.mkdir(parents=True, exist_ok=True)
        f = open(d / "lmap.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f


def _migrar_y_acceso():
    """Pasa los datos de la versión anterior (LP LiDAR) y deja el acceso directo con el nombre nuevo."""
    from pathlib import Path
    viejo, nuevo = Path.home() / "LPLiDAR", Path.home() / "LMap_LiDAR"
    try:
        if viejo.exists() and not nuevo.exists():
            viejo.rename(nuevo)
    except Exception as e:
        print("No se pudo migrar la carpeta de datos:", e)
    if sys.platform != "win32":
        return
    try:
        import subprocess
        app = Path(__file__).resolve().parent
        esc = Path(os.path.join(os.environ.get("USERPROFILE", str(Path.home())), "Desktop"))
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                           capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.stdout.strip():
            esc = Path(r.stdout.strip())
        nuevo_lnk = esc / "LMap LiDAR.lnk"
        if not nuevo_lnk.exists():
            pyw = app / ".venv" / "Scripts" / "pythonw.exe"
            ico = app / "obralidar" / "web" / "lmap_icono.ico"
            ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{nuevo_lnk}'); "
                  f"$s.TargetPath='{pyw}'; $s.Arguments='LMap_LiDAR.py'; $s.WorkingDirectory='{app}'; "
                  f"$s.IconLocation='{ico},0'; $s.Description='LMap LiDAR'; $s.Save()")
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        viejo_lnk = esc / "LP LiDAR.lnk"
        if viejo_lnk.exists() and nuevo_lnk.exists():
            viejo_lnk.unlink()
    except Exception as e:
        print("No se pudo crear el acceso directo:", e)


APP_ID = "LMap.LiDAR.App"
ICONO = Path(__file__).resolve().parent / "obralidar" / "web" / "lmap_icono.ico"


def _identidad_windows():
    """Que Windows muestre LMap en la barra de tareas y no el ícono de Python."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception as e:
        print("AppUserModelID:", e)


def _poner_icono_ventana(titulo="LMap LiDAR"):
    """Asigna el ícono .ico a la ventana (barra de tareas y Alt+Tab)."""
    if os.name != "nt" or not ICONO.exists():
        return
    try:
        import ctypes
        u = ctypes.windll.user32
        u.FindWindowW.restype = ctypes.c_void_p
        u.LoadImageW.restype = ctypes.c_void_p
        u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        for _ in range(100):
            hwnd = u.FindWindowW(None, titulo)
            if hwnd:
                break
            time.sleep(0.1)
        if not hwnd:
            return
        grande = u.LoadImageW(None, str(ICONO), 1, 256, 256, 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
        chico = u.LoadImageW(None, str(ICONO), 1, 32, 32, 0x10)
        if grande:
            u.SendMessageW(hwnd, 0x80, ctypes.c_void_p(1), ctypes.c_void_p(grande))   # WM_SETICON ICON_BIG
        if chico:
            u.SendMessageW(hwnd, 0x80, ctypes.c_void_p(0), ctypes.c_void_p(chico))    # ICON_SMALL
    except Exception as e:
        print("Ícono de ventana:", e)


def _responde(url):
    try:
        import urllib.request
        with urllib.request.urlopen(url + "api/actualizacion", timeout=2) as r:
            return r.status < 500
    except Exception:
        return False


def main():
    _identidad_windows()
    _migrar_y_acceso()
    _sin_consola()
    ap = argparse.ArgumentParser(description="LMap LiDAR")
    ap.add_argument("--red", action="store_true", help="aceptar conexiones de otros equipos de la red")
    ap.add_argument("--puerto", type=int, default=8765)
    ap.add_argument("--navegador", action="store_true", help="abrir en el navegador en vez de ventana propia")
    ap.add_argument("--sin-ventana", action="store_true", help="solo el motor (servidor)")
    a = ap.parse_args()

    url = f"http://127.0.0.1:{a.puerto}/"
    if not puerto_libre(a.puerto):
        # puede ser la versión anterior cerrándose tras una actualización: esperar a que libere el puerto
        for _ in range(60):
            time.sleep(0.25)
            if puerto_libre(a.puerto):
                break
        else:
            if _responde(url):   # de verdad hay otra ventana de LMap abierta: solo mostrar la interfaz
                webbrowser.open(url)
                return
    os.environ["OBRALIDAR_PUERTO"] = str(a.puerto)
    os.environ["OBRALIDAR_RED"] = "1" if a.red else "0"
    import uvicorn
    from obralidar.servidor.api import app
    cfg = uvicorn.Config(app, host="0.0.0.0" if a.red else "127.0.0.1", port=a.puerto, log_level="warning")
    srv = uvicorn.Server(cfg)
    hilo = threading.Thread(target=srv.run, daemon=True)
    hilo.start()
    for _ in range(100):
        if not puerto_libre(a.puerto):
            break
        time.sleep(0.1)
    print(f"LMap LiDAR en {url}" + (f"  (en la red: http://{socket.gethostbyname(socket.gethostname())}:{a.puerto}/)" if a.red else ""))

    if a.sin_ventana:
        hilo.join()
        return
    if not a.navegador:
        try:
            import webview
            ven = webview.create_window("LMap LiDAR", url, width=1600, height=950, min_size=(1100, 700))
            ven.events.shown += lambda: threading.Thread(target=_poner_icono_ventana, daemon=True).start()
            webview.start()
            srv.should_exit = True
            return
        except Exception as e:  # sin WebView2 / GTK: usar el navegador
            print("Ventana propia no disponible, se abre el navegador:", e)
    webbrowser.open(url)
    try:
        while hilo.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        srv.should_exit = True


if __name__ == "__main__":
    main()
