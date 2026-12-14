"""Actualizaciones automáticas de LMap LiDAR.

Un "origen de actualizaciones" es una carpeta (local, de red u OneDrive/Drive sincronizado) o una
dirección https que contiene:
    version.json   {"version": "2.1.0", "fecha": "...", "notas": "...", "archivo": "LMap_LiDAR_2.1.0.zip",
                    "sha256": "...", "librerias": "<sha256 de requirements.txt>"}
    LMap_LiDAR_2.1.0.zip   (la app, sin .venv)

La app compara su versión con la publicada; al instalar: descarga/copia el zip, verifica el sha256,
respalda los archivos actuales, los reemplaza (nunca toca .venv ni las obras) e instala librerías
nuevas si requirements.txt cambió. Luego la app se reinicia.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent          # carpeta de instalación
DATOS = Path.home() / "LMap_LiDAR"
CONFIG = DATOS / "config.json"
ORIGEN_DEFECTO = str(Path.home() / "Documents" / "LMap LiDAR Actualizaciones")
NO_TOCAR = {".venv", "__pycache__", "demo"}


def version_actual() -> str:
    try:
        return (APP_DIR / "obralidar" / "VERSION").read_text(encoding="utf-8").strip()
    except Exception:
        return "0.0.0"


def _num(v):
    out = []
    for p in str(v).split("."):
        try:
            out.append(int("".join(ch for ch in p if ch.isdigit()) or 0))
        except ValueError:
            out.append(0)
    return tuple(out + [0] * (4 - len(out)))


def leer_config() -> dict:
    try:
        c = json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        c = {}
    c.setdefault("origen", ORIGEN_DEFECTO)
    c.setdefault("buscar_al_abrir", True)
    return c


def guardar_config(c: dict):
    DATOS.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")


def _es_url(o):
    return str(o).lower().startswith(("http://", "https://"))


def _leer(origen, nombre, binario=False, timeout=20):
    if _es_url(origen):
        url = origen.rstrip("/") + "/" + nombre
        with urllib.request.urlopen(url, timeout=timeout) as r:
            d = r.read()
    else:
        d = (Path(origen) / nombre).read_bytes()
    return d if binario else d.decode("utf-8")


def buscar(origen=None) -> dict:
    c = leer_config()
    origen = origen or c["origen"]
    act = version_actual()
    res = {"actual": act, "origen": origen, "disponible": None, "hay_nueva": False, "error": ""}
    if not origen:
        res["error"] = "No hay un origen de actualizaciones configurado"
        return res
    try:
        info = json.loads(_leer(origen, "version.json"))
    except FileNotFoundError:
        res["error"] = "En el origen todavía no hay versiones publicadas"
        return res
    except Exception as e:  # sin red, carpeta no disponible…
        res["error"] = f"No se pudo revisar el origen: {e}"
        return res
    res["disponible"] = info
    res["hay_nueva"] = _num(info.get("version", "0")) > _num(act)
    return res


def _sha(b: bytes):
    return hashlib.sha256(b).hexdigest()


def instalar(progreso=None, log=print, origen=None) -> dict:
    prog = progreso or (lambda f, m: None)
    b = buscar(origen)
    if b["error"]:
        raise RuntimeError(b["error"])
    if not b["hay_nueva"]:
        return {"instalada": False, "mensaje": "Ya tienes la última versión", "version": b["actual"]}
    info = b["disponible"]
    prog(0.05, f"Descargando versión {info['version']}…")
    datos = _leer(b["origen"], info["archivo"], binario=True, timeout=300)
    if info.get("sha256") and _sha(datos) != info["sha256"]:
        raise RuntimeError("El paquete descargado está dañado (sha256 no coincide). No se instaló nada.")
    prog(0.3, "Verificando paquete…")
    tmp = Path(tempfile.mkdtemp(prefix="lmap_act_"))
    zf = tmp / "paquete.zip"
    zf.write_bytes(datos)
    nuevo = tmp / "nuevo"
    with zipfile.ZipFile(zf) as z:
        for n in z.namelist():   # evitar rutas que salgan de la carpeta
            if n.startswith("/") or ".." in Path(n).parts:
                raise RuntimeError("Paquete inválido")
        z.extractall(nuevo)
    raiz = nuevo
    hijos = [p for p in nuevo.iterdir()]
    if len(hijos) == 1 and hijos[0].is_dir():
        raiz = hijos[0]
    if not (raiz / "obralidar" / "VERSION").exists():
        raise RuntimeError("El paquete no parece de LMap LiDAR")
    req_antes = _sha((APP_DIR / "requirements.txt").read_bytes()) if (APP_DIR / "requirements.txt").exists() else ""
    # respaldo
    prog(0.45, "Respaldando la versión actual…")
    resp = DATOS / "respaldos" / f"{b['actual']}_{time.strftime('%Y%m%d_%H%M%S')}"
    resp.mkdir(parents=True, exist_ok=True)
    for p in APP_DIR.iterdir():
        if p.name in NO_TOCAR:
            continue
        (shutil.copytree(p, resp / p.name, ignore=shutil.ignore_patterns("__pycache__")) if p.is_dir()
         else shutil.copy2(p, resp / p.name))
    # reemplazo
    prog(0.6, "Instalando archivos nuevos…")
    for p in raiz.iterdir():
        if p.name in NO_TOCAR:
            continue
        dst = APP_DIR / p.name
        if p.is_dir():
            if dst.exists():
                shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(p, dst)
        else:
            shutil.copy2(p, dst)
        log(f"actualizado: {p.name}")
    req_despues = _sha((APP_DIR / "requirements.txt").read_bytes())
    if req_antes != req_despues:
        prog(0.75, "Instalando librerías nuevas…")
        py = Path(sys.executable)
        if py.name.lower() == "pythonw.exe":
            py = py.with_name("python.exe")
        r = subprocess.run([str(py), "-m", "pip", "install", "-r", str(APP_DIR / "requirements.txt")],
                           capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        log(r.stdout[-3000:]); log(r.stderr[-3000:])
        if r.returncode != 0:
            raise RuntimeError("Los archivos se actualizaron pero falló la instalación de librerías; "
                               "ejecuta 'INSTALAR (primera vez).bat'.")
    shutil.rmtree(tmp, ignore_errors=True)
    prog(1.0, "Actualización instalada")
    return {"instalada": True, "version": info["version"], "notas": info.get("notas", ""), "respaldo": str(resp)}


def reiniciar(retraso=1.0):
    """Lanza de nuevo la app y termina este proceso."""
    args = [sys.executable] + sys.argv
    flags = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    if sys.platform == "win32":
        # esperar a que este proceso libere el puerto antes de arrancar el nuevo
        linea = 'cmd.exe /c timeout /t 2 /nobreak >nul & start "" ' + " ".join(f'"{a}"' for a in args)
        subprocess.Popen(linea, cwd=str(APP_DIR), creationflags=flags | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        subprocess.Popen(["sh", "-c", "sleep 2; exec " + " ".join(f"'{a}'" for a in args)], cwd=str(APP_DIR),
                         start_new_session=True)
    time.sleep(retraso)
    os._exit(0)


def publicar(destino, notas="", version=None) -> dict:
    """Empaqueta esta instalación como nueva versión en `destino` (carpeta de actualizaciones)."""
    destino = Path(destino)
    destino.mkdir(parents=True, exist_ok=True)
    v = version or version_actual()
    nombre = f"LMap_LiDAR_{v}.zip"
    zpath = destino / nombre
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for p in APP_DIR.rglob("*"):
            rel = p.relative_to(APP_DIR)
            if any(part in NO_TOCAR for part in rel.parts) or p.is_dir() or p.suffix == ".pyc":
                continue
            z.write(p, Path("LMap LiDAR") / rel)
    info = {"version": v, "fecha": time.strftime("%Y-%m-%d %H:%M"), "notas": notas, "archivo": nombre,
            "sha256": _sha(zpath.read_bytes()),
            "librerias": _sha((APP_DIR / "requirements.txt").read_bytes())}
    (destino / "version.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    return info


if __name__ == "__main__":
    # python -m obralidar.actualizador publicar "<carpeta>" "notas"
    if len(sys.argv) >= 3 and sys.argv[1] == "publicar":
        print(publicar(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ""))
    else:
        print(json.dumps(buscar(), ensure_ascii=False, indent=1))
