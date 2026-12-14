"""Generación de ortofotos con OpenDroneMap (ODM).

Tres formas de ejecutar ODM, todas con los mismos resultados:
  - "nativo":  ODM instalado en Windows (instalador oficial, carpeta con run.bat).
  - "docker":  imagen opendronemap/odm en Docker Desktop.
  - "nodeodm": un servidor NodeODM (otro PC de la oficina, WebODM o la nube), vía pyodm.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

EXT_FOTOS = {".jpg", ".jpeg", ".tif", ".tiff", ".dng", ".png"}

CALIDADES = {
    "Rápida (solo ortofoto)": {
        "fast-orthophoto": True, "orthophoto-resolution": 5, "feature-quality": "medium",
        "skip-3dmodel": True, "auto-boundary": True,
    },
    "Estándar (ortofoto + DSM/DTM + nube)": {
        "dsm": True, "dtm": True, "orthophoto-resolution": 3, "dem-resolution": 5,
        "feature-quality": "high", "pc-quality": "medium", "skip-3dmodel": True, "auto-boundary": True,
    },
    "Alta (detalle máximo, lenta)": {
        "dsm": True, "dtm": True, "orthophoto-resolution": 2, "dem-resolution": 4,
        "feature-quality": "ultra", "pc-quality": "high", "skip-3dmodel": True, "auto-boundary": True,
    },
}

# etapas de ODM en orden y su peso aproximado en el tiempo total
ETAPAS = [
    ("dataset", 0.02, "Leyendo fotos"), ("split", 0.03, "Dividiendo"), ("merge", 0.03, "Uniendo"),
    ("opensfm", 0.30, "Alineando fotos (SfM)"), ("openmvs", 0.62, "Nube densa (MVS)"),
    ("odm_filterpoints", 0.66, "Filtrando puntos"), ("odm_meshing", 0.72, "Malla"),
    ("mvs_texturing", 0.78, "Texturizado"), ("odm_georeferencing", 0.82, "Georreferenciando"),
    ("odm_dem", 0.88, "Modelos de elevación"), ("odm_orthophoto", 0.96, "Ortofoto"),
    ("odm_report", 0.98, "Informe"), ("odm_postprocess", 0.99, "Terminando"),
]
_RE_ETAPA = re.compile(r"Running (\w+) stage")


class CanceladoODM(Exception):
    pass


@dataclass
class ResultadosODM:
    carpeta: Path
    ortofoto: Path | None = None
    dsm: Path | None = None
    dtm: Path | None = None
    nube: Path | None = None
    informe: Path | None = None
    extra: dict = field(default_factory=dict)

    @classmethod
    def buscar(cls, carpeta):
        c = Path(carpeta)

        def ex(*p):
            q = c.joinpath(*p)
            return q if q.exists() else None
        return cls(c, ex("odm_orthophoto", "odm_orthophoto.tif"), ex("odm_dem", "dsm.tif"),
                   ex("odm_dem", "dtm.tif"), ex("odm_georeferencing", "odm_georeferenced_model.laz"),
                   ex("odm_report", "report.pdf"))

    def vacio(self):
        return not any([self.ortofoto, self.dsm, self.dtm, self.nube])


def listar_fotos(carpeta) -> list[Path]:
    c = Path(carpeta)
    return sorted(p for p in c.iterdir() if p.is_file() and p.suffix.lower() in EXT_FOTOS)


def gps_fotos(fotos) -> list[tuple[str, float, float, float]]:
    """Lee la posición GPS del EXIF de cada foto: [(nombre, lat, lon, alt)]."""
    from PIL import Image
    out = []
    for f in fotos:
        try:
            with Image.open(f) as im:
                gps = im.getexif().get_ifd(0x8825)
            if not gps:
                continue

            def dms(v, ref):
                d = float(v[0]) + float(v[1]) / 60 + float(v[2]) / 3600
                return -d if ref in ("S", "W") else d
            lat = dms(gps[2], gps[1])
            lon = dms(gps[4], gps[3])
            alt = float(gps.get(6, 0.0))
            out.append((Path(f).name, lat, lon, alt))
        except Exception:
            continue
    return out


def _args_cli(opciones: dict) -> list[str]:
    a = []
    for k, v in opciones.items():
        if v is True:
            a.append(f"--{k}")
        elif v is False or v is None:
            continue
        else:
            a += [f"--{k}", str(v)]
    return a


def buscar_odm_nativo() -> Path | None:
    """Intenta encontrar la instalación nativa de ODM en Windows."""
    cands = [os.environ.get("ODM_HOME", ""), r"C:\ODM", r"C:\Program Files\ODM",
             str(Path.home() / "AppData" / "Local" / "Programs" / "ODM"),
             str(Path.home() / "ODM")]
    for c in cands:
        if c and (Path(c) / "run.bat").exists():
            return Path(c)
    return None


def docker_disponible() -> bool:
    try:
        r = subprocess.run(["docker", "info"], capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except Exception:
        return False


@dataclass
class TrabajoODM:
    fotos: list
    carpeta_trabajo: Path                # aquí se crea <carpeta_trabajo>/<nombre>/images ...
    nombre: str
    opciones: dict
    motor: str = "nativo"                # nativo | docker | nodeodm
    odm_dir: Path | None = None          # para nativo
    docker_gpu: bool = False
    host: str = "localhost"              # para nodeodm
    puerto: int = 3000
    token: str = ""
    gcp: Path | None = None              # archivo gcp_list.txt opcional

    _proc: subprocess.Popen | None = None
    _tarea = None
    _cancelado: bool = False

    @property
    def carpeta_proyecto(self) -> Path:
        return Path(self.carpeta_trabajo) / self.nombre

    def cancelar(self):
        self._cancelado = True
        try:
            if self._proc and self._proc.poll() is None:
                if self.motor == "docker":
                    subprocess.run(["docker", "kill", self._nombre_contenedor()], capture_output=True)
                if sys.platform == "win32":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(self._proc.pid)], capture_output=True)
                else:
                    self._proc.terminate()
            if self._tarea is not None:
                self._tarea.cancel()
        except Exception:
            pass

    def _nombre_contenedor(self):
        return "obralidar-odm-" + re.sub(r"[^a-zA-Z0-9_.-]", "_", self.nombre)

    # ---------------------------------------------------------------- preparación
    def preparar(self, log):
        img = self.carpeta_proyecto / "images"
        img.mkdir(parents=True, exist_ok=True)
        existentes = {p.name for p in img.iterdir()}
        n = 0
        for f in self.fotos:
            f = Path(f)
            if f.name in existentes:
                continue
            try:
                os.link(f, img / f.name)      # enlace duro: no ocupa espacio extra (misma unidad)
            except Exception:
                shutil.copy2(f, img / f.name)
            n += 1
        if self.gcp:
            shutil.copy2(self.gcp, self.carpeta_proyecto / "gcp_list.txt")
        log(f"{len(self.fotos)} fotos listas en {img} ({n} nuevas)")

    # ---------------------------------------------------------------- ejecución
    def ejecutar(self, progreso: Callable[[float, str], None], log: Callable[[str], None]) -> ResultadosODM:
        if self.motor == "nodeodm":
            return self._ejecutar_nodeodm(progreso, log)
        self.preparar(log)
        opts = dict(self.opciones)
        if self.gcp:
            opts["gcp"] = (str(self.carpeta_proyecto / "gcp_list.txt") if self.motor == "nativo"
                           else f"/datasets/{self.nombre}/gcp_list.txt")
        if self.motor == "nativo":
            odm = Path(self.odm_dir or buscar_odm_nativo() or "")
            run = odm / "run.bat"
            if not run.exists():
                raise FileNotFoundError("No se encontró ODM (run.bat). Indica la carpeta de instalación de ODM.")
            cmd = ["cmd.exe", "/c", str(run), str(self.carpeta_proyecto)] + _args_cli(opts)
            cwd = str(odm)
        elif self.motor == "docker":
            imagen = "opendronemap/odm:gpu" if self.docker_gpu else "opendronemap/odm"
            vol = str(Path(self.carpeta_trabajo).resolve())
            cmd = ["docker", "run", "--rm", "--name", self._nombre_contenedor(), "-v", f"{vol}:/datasets"]
            if self.docker_gpu:
                cmd += ["--gpus", "all"]
            cmd += [imagen, "--project-path", "/datasets", self.nombre] + _args_cli(opts)
            cwd = None
        else:
            raise ValueError(self.motor)
        log("> " + " ".join(cmd))
        return self._correr(cmd, cwd, progreso, log)

    def _correr(self, cmd, cwd, progreso, log):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      text=True, encoding="utf-8", errors="replace", bufsize=1,
                                      creationflags=flags)
        frac, etiqueta = 0.0, "Iniciando ODM"
        progreso(frac, etiqueta)
        ultimas = []
        for linea in self._proc.stdout:
            linea = linea.rstrip()
            if not linea:
                continue
            log(linea)
            ultimas = (ultimas + [linea])[-40:]
            m = _RE_ETAPA.search(linea)
            if m:
                for i, (k, f, et) in enumerate(ETAPAS):
                    if k == m.group(1):
                        frac = ETAPAS[i - 1][1] if i > 0 else 0.0
                        etiqueta = et
                        progreso(frac, etiqueta)
                        break
            if self._cancelado:
                break
        code = self._proc.wait()
        if self._cancelado:
            raise CanceladoODM()
        if code != 0:
            pista = _diagnostico("\n".join(ultimas))
            raise RuntimeError(f"ODM terminó con error (código {code}). {pista}")
        progreso(1.0, "Terminado")
        r = ResultadosODM.buscar(self.carpeta_proyecto)
        if r.vacio():
            raise RuntimeError("ODM terminó pero no se encontraron resultados en " + str(self.carpeta_proyecto))
        return r

    def _ejecutar_nodeodm(self, progreso, log):
        from pyodm import Node
        from pyodm.types import TaskStatus
        nodo = Node(self.host, int(self.puerto), self.token or "")
        info = nodo.info()
        log(f"Conectado a NodeODM {info.version} en {self.host}:{self.puerto} — en cola: {info.task_queue_count}")
        archivos = [str(f) for f in self.fotos] + ([str(self.gcp)] if self.gcp else [])

        def subida(p):
            progreso(0.15 * p / 100, f"Subiendo fotos… {p:.0f} %")
        self._tarea = nodo.create_task(archivos, self.opciones, name=self.nombre, progress_callback=subida)
        log(f"Tarea creada: {self._tarea.uuid}")
        visto = 0
        while True:
            if self._cancelado:
                raise CanceladoODM()
            ti = self._tarea.info()
            try:
                salida = self._tarea.output(visto)
                for l in salida:
                    log(l)
                visto += len(salida)
            except Exception:
                pass
            progreso(0.15 + 0.8 * ti.progress / 100, f"Procesando en {self.host}… {ti.progress:.0f} %")
            if ti.status == TaskStatus.COMPLETED:
                break
            if ti.status in (TaskStatus.FAILED, TaskStatus.CANCELED):
                raise RuntimeError(f"La tarea terminó en estado {ti.status.name}: {ti.last_error or ''}")
            time.sleep(3)
        progreso(0.96, "Descargando resultados…")
        self.carpeta_proyecto.mkdir(parents=True, exist_ok=True)
        self._tarea.download_assets(str(self.carpeta_proyecto))
        progreso(1.0, "Terminado")
        return ResultadosODM.buscar(self.carpeta_proyecto)


def _diagnostico(texto: str) -> str:
    t = texto.lower()
    if "memory" in t or "memoria" in t or "killed" in t or "bad_alloc" in t:
        return "Parece falta de memoria RAM: prueba la calidad Rápida, menos fotos o un PC con más RAM."
    if "not enough" in t and "image" in t or "reconstruction" in t and "empty" in t:
        return "ODM no pudo alinear las fotos: revisa el traslape (≥70 %) y que tengan GPS."
    if "docker" in t and ("not found" in t or "cannot connect" in t):
        return "Docker no está corriendo: abre Docker Desktop."
    if "space" in t and "disk" in t:
        return "Falta espacio en disco."
    return "Revisa el registro para ver el detalle."
