"""Proyecto de obra: vuelos, ortofotos, grúas y resultados, con caché en disco.

Estructura en disco:
  <carpeta>/proyecto.json
  <carpeta>/cache/vuelos/<id>/{dsm,dtm,zmin,zsuelo}.tif, muestra.npz
  <carpeta>/cache/ortos/<id>.tif         (Cloud Optimized GeoTIFF en el SRC del proyecto)
  <carpeta>/cache/diferencias/<id>.tif
  <carpeta>/exportes/
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import uuid
from pathlib import Path

import numpy as np

from ..nube import Nube, calcular_hag
from ..raster import Rejilla

VERSION_PROYECTO = 1


def nuevo_id():
    return uuid.uuid4().hex[:8]


def crs_wkt(entrada):
    if not entrada:
        return None
    from pyproj import CRS
    s = str(entrada).strip()
    return CRS.from_user_input(int(s) if s.isdigit() else s).to_wkt()


def crs_info(wkt):
    if not wkt:
        return None
    from pyproj import CRS
    import warnings
    c = CRS.from_user_input(wkt)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        p4 = c.to_proj4()
    return {"nombre": c.name, "epsg": c.to_epsg(), "proj4": p4, "geografico": c.is_geographic}


def mismo_crs(a, b):
    if not a or not b:
        return True
    from pyproj import CRS
    return CRS.from_user_input(a) == CRS.from_user_input(b)


class Proyecto:
    def __init__(self, carpeta: Path):
        self.carpeta = Path(carpeta)
        self.lock = threading.RLock()
        self.meta = {"nombre": self.carpeta.name, "obra": "", "crs": None, "creado": dt.datetime.now().isoformat(),
                     "origen": None, "version": VERSION_PROYECTO}
        self.vuelos: dict[str, dict] = {}
        self.ortos: dict[str, dict] = {}
        self.gruas: list[dict] = []
        self.resultados: list[dict] = []
        self.diferencias: dict[str, dict] = {}
        self._nubes: dict[str, Nube] = {}
        self._rej: dict[tuple, Rejilla] = {}

    # ------------------------------------------------------------------ disco
    @property
    def cache(self):
        return self.carpeta / "cache"

    @property
    def exportes(self):
        p = self.carpeta / "exportes"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def dir_vuelo(self, vid):
        p = self.cache / "vuelos" / vid
        p.mkdir(parents=True, exist_ok=True)
        return p

    @classmethod
    def crear(cls, carpeta, nombre, obra="", crs=None):
        carpeta = Path(carpeta)
        carpeta.mkdir(parents=True, exist_ok=True)
        if (carpeta / "proyecto.json").exists():
            raise FileExistsError(f"Ya existe un proyecto en {carpeta}")
        p = cls(carpeta)
        p.meta.update(nombre=nombre, obra=obra, crs=crs_wkt(crs))
        p.guardar()
        return p

    @classmethod
    def abrir(cls, carpeta):
        carpeta = Path(carpeta)
        d = json.loads((carpeta / "proyecto.json").read_text(encoding="utf-8"))
        p = cls(carpeta)
        p.meta.update(d.get("meta", {}))
        p.vuelos = d.get("vuelos", {})
        p.ortos = d.get("ortos", {})
        p.gruas = d.get("gruas", [])
        p.resultados = d.get("resultados", [])
        p.diferencias = d.get("diferencias", {})
        return p

    def guardar(self):
        with self.lock:
            d = {"meta": self.meta, "vuelos": self.vuelos, "ortos": self.ortos, "gruas": self.gruas,
                 "resultados": self.resultados, "diferencias": self.diferencias}
            tmp = self.carpeta / "proyecto.json.tmp"
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1, default=_json), encoding="utf-8")
            os.replace(tmp, self.carpeta / "proyecto.json")

    def estado(self):
        with self.lock:
            return {
                "carpeta": str(self.carpeta), "meta": {k: v for k, v in self.meta.items() if k != "crs"},
                "crs": crs_info(self.meta.get("crs")),
                "vuelos": sorted(self.vuelos.values(), key=lambda v: (v.get("fecha") or "", v["nombre"])),
                "ortos": sorted(self.ortos.values(), key=lambda v: (v.get("fecha") or "", v["nombre"])),
                "gruas": self.gruas, "resultados": self.resultados,
                "diferencias": list(self.diferencias.values()),
            }

    def adoptar_crs(self, wkt):
        """El primer dato con SRC define el del proyecto si no se había fijado."""
        if wkt and not self.meta.get("crs"):
            self.meta["crs"] = wkt

    def fijar_origen(self, x, y, z):
        if not self.meta.get("origen"):
            self.meta["origen"] = [float(np.floor(x / 100) * 100), float(np.floor(y / 100) * 100),
                                   float(np.floor(z / 10) * 10)]

    # ------------------------------------------------------------------ vuelos
    def registrar_nube(self, nube: Nube, nombre, fecha, params, tipo="lidar"):
        vid = nuevo_id()
        d = self.dir_vuelo(vid)
        nube.dsm.guardar(d / "dsm.tif")
        nube.zmin.guardar(d / "zmin.tif")
        if nube.zmin_suelo is not None:
            nube.zmin_suelo.guardar(d / "zsuelo.tif")
        if nube.zman is not None:
            nube.zman.guardar(d / "zmanual.tif")
        self._guardar_muestra(vid, nube)
        x0, x1, y0, y1 = nube.dsm.extent
        v = {"id": vid, "nombre": nombre, "fecha": fecha, "tipo": tipo, "ruta_nube": nube.ruta,
             "n_total": nube.n_total, "n_muestra": nube.n, "res": nube.dsm.res, "extent": [x0, x1, y0, y1],
             "zmin": float(np.nanmin(nube.dsm.data)), "zmax": float(np.nanmax(nube.dsm.data)),
             "tiene_rgb": nube.rgb is not None, "trae_suelo": bool(nube.info.get("trae_suelo")),
             "ruido_quitado": nube.info.get("picos_quitados", 0), "tiene_dtm": False, "tiene_dsm": True,
             "params": params, "importado": dt.datetime.now().isoformat()}
        with self.lock:
            self.vuelos[vid] = v
            self._nubes[vid] = nube
            self.adoptar_crs(nube.crs)
            self.fijar_origen(x0, y0, v["zmin"])
            self.guardar()
        return v

    def actualizar_nube(self, vid, nube: Nube):
        """Reemplaza las rejillas y la muestra de un vuelo ya registrado (p. ej. tras clasificar a mano)."""
        d = self.dir_vuelo(vid)
        with self.lock:
            for k in [k for k in self._rej if k[0] == vid]:
                self._rej.pop(k)
            nube.dsm.guardar(d / "dsm.tif")
            nube.zmin.guardar(d / "zmin.tif")
            for tipo, r in (("zsuelo", nube.zmin_suelo), ("zmanual", nube.zman)):
                if r is not None:
                    r.guardar(d / f"{tipo}.tif")
                else:
                    (d / f"{tipo}.tif").unlink(missing_ok=True)
            self._guardar_muestra(vid, nube)
            self._nubes[vid] = nube
            v = self.vuelos[vid]
            v.update({"n_muestra": nube.n, "tiene_rgb": nube.rgb is not None,
                      "trae_suelo": bool(nube.info.get("trae_suelo")), "ruido_quitado": nube.info.get("picos_quitados", 0)})
            self.guardar()

    def _guardar_muestra(self, vid, nube: Nube):
        d = self.dir_vuelo(vid)
        np.savez(d / "muestra.npz", x=nube.x, y=nube.y, z=nube.z,
                 rgb=nube.rgb if nube.rgb is not None else np.zeros((0, 3), np.uint8),
                 clase=nube.clase, intensidad=nube.intensidad if nube.intensidad is not None else np.zeros(0, np.uint16),
                 hag=nube.hag if nube.hag is not None else np.zeros(0, np.float32), conteo=nube.conteo,
                 info=json.dumps(nube.info), ruta=nube.ruta, n_total=nube.n_total, crs=nube.crs or "")

    def registrar_raster(self, rej: Rejilla, tipo, nombre, fecha, vid=None, origen="raster"):
        """Agrega un DSM o DTM (GeoTIFF) a un vuelo existente o crea uno nuevo."""
        with self.lock:
            if vid is None or vid not in self.vuelos:
                vid = nuevo_id()
                x0, x1, y0, y1 = rej.extent
                self.vuelos[vid] = {"id": vid, "nombre": nombre, "fecha": fecha, "tipo": origen, "ruta_nube": None,
                                    "n_total": 0, "n_muestra": 0, "res": rej.res, "extent": [x0, x1, y0, y1],
                                    "zmin": float(np.nanmin(rej.data)), "zmax": float(np.nanmax(rej.data)),
                                    "tiene_rgb": False, "trae_suelo": False, "tiene_dtm": False, "tiene_dsm": False,
                                    "params": {}, "importado": dt.datetime.now().isoformat()}
            rej.guardar(self.dir_vuelo(vid) / f"{tipo}.tif")
            self.vuelos[vid][f"tiene_{tipo}"] = True
            self._rej[(vid, tipo)] = rej
            self.adoptar_crs(rej.crs)
            x0, x1, y0, y1 = rej.extent
            self.fijar_origen(x0, y0, float(np.nanmin(rej.data)))
            self.guardar()
        return self.vuelos[vid]

    def rejilla(self, vid, tipo) -> Rejilla | None:
        """tipo: dsm | dtm | zmin | zsuelo"""
        k = (vid, tipo)
        if k in self._rej:
            return self._rej[k]
        n = self._nubes.get(vid)
        if n is not None:
            r = {"dsm": n.dsm, "dtm": n.dtm, "zmin": n.zmin, "zsuelo": n.zmin_suelo, "zmanual": n.zman}.get(tipo)
            if r is not None:
                return r
        f = self.cache / "vuelos" / vid / f"{tipo}.tif"
        if not f.exists():
            return None
        r = Rejilla.abrir(f, tipo.upper())
        r.nombre = tipo.upper()
        self._rej[k] = r
        return r

    def nube(self, vid) -> Nube | None:
        if vid in self._nubes:
            return self._nubes[vid]
        f = self.cache / "vuelos" / vid / "muestra.npz"
        if not f.exists():
            return None
        z = np.load(f, allow_pickle=False)
        dsm, zmin = self.rejilla(vid, "dsm"), self.rejilla(vid, "zmin")
        rgb = z["rgb"] if len(z["rgb"]) else None
        n = Nube(ruta=str(z["ruta"]), crs=str(z["crs"]) or None, n_total=int(z["n_total"]), x=z["x"], y=z["y"],
                 z=z["z"], rgb=rgb, clase=z["clase"], intensidad=z["intensidad"] if len(z["intensidad"]) else None,
                 dsm=dsm, zmin=zmin, zmin_suelo=self.rejilla(vid, "zsuelo"), conteo=z["conteo"],
                 info=json.loads(str(z["info"])))
        n.dtm = self.rejilla(vid, "dtm")
        if len(z["hag"]):
            n.hag = z["hag"]
        elif n.dtm is not None:
            calcular_hag(n)
        self._nubes[vid] = n
        return n

    def fijar_dtm(self, vid, dtm: Rejilla):
        with self.lock:
            dtm.guardar(self.dir_vuelo(vid) / "dtm.tif")
            self._rej[(vid, "dtm")] = dtm
            n = self._nubes.get(vid)
            if n is not None:
                n.dtm = dtm
                calcular_hag(n)
                self._guardar_muestra(vid, n)
            self.vuelos[vid]["tiene_dtm"] = True
            self.guardar()

    def quitar_dtm(self, vid):
        """El vuelo vuelve a quedar sin terreno calculado."""
        with self.lock:
            (self.dir_vuelo(vid) / "dtm.tif").unlink(missing_ok=True)
            self._rej.pop((vid, "dtm"), None)
            n = self._nubes.get(vid)
            if n is not None:
                n.dtm = None; n.hag = None
                self._guardar_muestra(vid, n)
            self.vuelos[vid]["tiene_dtm"] = False
            self.guardar()

    def trasladar_vuelo(self, vid, dx, dy, dz):
        """Mueve todo el vuelo (rejillas, muestra, medidas y etiquetas) dx, dy, dz metros.
        Las rejillas se trasladan tal cual (sin remuestrear): no se pierde nada."""
        d = self.dir_vuelo(vid)
        with self.lock:
            for k in [k for k in self._rej if k[0] == vid]:
                self._rej.pop(k)
            self._nubes.pop(vid, None)
            for f in d.rglob("*.tif"):
                r = Rejilla.abrir(f, f.stem.upper())
                r.x0 += dx; r.y0 += dy
                r.data = (r.data.astype(np.float64) + dz).astype(r.data.dtype)
                r.guardar(f)
            m = d / "muestra.npz"
            if m.exists():
                z = dict(np.load(m, allow_pickle=False))
                if len(z.get("x", [])):
                    z["x"] = z["x"] + dx; z["y"] = z["y"] + dy; z["z"] = (z["z"].astype(np.float64) + dz).astype(z["z"].dtype)
                np.savez(m, **z)
            v = self.vuelos[vid]
            if v.get("extent"):
                x0, x1, y0, y1 = v["extent"]; v["extent"] = [x0 + dx, x1 + dx, y0 + dy, y1 + dy]
            a = v.get("ajuste") or [0.0, 0.0, 0.0]
            v["ajuste"] = [a[0] + dx, a[1] + dy, a[2] + dz]
            mv = lambda q: [q[0] + dx, q[1] + dy] + ([None if q[2] is None else q[2] + dz] if len(q) > 2 else [])
            for r in self.resultados:
                if r.get("vuelo") != vid:
                    continue
                if r.get("geometria"):
                    r["geometria"] = [mv(q) for q in r["geometria"]]
                if isinstance(r.get("xyz"), list) and r["xyz"]:
                    r["xyz"] = [mv(q) for q in r["xyz"]] if isinstance(r["xyz"][0], list) else mv(r["xyz"])
            self.guardar()

    def quitar_vuelo(self, vid):
        import shutil
        with self.lock:
            self.vuelos.pop(vid, None)
            self._nubes.pop(vid, None)
            for k in [k for k in self._rej if k[0] == vid]:
                self._rej.pop(k)
            shutil.rmtree(self.cache / "vuelos" / vid, ignore_errors=True)
            self.guardar()

    def quitar_orto(self, oid):
        with self.lock:
            o = self.ortos.pop(oid, None)
            if o and o.get("cog"):
                try:
                    Path(o["cog"]).unlink()
                except Exception:
                    pass
            self.guardar()

    # ------------------------------------------------------------------ resultados
    def agregar_resultado(self, tipo, titulo, datos, geometria=None, vuelo=None, extra=None):
        r = {"id": nuevo_id(), "tipo": tipo, "titulo": titulo, "datos": datos, "geometria": geometria,
             "vuelo": vuelo, "fecha": dt.datetime.now().isoformat(timespec="seconds")}
        if extra:
            r.update(extra)
        with self.lock:
            self.resultados.append(r)
            self.guardar()
        return r


def _json(o):
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, Path):
        return str(o)
    raise TypeError(type(o))
