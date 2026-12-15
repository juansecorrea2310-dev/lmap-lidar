"""API del motor LMap LiDAR (FastAPI). La interfaz web consume estos endpoints."""
from __future__ import annotations
import math
import shutil

import datetime as dt
import hashlib
import io
import json
import os
import string
import sys
from pathlib import Path

import numpy as np
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .. import analisis as an
from ..nube import (alturas_objetos, exportar_las_clasificada, filtrar_terreno, leer_nube, partes_nube)
from ..raster import Rejilla
from . import render
from .proyecto import Proyecto, crs_wkt, mismo_crs, nuevo_id
from .trabajos import Gestor

WEB = Path(__file__).resolve().parent.parent / "web"
BASE = Path(os.environ.get("OBRALIDAR_PROYECTOS", Path.home() / "LMap_LiDAR" / "Proyectos"))

app = FastAPI(title="LMap LiDAR", version="2.0")
app.add_middleware(GZipMiddleware, minimum_size=2000)
gestor = Gestor()
ESTADO = {"proyecto": None}
_png_cache: dict[str, bytes] = {}


def P() -> Proyecto:
    p = ESTADO["proyecto"]
    if p is None:
        raise HTTPException(409, "No hay una obra abierta")
    return p


def _vuelo(vid):
    p = P()
    if vid not in p.vuelos:
        raise HTTPException(404, "Vuelo no encontrado")
    return p.vuelos[vid]


def _rej(vid, tipo, obligatorio=True):
    r = P().rejilla(vid, tipo)
    if r is None and obligatorio:
        raise HTTPException(400, f"El vuelo no tiene {tipo.upper()}" + (" (calcula el terreno primero)" if tipo == "dtm" else ""))
    return r


def _fecha_archivo(ruta):
    try:
        return dt.date.fromtimestamp(Path(ruta).stat().st_mtime).isoformat()
    except Exception:
        return dt.date.today().isoformat()


# =========================================================================== obras
@app.get("/api/proyectos")
def proyectos():
    BASE.mkdir(parents=True, exist_ok=True)
    out = []
    recientes = _recientes()
    vistos = set()
    for c in list(recientes) + sorted(BASE.iterdir()):
        c = Path(c)
        if str(c) in vistos or not (c / "proyecto.json").exists():
            continue
        vistos.add(str(c))
        try:
            d = json.loads((c / "proyecto.json").read_text(encoding="utf-8"))
            m = d.get("meta", {})
            out.append({"carpeta": str(c), "nombre": m.get("nombre", c.name), "obra": m.get("obra", ""),
                        "vuelos": len(d.get("vuelos", {})), "ortos": len(d.get("ortos", {})),
                        "modificado": dt.datetime.fromtimestamp((c / "proyecto.json").stat().st_mtime).isoformat(timespec="minutes")})
        except Exception:
            continue
    out.sort(key=lambda x: x["modificado"], reverse=True)
    return {"base": str(BASE), "proyectos": out, "abierto": str(ESTADO["proyecto"].carpeta) if ESTADO["proyecto"] else None}


def _recientes():
    f = BASE.parent / "recientes.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return []


def _anotar_reciente(carpeta):
    f = BASE.parent / "recientes.json"
    r = [c for c in _recientes() if c != str(carpeta)]
    r.insert(0, str(carpeta))
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(r[:30]), encoding="utf-8")


@app.post("/api/proyectos")
def crear_proyecto(nombre: str = Body(...), obra: str = Body(""), epsg: str = Body(""), carpeta: str = Body("")):
    nombre = nombre.strip() or "Obra"
    seguro = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in nombre).strip()
    c = Path(carpeta) if carpeta else BASE / seguro
    try:
        p = Proyecto.crear(c, nombre, obra, epsg or None)
    except FileExistsError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"No se pudo crear: {e}")
    ESTADO["proyecto"] = p
    _anotar_reciente(c)
    return p.estado()


@app.post("/api/proyectos/abrir")
def abrir_proyecto(carpeta: str = Body(..., embed=True)):
    c = Path(carpeta)
    if not (c / "proyecto.json").exists():
        raise HTTPException(404, "Esa carpeta no contiene una obra de LMap LiDAR")
    ESTADO["proyecto"] = Proyecto.abrir(c)
    _png_cache.clear()
    _anotar_reciente(c)
    return ESTADO["proyecto"].estado()


@app.post("/api/proyectos/cerrar")
def cerrar_proyecto():
    ESTADO["proyecto"] = None
    _png_cache.clear()
    return {"ok": True}


@app.get("/api/proyecto")
def estado_proyecto():
    return P().estado()


@app.patch("/api/proyecto")
def editar_proyecto(nombre: str | None = Body(None), obra: str | None = Body(None), epsg: str | None = Body(None)):
    p = P()
    with p.lock:
        if nombre is not None:
            p.meta["nombre"] = nombre
        if obra is not None:
            p.meta["obra"] = obra
        if epsg:
            try:
                p.meta["crs"] = crs_wkt(epsg)
            except Exception as e:
                raise HTTPException(400, f"Sistema de coordenadas no válido: {e}")
        p.guardar()
    return p.estado()


# =========================================================================== explorador de archivos (del PC del motor)
EXT = {"nube": {".las", ".laz"}, "raster": {".tif", ".tiff"}, "csv": {".csv"}, "gcp": {".txt"}, "todo": None,
       "video": {".mp4", ".mov", ".m4v", ".avi", ".mkv"},
       "carpeta": set()}


@app.get("/api/explorar")
def explorar(ruta: str = "", tipo: str = "todo"):
    if not ruta:
        if sys.platform == "win32":
            unidades = [f"{l}:\\" for l in string.ascii_uppercase if Path(f"{l}:\\").exists()]
            return {"ruta": "", "padre": None, "carpetas": unidades, "archivos": [],
                    "accesos": _accesos()}
        ruta = str(Path.home())
    p = Path(ruta)
    if not p.exists():
        raise HTTPException(404, "La carpeta no existe")
    if p.is_file():
        p = p.parent
    carpetas, archivos = [], []
    ext = EXT.get(tipo)
    try:
        for e in sorted(p.iterdir(), key=lambda e: e.name.lower()):
            if e.name.startswith((".", "$")):
                continue
            try:
                if e.is_dir():
                    carpetas.append(e.name)
                elif ext is None or e.suffix.lower() in ext:
                    archivos.append({"nombre": e.name, "tam": e.stat().st_size,
                                     "fecha": dt.datetime.fromtimestamp(e.stat().st_mtime).isoformat(timespec="minutes")})
            except OSError:
                continue
    except PermissionError:
        raise HTTPException(403, "Sin permiso para leer esa carpeta")
    padre = str(p.parent) if p.parent != p else ("" if sys.platform == "win32" else None)
    return {"ruta": str(p), "padre": padre, "carpetas": carpetas, "archivos": archivos, "accesos": _accesos()}


def _accesos():
    h = Path.home()
    out = [{"nombre": "Inicio", "ruta": str(h)}]
    for n in ("Desktop", "Escritorio", "Documents", "Documentos", "Downloads", "Descargas"):
        if (h / n).exists():
            out.append({"nombre": n, "ruta": str(h / n)})
    out.append({"nombre": "Obras", "ruta": str(BASE)})
    return out


# =========================================================================== importar datos
@app.post("/api/vuelos/importar")
def importar_vuelo(ruta: str = Body(""), rutas: list = Body(None), nombre: str = Body(""), fecha: str = Body(""),
                   res: float = Body(0.5), max_puntos: int = Body(4_000_000), terreno: bool = Body(True),
                   epsg: str = Body("")):
    """Importa un LAS/LAZ, o varios como UN solo vuelo (un levantamiento entregado en partes)."""
    p = P()
    lista = [str(r) for r in (rutas or [])] or [ruta]
    faltan = [r for r in lista if not r or not Path(r).exists()]
    if faltan:
        raise HTTPException(404, f"No existe el archivo: {faltan[0]}")
    ruta = lista if len(lista) > 1 else lista[0]
    nombre = nombre or (Path(lista[0]).stem + (f" (+{len(lista) - 1})" if len(lista) > 1 else ""))
    fecha = fecha or _fecha_archivo(lista[0])
    crs_manual = crs_wkt(epsg) if epsg else None

    def tarea(progreso, cancelar, log, mapa):
        n = leer_nube(ruta, res, max_puntos, mapa=mapa, progreso=lambda f, m: progreso(f * (0.75 if terreno else 1), m),
                      cancelar=cancelar, crs_manual=crs_manual)
        if n.crs is None and p.meta.get("crs"):
            n.crs = p.meta["crs"]
            for r in (n.dsm, n.zmin, n.zmin_suelo):
                if r is not None:
                    r.crs = n.crs
            log("La nube no trae sistema de coordenadas: se asume el de la obra.")
        if n.crs and p.meta.get("crs") and not mismo_crs(n.crs, p.meta["crs"]):
            log("ATENCIÓN: la nube está en un sistema de coordenadas distinto al de la obra.")
        v = p.registrar_nube(n, nombre, fecha, {"res": res, "max_puntos": max_puntos})
        log(f"{nombre}: {n.n_total:,} puntos, {n.info.get('picos_quitados', 0)} ecos aislados quitados")
        if terreno:
            _calcular_terreno(p, v["id"], {}, lambda f, m: progreso(0.75 + 0.25 * f, m))
        return {"vuelo": v["id"]}
    t = gestor.lanzar(f"Importar {Path(lista[0]).name}" + (f" y {len(lista) - 1} más (un solo vuelo)" if len(lista) > 1 else ""),
                      tarea, "importar")
    return t.a_dict()


def _guardar_terreno_previo(p, vid, motivo):
    """Antes de reemplazar el terreno guarda el actual (o que no había) para poder volver atrás."""
    import shutil
    d = p.dir_vuelo(vid) / "terrenos"; d.mkdir(exist_ok=True)
    v = p.vuelos[vid]
    hist = list(v.get("terrenos_prev") or [])
    act = p.dir_vuelo(vid) / "dtm.tif"
    nombre = f"{dt.datetime.now().strftime('%Y%m%d%H%M%S%f')}.tif"
    if act.exists():
        shutil.copy2(act, d / nombre)
    hist.append({"archivo": nombre if act.exists() else None, "motivo": motivo,
                 "fecha": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                 "params": (v.get("params") or {}).get("terreno"), "ediciones": len(v.get("ediciones_dtm") or [])})
    while len(hist) > 10:
        viejo = hist.pop(0)
        if viejo.get("archivo"):
            (d / viejo["archivo"]).unlink(missing_ok=True)
    with p.lock:
        v["terrenos_prev"] = hist; p.guardar()


@app.post("/api/vuelos/{vid}/terreno/revertir")
def revertir_terreno(vid: str):
    """Vuelve al terreno que había antes del último cálculo (o a ninguno)."""
    p = P(); v = _vuelo(vid)
    hist = list(v.get("terrenos_prev") or [])
    if not hist:
        raise HTTPException(400, "No hay un terreno anterior al que volver")
    ult = hist.pop()
    d = p.dir_vuelo(vid) / "terrenos"
    if ult.get("archivo") and (d / ult["archivo"]).exists():
        p.nube(vid)
        p.fijar_dtm(vid, Rejilla.abrir(d / ult["archivo"], "DTM"))
        (d / ult["archivo"]).unlink(missing_ok=True)
    else:
        p.quitar_dtm(vid)
    _borrar_ediciones(p, vid)
    with p.lock:
        v["terrenos_prev"] = hist
        if ult.get("params") is not None:
            v.setdefault("params", {})["terreno"] = ult["params"]
        p.guardar()
    _png_cache.clear()
    return {"tiene_dtm": v.get("tiene_dtm", False), "quedan": len(hist)}


@app.post("/api/vuelos/{vid}/ajustar")
def ajustar_vuelo(vid: str, dx: float = Body(0.0), dy: float = Body(0.0), dz: float = Body(0.0)):
    """Traslada toda la nube (y su terreno, medidas y etiquetas) a coordenadas o cota conocidas."""
    p = P(); _vuelo(vid)
    if max(abs(dx), abs(dy)) > 50_000 or abs(dz) > 5_000:
        raise HTTPException(400, "El ajuste es demasiado grande: revisa las coordenadas")
    if not (dx or dy or dz):
        raise HTTPException(400, "No hay nada que ajustar")
    p.trasladar_vuelo(vid, float(dx), float(dy), float(dz))
    _png_cache.clear()
    return {"ajuste": p.vuelos[vid]["ajuste"]}


@app.get("/api/exportar/etiquetas")
def exportar_etiquetas(formato: str = "csv", vuelo: str = ""):
    """Etiquetas guardadas: csv (PNEZD para Civil 3D), txt (P N E Z con espacios) o dxf (puntos + texto)."""
    from .. import civil
    p = P()
    et = [r for r in p.resultados if r["tipo"] == "etiqueta" and (not vuelo or r.get("vuelo") in (vuelo, None))]
    if not et:
        raise HTTPException(400, "No hay etiquetas guardadas")
    pts = [{"nombre": r.get("descripcion") or f"P{r.get('numero', i + 1)}", "xyz": r["xyz"]} for i, r in enumerate(et)]
    nom = _seguro(p.vuelos[vuelo]["nombre"]) if vuelo in p.vuelos else "obra"
    if formato == "dxf":
        ruta = p.exportes / f"{nom}_etiquetas.dxf"
        civil.dxf_polilineas(ruta, [], pts)
    elif formato == "txt":
        ruta = p.exportes / f"{nom}_etiquetas.txt"
        with open(ruta, "w", encoding="utf-8") as fh:
            fh.write("PUNTO\tNORTE\tESTE\tCOTA\n")
            for q in pts:
                x, y, z = q["xyz"]
                fh.write(f"{q['nombre']}\t{y:.3f}\t{x:.3f}\t{'' if z is None else f'{z:.3f}'}\n")
    else:
        ruta = p.exportes / f"{nom}_etiquetas_PNEZD.csv"
        civil.csv_pnezd(ruta, [], pts)
    return _descarga(ruta)


@app.delete("/api/etiquetas")
def borrar_etiquetas(vuelo: str = ""):
    p = P()
    with p.lock:
        antes = len(p.resultados)
        p.resultados[:] = [r for r in p.resultados if not (r["tipo"] == "etiqueta" and (not vuelo or r.get("vuelo") in (vuelo, None)))]
        p.guardar()
    return {"borradas": antes - len(p.resultados)}


def _calcular_terreno(p: Proyecto, vid, params, progreso=None):
    zmin = p.rejilla(vid, "zmin")
    if zmin is None:
        raise HTTPException(400, "Este vuelo no tiene nube de puntos; importa su DTM como raster")
    usar = params.get("usar_clase_las", True)
    kw = {k: params[k] for k in ("ventana_max_m", "pendiente", "dh0") if k in params}
    dtm, _ = filtrar_terreno(zmin, suelo_las=p.rejilla(vid, "zsuelo") if usar else None, progreso=progreso,
                             manual=p.rejilla(vid, "zmanual"),
                             cubierto=np.isfinite(p.rejilla(vid, "dsm").data) if p.rejilla(vid, "dsm") is not None else None, **kw)
    dtm.nombre = "DTM"
    p.nube(vid)  # asegura la muestra en memoria para calcular alturas
    _guardar_terreno_previo(p, vid, "Calcular terreno")
    p.fijar_dtm(vid, dtm)
    _borrar_ediciones(p, vid)   # un terreno recalculado parte de cero
    with p.lock:
        p.vuelos[vid]["params"]["terreno"] = params
        p.guardar()
    _png_cache.clear()
    return {"vuelo": vid}


def _sels_con_desfase(v):
    """Selecciones a mano con el desfase de la nube trasladada después de hacerlas."""
    a = v.get("ajuste") or [0.0, 0.0, 0.0]
    out = []
    for s in v.get("clasif_manual") or []:
        b = s.get("ajuste") or [0.0, 0.0, 0.0]
        d = [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
        out.append({**s, "desfase": d if any(d) else None})
    return out


# ---------------------------------------------------------------- clasificación a mano (lazo en el 3D)
@app.post("/api/vuelo/{vid}/seleccion")
def agregar_seleccion(vid: str, s: dict = Body(...)):
    """Guarda una selección hecha en el 3D: {accion: suelo|objeto|ruido, mvp: [16], poly: [[x,y]...]}."""
    from ..nube import CLASE_MANUAL, clases_manuales
    p = P(); v = _vuelo(vid)
    if s.get("accion") not in CLASE_MANUAL or len(s.get("mvp") or []) != 16 or len(s.get("poly") or []) < 3:
        raise HTTPException(400, "Selección no válida")
    sel = {"accion": s["accion"], "mvp": [float(a) for a in s["mvp"]], "poly": [[float(a), float(b)] for a, b in s["poly"]],
           "aplicada": False, "ajuste": list(v.get("ajuste") or [0.0, 0.0, 0.0])}
    n = p.nube(vid)
    cuantos = 0
    if n is not None and n.n:
        cuantos = int((clases_manuales(n.x, n.y, n.z, [sel], p.meta["origen"]) >= 0).sum())
        if n.n_total > n.n:
            cuantos = int(round(cuantos * n.n_total / n.n))
    with p.lock:
        v.setdefault("clasif_manual", []).append(sel); p.guardar()
    return {"puntos_aprox": cuantos, "selecciones": len(v["clasif_manual"]),
            "pendientes": sum(1 for x in v["clasif_manual"] if not x.get("aplicada"))}


@app.post("/api/vuelo/{vid}/seleccion/quitar")
def quitar_seleccion(vid: str, todas: bool = Body(False, embed=True)):
    """Deshace la última selección (o todas las que aún no se han aplicado; con todas=True, todas)."""
    p = P(); v = _vuelo(vid)
    lista = v.get("clasif_manual") or []
    if not lista:
        raise HTTPException(400, "No hay selecciones")
    aplicada = lista[-1].get("aplicada") if not todas else any(x.get("aplicada") for x in lista)
    with p.lock:
        v["clasif_manual"] = [] if todas else lista[:-1]; p.guardar()
    return {"selecciones": len(v["clasif_manual"]), "hay_que_recalcular": bool(aplicada)}


@app.post("/api/vuelo/{vid}/reclasificar")
def reclasificar(vid: str):
    """Vuelve a leer la nube completa aplicando la clasificación a mano y recalcula el terreno."""
    p = P(); v = _vuelo(vid)
    if not v.get("ruta_nube"):
        raise HTTPException(400, "Este vuelo no tiene nube de puntos")
    falta = [r for r in partes_nube(v["ruta_nube"]) if not Path(r).exists()]
    if falta:
        raise HTTPException(400, f"No se encuentra el archivo original de la nube: {falta[0]}")
    sels = _sels_con_desfase(v)

    def tarea(progreso, cancelar, log, mapa):
        n_ant = p.nube(vid)
        res = v.get("res") or (v.get("params") or {}).get("res", 0.5)
        maxp = int((v.get("params") or {}).get("max_puntos") or max(v.get("n_muestra") or 0, 1_000_000))
        n = leer_nube(v["ruta_nube"], res, maxp, mapa=mapa, progreso=lambda f, m: progreso(0.75 * f, m), cancelar=cancelar,
                      crs_manual=(n_ant.crs if n_ant else None) or p.meta.get("crs"),
                      selecciones=sels, origen=p.meta["origen"], desplazar=v.get("ajuste"))
        p.actualizar_nube(vid, n)
        log(f"Clasificación a mano: {len(sels)} selecciones aplicadas a {n.n_total:,} puntos")
        _calcular_terreno(p, vid, (v.get("params") or {}).get("terreno") or {}, lambda f, m: progreso(0.75 + 0.25 * f, m))
        with p.lock:
            for s in v.get("clasif_manual") or []:
                s["aplicada"] = True
            p.guardar()
        return {"vuelo": vid}
    return gestor.lanzar(f"Clasificar a mano · {v['nombre']} ({len(sels)} selecciones)", tarea).a_dict()


# ---------------------------------------------------------------- edición del terreno
NOMBRES_EDICION = {"suavizar": "Suavizar", "aplanar": "Aplanar", "rellenar": "Quitar montículo / rellenar",
                   "desplazar": "Subir / bajar"}


def _dir_ed(p, vid):
    d = p.dir_vuelo(vid) / "ediciones"
    d.mkdir(exist_ok=True)
    return d


def _borrar_ediciones(p, vid):
    import shutil
    shutil.rmtree(p.dir_vuelo(vid) / "ediciones", ignore_errors=True)
    with p.lock:
        p.vuelos[vid].pop("ediciones_dtm", None)
        p.guardar()


@app.post("/api/vuelos/{vid}/editar_terreno")
def editar_terreno(vid: str, cfg: dict = Body(...)):
    """Edita el DTM. Guarda una copia antes de cada cambio (para deshacer) y el original la primera vez."""
    import shutil
    from ..edicion import editar
    p = P(); _vuelo(vid)
    accion = cfg.get("accion")
    if accion in ("deshacer", "original"):
        d = _dir_ed(p, vid)
        lista = p.vuelos[vid].get("ediciones_dtm") or []
        if not lista:
            raise HTTPException(400, "No hay cambios para deshacer")
        if accion == "original":
            f = d / "original.tif"; lista = []
        else:
            f = d / f"{len(lista) - 1:03d}.tif"; lista = lista[:-1]
        r = Rejilla.abrir(str(f), "DTM")
        p.fijar_dtm(vid, r)
        if accion == "original":
            _borrar_ediciones(p, vid)
        else:
            f.unlink(missing_ok=True)
            with p.lock:
                p.vuelos[vid]["ediciones_dtm"] = lista; p.guardar()
        _png_cache.clear()
        return {"ediciones": lista}
    r = p.rejilla(vid, "dtm")
    if r is None:
        raise HTTPException(400, "Este vuelo aún no tiene terreno (DTM). Calcúlalo primero.")
    try:
        nuevo, res = editar(r, accion, coords=cfg.get("coords"), nivel=float(cfg.get("nivel") or 2),
                            cota=None if cfg.get("cota") in (None, "") else float(cfg["cota"]),
                            delta=float(cfg.get("delta") or 0), transicion=float(cfg.get("transicion") or 0))
    except ValueError as e:
        raise HTTPException(400, str(e))
    d = _dir_ed(p, vid)
    lista = list(p.vuelos[vid].get("ediciones_dtm") or [])
    actual = p.dir_vuelo(vid) / "dtm.tif"
    if not (d / "original.tif").exists():
        r.guardar(d / "original.tif")
    r.guardar(d / f"{len(lista):03d}.tif")
    p.nube(vid) if p.vuelos[vid].get("n_total") else None
    p.fijar_dtm(vid, Rejilla(nuevo, r.x0, r.y0, r.res, r.crs, "DTM"))
    texto = NOMBRES_EDICION.get(accion, accion) + (" (todo el terreno)" if not cfg.get("coords") else "")
    lista.append({"texto": texto, **res, "fecha": dt.datetime.now().strftime("%Y-%m-%d %H:%M")})
    with p.lock:
        p.vuelos[vid]["ediciones_dtm"] = lista; p.guardar()
    _png_cache.clear()
    return {"ediciones": lista, "resumen": res}


@app.post("/api/vuelos/{vid}/terreno")
def terreno(vid: str, params: dict = Body({})):
    p = P(); _vuelo(vid)
    t = gestor.lanzar(f"Terreno · {p.vuelos[vid]['nombre']}", lambda progreso: _calcular_terreno(p, vid, params, progreso))
    return t.a_dict()


@app.post("/api/rasters/importar")
def importar_raster(ruta: str = Body(...), tipo: str = Body("dsm"), vuelo: str = Body(""), nombre: str = Body(""),
                    fecha: str = Body("")):
    p = P()
    if tipo not in ("dsm", "dtm"):
        raise HTTPException(400, "tipo debe ser dsm o dtm")

    def tarea(progreso):
        progreso(0.2, "Leyendo GeoTIFF…")
        r = Rejilla.abrir(ruta, tipo.upper())
        if p.meta.get("crs") and r.crs and not mismo_crs(r.crs, p.meta["crs"]):
            progreso(0.5, "Reproyectando al sistema de la obra…")
            r = _reproyectar_rej(r, p.meta["crs"])
        v = p.registrar_raster(r, tipo, nombre or Path(ruta).stem, fecha or _fecha_archivo(ruta), vuelo or None)
        _png_cache.clear()
        return {"vuelo": v["id"]}
    return gestor.lanzar(f"Importar {tipo.upper()} {Path(ruta).name}", tarea, "importar").a_dict()


def _reproyectar_rej(r: Rejilla, crs):
    from rasterio.warp import calculate_default_transform, reproject, Resampling
    x0, x1, y0, y1 = r.extent
    t, w, h = calculate_default_transform(r.crs, crs, r.nc, r.nf, left=x0, bottom=y0, right=x1, top=y1,
                                          resolution=r.res)
    dst = np.full((h, w), np.nan, np.float32)
    reproject(r.data, dst, src_transform=r.transform(), src_crs=r.crs, dst_transform=t, dst_crs=crs,
              src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.bilinear)
    return Rejilla(dst, t.c, t.f, t.a, crs, r.nombre)


@app.post("/api/ortos/importar")
def importar_orto(ruta: str = Body(...), nombre: str = Body(""), fecha: str = Body("")):
    p = P()
    if not Path(ruta).exists():
        raise HTTPException(404, "No existe el archivo")
    oid = nuevo_id()

    def tarea(progreso):
        import rasterio
        with rasterio.open(ruta) as s:
            crs_o = s.crs.to_wkt() if s.crs else None
        p.adoptar_crs(crs_o)
        info = render.crear_cog(ruta, p.cache / "ortos" / f"{oid}.tif", p.meta.get("crs"), progreso)
        o = {"id": oid, "nombre": nombre or Path(ruta).stem, "fecha": fecha or _fecha_archivo(ruta), "ruta": ruta, **info}
        o.pop("crs_original", None); o.pop("crs", None)
        o["teselas"] = render.rejilla_teselas(o)
        with p.lock:
            p.ortos[oid] = o
            x0, x1, y0, y1 = o["extent"]
            p.fijar_origen(x0, y0, 0)
            p.guardar()
        return {"orto": oid}
    return gestor.lanzar(f"Ortofoto {Path(ruta).name}", tarea, "importar").a_dict()


@app.patch("/api/vuelos/{vid}")
def editar_vuelo(vid: str, datos: dict = Body(...)):
    p = P(); v = _vuelo(vid)
    with p.lock:
        for k in ("nombre", "fecha"):
            if k in datos:
                v[k] = datos[k]
        p.guardar()
    return v


@app.delete("/api/vuelos/{vid}")
def borrar_vuelo(vid: str):
    P().quitar_vuelo(vid); _png_cache.clear()
    return {"ok": True}


@app.patch("/api/ortos/{oid}")
def editar_orto(oid: str, datos: dict = Body(...)):
    p = P()
    o = p.ortos.get(oid)
    if o is None:
        raise HTTPException(404, "No existe")
    with p.lock:
        for k in ("nombre", "fecha"):
            if k in datos:
                o[k] = datos[k]
        p.guardar()
    return o


@app.delete("/api/ortos/{oid}")
def borrar_orto(oid: str):
    P().quitar_orto(oid)
    return {"ok": True}


# =========================================================================== mapa
@app.get("/api/capa")
def capa(modo: str, vuelo: str = "", dif: str = ""):
    p = P()
    if modo not in render.MODOS:
        raise HTTPException(400, "modo desconocido")
    if modo == "diferencia":
        if dif not in p.diferencias:
            raise HTTPException(404, "Comparación no encontrada")
        clave = f"dif-{dif}"
    else:
        _vuelo(vuelo)
        clave = f"{modo}-{vuelo}"
    if clave not in _png_cache:
        if modo == "diferencia":
            r = Rejilla.abrir(p.diferencias[dif]["ruta"], "Diferencia")
            png, ext, ley = render.capa(modo, None, None, r)
        else:
            dsm = _rej(vuelo, "dsm", modo in ("cota_dsm", "objetos"))
            dtm = _rej(vuelo, "dtm", modo in ("cota_dtm", "objetos", "pendiente"))
            png, ext, ley = render.capa(modo, dsm, dtm)
        _png_cache[clave] = png
        _png_cache[clave + ":meta"] = json.dumps({"extent": ext, "leyenda": ley}).encode()
    meta = json.loads(_png_cache[clave + ":meta"])
    h = hashlib.md5(_png_cache[clave]).hexdigest()[:8]
    return {"url": f"/api/capa.png?k={clave}&h={h}", **meta}


@app.get("/api/capa.png")
def capa_png(k: str):
    if k not in _png_cache:
        raise HTTPException(404, "Capa expirada; recarga")
    return Response(_png_cache[k], media_type="image/png", headers={"Cache-Control": "max-age=3600"})


@app.get("/api/orto/{oid}/tesela/{z}/{x}/{y}.webp")
def tesela(oid: str, z: int, x: int, y: int):
    o = P().ortos.get(oid)
    if not o:
        raise HTTPException(404)
    est = tuple(o["estirar"]) if o.get("estirar") else None
    b = render.tesela(o["cog"], z, x, y, est)
    if b is None:
        return Response(status_code=204)
    return Response(b, media_type="image/webp", headers={"Cache-Control": "max-age=86400"})


@app.get("/api/orto/{oid}/imagen.webp")
def imagen_orto(oid: str, lado: int = 4096):
    o = P().ortos.get(oid)
    if not o:
        raise HTTPException(404)
    return Response(render.imagen_orto(o["cog"], min(lado, 8192)), media_type="image/webp",
                    headers={"Cache-Control": "max-age=86400"})


@app.get("/api/consulta")
def consulta(x: float, y: float, vuelo: str = ""):
    p = P()
    out = {}
    vids = [vuelo] if vuelo else list(p.vuelos)
    for vid in vids:
        for t in ("dsm", "dtm"):
            r = p.rejilla(vid, t)
            if r is not None:
                z = float(r.muestrear([x], [y], bilineal=True)[0])
                if np.isfinite(z):
                    out[t] = round(z, 3)
        if out:
            break
    if "dsm" in out and "dtm" in out:
        out["altura"] = round(out["dsm"] - out["dtm"], 3)
    return out


# =========================================================================== 3D
def _muestra_3d(vid, maximo):
    n = P().nube(vid)
    if n is None:
        raise HTTPException(400, "Este vuelo no tiene nube de puntos")
    sel = np.nonzero(n.clase != 7)[0]
    if len(sel) > maximo:
        sel = np.sort(np.random.default_rng(1).choice(sel, maximo, replace=False))
    return n, sel


@app.get("/api/vuelo/{vid}/nube.json")
def nube_meta(vid: str, maximo: int = 1_500_000):
    p = P(); _vuelo(vid)
    n, sel = _muestra_3d(vid, maximo)
    return {"n": int(len(sel)), "origen": p.meta["origen"], "rgb": n.rgb is not None, "hag": n.hag is not None,
            "intensidad": n.intensidad is not None, "zmin": float(np.min(n.z[sel])) if len(sel) else 0,
            "zmax": float(np.max(n.z[sel])) if len(sel) else 1, "n_total": n.n_total}


@app.get("/api/vuelo/{vid}/nube.bin")
def nube_bin(vid: str, maximo: int = 1_500_000):
    """Binario: xyz float32 (relativos al origen) | rgb uint8 | hag float32 | clase uint8 | intensidad uint8"""
    p = P(); _vuelo(vid)
    n, sel = _muestra_3d(vid, maximo)
    o = p.meta["origen"]
    xyz = np.empty((len(sel), 3), np.float32)
    xyz[:, 0] = n.x[sel] - o[0]; xyz[:, 1] = n.y[sel] - o[1]; xyz[:, 2] = n.z[sel] - o[2]
    rgb = n.rgb[sel] if n.rgb is not None else np.full((len(sel), 3), 180, np.uint8)
    hag = n.hag[sel].astype(np.float32) if n.hag is not None else np.zeros(len(sel), np.float32)
    if n.intensidad is not None:
        it = n.intensidad[sel].astype(np.float32)
        lo, hi = np.percentile(it, [2, 98]) if len(it) else (0, 1)
        inten = (np.clip((it - lo) / max(hi - lo, 1), 0, 1) * 255).astype(np.uint8)
    else:
        inten = np.zeros(len(sel), np.uint8)
    b = xyz.tobytes() + np.ascontiguousarray(rgb, np.uint8).tobytes() + np.nan_to_num(hag).tobytes() \
        + n.clase[sel].astype(np.uint8).tobytes() + inten.tobytes()
    return Response(b, media_type="application/octet-stream")


@app.get("/api/vuelo/{vid}/malla.json")
def malla(vid: str, tipo: str = "dtm", lado: int = 400, suave: float = 0.0):
    """Superficie decimada para el 3D: alturas relativas al origen (NaN = sin dato)."""
    p = P(); _vuelo(vid)
    r = p.rejilla(vid, tipo) or p.rejilla(vid, "dsm" if tipo == "dtm" else "dtm")
    if r is None:
        raise HTTPException(400, "Sin superficie")
    f = max(1, int(np.ceil(max(r.data.shape) / lado)))
    d = r.data[::f, ::f]
    if suave > 0:
        d = _suavizar(d, suave)
    o = p.meta["origen"]
    x0, x1, y0, y1 = r.extent
    z = np.where(np.isfinite(d), d - o[2], None)
    return {"filas": d.shape[0], "cols": d.shape[1], "x0": x0 - o[0] + r.res * f / 2, "y0": y1 - o[1] - r.res * f / 2,
            "paso": r.res * f, "z": [None if v is None else round(float(v), 2) for v in z.ravel()]}


def _suavizar(d, nivel):
    """Suaviza una rejilla con huecos (NaN) sin correr los bordes: promedio gaussiano normalizado,
    en float64 y relativo a la mediana (con cotas de ~2000 m el float32 pierde precisión)."""
    from scipy import ndimage
    ok = np.isfinite(d)
    if not ok.any():
        return d
    m = float(np.nanmedian(d))
    z = np.where(ok, d.astype(np.float64) - m, 0.0)
    s = 0.8 * float(nivel)
    a = ndimage.gaussian_filter(z, s); w = ndimage.gaussian_filter(ok.astype(np.float64), s)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = a / w + m
    return np.where(ok, out, np.nan)


@app.get("/api/vuelo/{vid}/quiebres.json")
def quiebres(vid: str, angulo: float = 12.0, suave: float = 0.0):
    """Bordes del terreno (crestas y pies de talud) para verlos en el 3D, relativos al origen."""
    from ..analisis import lineas_quiebre
    p = P(); _vuelo(vid)
    r = p.rejilla(vid, "dtm") or p.rejilla(vid, "dsm")
    if r is None:
        raise HTTPException(400, "Sin superficie")
    q = lineas_quiebre(r, angulo=angulo, suave=0.5 * suave)
    o = p.meta["origen"]
    rel = lambda L: [[round(x - o[0], 2), round(y - o[1], 2), round(z - o[2], 2)] for x, y, z in L if z == z]
    return {"cresta": rel(q["cresta"]), "pie": rel(q["pie"]), "res": q["res"]}


# =========================================================================== análisis
def _coords(c, minimo):
    a = [(float(q[0]), float(q[1])) for q in c]
    if len(a) < minimo:
        raise HTTPException(400, f"Se necesitan al menos {minimo} puntos")
    return a


@app.post("/api/etiqueta")
def etiqueta(x: float = Body(...), y: float = Body(...), z: float | None = Body(None), vuelo: str = Body("")):
    """Etiqueta de coordenadas y cota en un punto (desde la planta o desde el 3D)."""
    p = P()
    datos = {"Este (m)": float(x), "Norte (m)": float(y)}
    zs = {}
    if vuelo in p.vuelos:
        for t in ("dtm", "dsm"):
            r = p.rejilla(vuelo, t)
            if r is not None:
                v = float(r.muestrear(np.array([x]), np.array([y]))[0])
                if np.isfinite(v):
                    zs[t] = v
    if z is not None:
        datos["Cota del punto (m)"] = float(z)
    if "dsm" in zs:
        datos["Cota superficie DSM (m)"] = zs["dsm"]
    if "dtm" in zs:
        datos["Cota terreno DTM (m)"] = zs["dtm"]
    zz = z if z is not None else zs.get("dtm", zs.get("dsm"))
    n = sum(1 for r in p.resultados if r["tipo"] == "etiqueta") + 1
    et = f"P{n}  N {y:,.3f}  E {x:,.3f}" .replace(",", " ") + (f"  Z {zz:.3f}" if zz is not None else "")
    return p.agregar_resultado("etiqueta", et, datos, [[float(x), float(y)]], vuelo or None,
                               {"etiqueta": et, "xyz": [float(x), float(y), None if zz is None else float(zz)], "numero": n})


@app.post("/api/medir3d")
def medir3d(a: list = Body(...), b: list = Body(...), vuelo: str = Body("")):
    """Distancia entre dos puntos tocados en el 3D (con su cota real)."""
    p = P()
    (x1, y1, z1), (x2, y2, z2) = [list(map(float, q[:3])) for q in (a, b)]
    dh = math.hypot(x2 - x1, y2 - y1); dz = z2 - z1; d3 = math.hypot(dh, dz)
    datos = {"Distancia inclinada (m)": d3, "Distancia horizontal (m)": dh, "Desnivel (m)": dz,
             "Pendiente (%)": (dz / dh * 100) if dh > 0 else 0.0}
    et = f"{d3:.2f} m · Δz {dz:+.2f}"
    return p.agregar_resultado("distancia", f"Distancia 3D {d3:.2f} m", datos, [[x1, y1], [x2, y2]], vuelo or None,
                               {"etiqueta": et, "xyz": [[x1, y1, z1], [x2, y2, z2]]})


@app.post("/api/medir")
def medir(tipo: str = Body(...), coords: list = Body(...), vuelo: str = Body("")):
    p = P()
    if tipo == "distancia":
        c = _coords(coords, 2)
        L = an.distancia(c)
        datos = {"Distancia horizontal (m)": L}
        et = f"{L:.2f} m"
        r = (p.rejilla(vuelo, "dsm") or p.rejilla(vuelo, "dtm")) if vuelo in p.vuelos else None
        if r is not None:
            a = np.asarray(c)
            z = r.muestrear(a[:, 0], a[:, 1])
            if np.isfinite(z).all():
                L3 = float(np.sqrt(np.diff(a[:, 0]) ** 2 + np.diff(a[:, 1]) ** 2 + np.diff(z) ** 2).sum())
                datos["Distancia inclinada (m)"] = L3
                datos["Desnivel entre extremos (m)"] = float(z[-1] - z[0])
                et += f" · Δz {z[-1]-z[0]:+.2f}"
        titulo = f"Distancia {L:.2f} m"
    elif tipo == "area":
        c = _coords(coords, 3)
        A = an.area(c)
        datos = {"Área (m²)": A, "Perímetro (m)": an.distancia(c + c[:1])}
        et = f"{A:,.1f} m²".replace(",", " ")
        titulo = f"Área {A:,.1f} m²".replace(",", " ")
    else:
        raise HTTPException(400, "tipo inválido")
    return p.agregar_resultado(tipo, titulo, datos, c, vuelo or None, {"etiqueta": et})


@app.post("/api/polilinea3d")
def polilinea3d(coords: list = Body(...), vuelo: str = Body(...), modo: str = Body("dtm"), capa: str = Body("LINEA_3D"),
                densificar: float = Body(1.0), radio: float = Body(0.5), cerrada: bool = Body(False)):
    """Polilínea 3D sobre el levantamiento (borde de vía, pie/corona de talud, cuneta…) para Civil 3D."""
    from .. import civil
    p = P(); v = _vuelo(vuelo)
    dtm, dsm = p.rejilla(vuelo, "dtm"), p.rejilla(vuelo, "dsm")
    if modo == "clic":   # cota de los puntos tocados en el 3D; entre ellos, interpolada en línea recta
        c3 = [[float(q[0]), float(q[1]), float(q[2])] for q in coords if len(q) >= 3 and q[2] is not None]
        if len(c3) < 2:
            raise HTTPException(400, "Hacen falta al menos 2 puntos con cota")
        if cerrada:
            c3 = c3 + c3[:1]
        a = np.array(c3)
        xy = civil.densificar([q[:2] for q in c3], densificar)
        s_v = np.r_[0, np.cumsum(np.hypot(*np.diff(a[:, :2], axis=0).T))]
        s_d = np.r_[0, np.cumsum(np.hypot(*np.diff(np.asarray(xy), axis=0).T))]
        z = np.interp(s_d, s_v, a[:, 2])
        xy = np.asarray(xy)
    else:
        c = _coords(coords, 2)
        if dtm is None and dsm is None:
            raise HTTPException(400, "El vuelo no tiene superficie")
        xy = civil.densificar(c + (c[:1] if cerrada else []), densificar)
        z = civil.cotas(xy, dtm, dsm, modo, radio)
    if not np.isfinite(z).any():
        raise HTTPException(400, "La línea está fuera del levantamiento")
    xyz = [[float(a), float(b), (float(cz) if np.isfinite(cz) else None)] for (a, b), cz in zip(xy, z)]
    zz = z[np.isfinite(z)]
    L2 = float(np.hypot(*np.diff(xy, axis=0).T).sum())
    ok = np.isfinite(z)
    L3 = float(np.sqrt((np.diff(xy[ok], axis=0) ** 2).sum(1) + np.diff(z[ok]) ** 2).sum()) if ok.sum() > 1 else L2
    capa = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (capa or "LINEA_3D").upper())[:40]
    nombres = {"clic": "puntos tocados en el 3D", "dtm": "terreno", "dsm": "superficie", "alto": f"punto alto ({radio:g} m)", "bajo": f"punto bajo ({radio:g} m)"}
    datos = {"Capa": capa, "Cota desde": nombres.get(modo, modo), "Vértices": len(xyz), "Longitud 2D (m)": L2,
             "Longitud 3D (m)": L3, "Cota mín. (m)": float(zz.min()), "Cota máx. (m)": float(zz.max()),
             "Pendiente media (%)": float((zz[-1] - zz[0]) / L2 * 100) if L2 > 0 else 0.0}
    return p.agregar_resultado("polilinea3d", f"{capa} · {L2:.1f} m", datos, [list(q) for q in xy], vuelo,
                               {"etiqueta": capa, "xyz": xyz, "capa": capa, "cerrada": cerrada})


def _polis3d(p, vuelo=""):
    return [{"capa": r.get("capa", "LINEA_3D"), "xyz": r["xyz"], "cerrada": r.get("cerrada", False)}
            for r in p.resultados if r["tipo"] == "polilinea3d" and (not vuelo or r.get("vuelo") == vuelo)]


@app.get("/api/exportar/civil")
def exportar_civil(vuelo: str = "", formato: str = "dxf", paso: float = 1.0, con_quiebres: bool = True):
    """dxf = polilíneas 3D · csv = puntos PNEZD · landxml = superficie del terreno (TIN) con líneas de quiebre."""
    from .. import civil
    p = P()
    nom = _seguro(p.vuelos[vuelo]["nombre"]) if vuelo in p.vuelos else "obra"
    polis = _polis3d(p, vuelo)
    etq = [{"nombre": r.get("descripcion") or f"P{r.get('numero', i + 1)}", "xyz": r["xyz"]} for i, r in enumerate(
        r for r in p.resultados if r["tipo"] == "etiqueta" and (not vuelo or r.get("vuelo") in (vuelo, None)))]
    if formato in ("dxf", "csv") and not polis and not etq:
        raise HTTPException(400, "Todavía no hay polilíneas 3D ni etiquetas: dibújalas con Polilínea 3D (L) o Etiqueta (E)")
    if formato == "dxf":
        ruta = p.exportes / f"{nom}_polilineas3d.dxf"
        civil.dxf_polilineas(ruta, polis, etq)
    elif formato == "csv":
        ruta = p.exportes / f"{nom}_puntos_PNEZD.csv"
        civil.csv_pnezd(ruta, polis, etq)
    elif formato == "landxml":
        v = _vuelo(vuelo)
        rej = p.rejilla(vuelo, "dtm")
        if rej is None:
            raise HTTPException(400, "Calcula primero el terreno (DTM) de este vuelo")
        ruta = p.exportes / f"{nom}_terreno_{paso:g}m.xml"
        civil.landxml_superficie(ruta, rej, f"Terreno {v['nombre']}", paso, polis if con_quiebres else None,
                                 (p.estado().get("crs") or {}).get("nombre", ""))
    else:
        raise HTTPException(400, "formato inválido")
    return _descarga(ruta)


@app.post("/api/volumen")
def volumen(coords: list = Body(...), vuelo: str = Body(...), superficie: str = Body("dsm"), base: str = Body("plano_borde"),
            cota: float | None = Body(None), base_vuelo: str = Body(""), base_superficie: str = Body("dsm")):
    p = P(); v = _vuelo(vuelo)
    c = _coords(coords, 3)
    sup = _rej(vuelo, superficie)
    sb = _rej(base_vuelo, base_superficie) if base == "superficie" else None
    try:
        r = an.volumen(sup, c, base, cota=cota, superficie_base=sb)
    except ValueError as e:
        raise HTTPException(400, str(e))
    base_txt = r.base if base != "superficie" else f"{p.vuelos[base_vuelo]['nombre']} · {base_superficie.upper()}"
    datos = {"Superficie": f"{v['nombre']} · {superficie.upper()}", "Base": base_txt, "Corte (m³)": r.corte_m3,
             "Relleno (m³)": r.relleno_m3, "Neto (m³)": r.neto_m3, "Área (m²)": r.area_m2,
             "Área sin datos (m²)": r.area_sin_dato_m2, "Cota mín. (m)": r.cota_min, "Cota máx. (m)": r.cota_max}
    et = f"▲{r.corte_m3:,.0f} ▼{r.relleno_m3:,.0f} m³".replace(",", " ")
    return p.agregar_resultado("volumen", f"Volumen {v['nombre']}: {et}", datos, c, vuelo, {"etiqueta": et})


@app.post("/api/perfil")
def perfil(coords: list = Body(...), vuelo: str = Body(...), ancho: float = Body(1.0), guardar: bool = Body(True)):
    p = P(); v = _vuelo(vuelo)
    c = _coords(coords, 2)
    sups = {k.upper(): p.rejilla(vuelo, k) for k in ("dtm", "dsm") if p.rejilla(vuelo, k) is not None}
    d = an.perfil(c, sups, nube=p.nube(vuelo), ancho_corredor=ancho, max_puntos=25_000)
    out = {"d": _redondear(d["d"]), **{k: _redondear(d[k]) for k in sups}}
    if "puntos" in d:
        dd, zz, cc = d["puntos"]
        out["puntos"] = {"d": _redondear(dd), "z": _redondear(zz),
                         "color": ["#%02x%02x%02x" % tuple(int(x) for x in col) for col in cc]}
    L = float(d["d"][-1])
    if guardar:
        r = p.agregar_resultado("perfil", f"Perfil {v['nombre']} · {L:.0f} m",
                                {"Longitud (m)": L, "Cota mín. terreno (m)": float(np.nanmin(d["DTM"])) if "DTM" in d else None,
                                 "Cota máx. superficie (m)": float(np.nanmax(d["DSM"])) if "DSM" in d else None},
                                c, vuelo, {"etiqueta": f"Perfil {L:.0f} m", "ancho": ancho})
        out["resultado"] = r
    return out


def _redondear(a, dec=3):
    a = np.asarray(a, float)
    return [None if not np.isfinite(x) else round(float(x), dec) for x in a]


@app.get("/api/resultados/{rid}/perfil")
def reabrir_perfil(rid: str):
    p = P()
    r = next((r for r in p.resultados if r["id"] == rid), None)
    if not r or r["tipo"] != "perfil":
        raise HTTPException(404)
    return perfil(r["geometria"], r["vuelo"], r.get("ancho", 1.0), False)


@app.post("/api/comparar")
def comparar(antes_vuelo: str = Body(...), antes_sup: str = Body("dsm"), despues_vuelo: str = Body(...),
             despues_sup: str = Body("dsm"), umbral: float = Body(0.10)):
    p = P()
    a, b = _rej(antes_vuelo, antes_sup), _rej(despues_vuelo, despues_sup)
    na, nb = p.vuelos[antes_vuelo]["nombre"], p.vuelos[despues_vuelo]["nombre"]

    def tarea(progreso):
        progreso(0.3, "Calculando diferencia…")
        d, res = an.comparar(a, b, umbral)
        did = nuevo_id()
        ruta = p.cache / "diferencias" / f"{did}.tif"
        ruta.parent.mkdir(parents=True, exist_ok=True)
        d.guardar(ruta)
        nombre = f"{nb} ({despues_sup.upper()}) − {na} ({antes_sup.upper()})"
        with p.lock:
            p.diferencias[did] = {"id": did, "nombre": nombre, "ruta": str(ruta), "extent": list(d.extent)}
        datos = {"Comparación": nombre, "Subió · relleno (m³)": res["relleno_m3"], "Bajó · corte (m³)": res["corte_m3"],
                 "Neto (m³)": res["neto_m3"], "Área que subió (m²)": res["area_relleno_m2"],
                 "Área que bajó (m²)": res["area_corte_m2"], "Área común (m²)": res["area_comun_m2"],
                 "Umbral (m)": umbral}
        r = p.agregar_resultado("comparacion", f"Cambio {na} → {nb}: +{res['relleno_m3']:,.0f} / −{res['corte_m3']:,.0f} m³".replace(",", " "),
                                datos, None, despues_vuelo, {"diferencia": did})
        return {"diferencia": did, "resultado": r["id"]}
    return gestor.lanzar(f"Comparar {na} → {nb}", tarea).a_dict()


@app.get("/api/gruas")
def gruas():
    return P().gruas


@app.put("/api/gruas")
def guardar_gruas(lista: list = Body(...)):
    p = P()
    limpias = []
    for g in lista:
        try:
            limpias.append({
                "id": g.get("id") or nuevo_id(), "nombre": str(g.get("nombre") or "Grúa"),
                "x": float(g["x"]), "y": float(g["y"]),
                "cota_base": None if g.get("cota_base") in (None, "") else float(g["cota_base"]),
                "altura_pluma": float(g.get("altura_pluma", 40)), "radio": float(g.get("radio", 50)),
                "contrapluma": float(g.get("contrapluma", 15)), "margen": float(g.get("margen", 2)),
                "az_desde": None if g.get("az_desde") in (None, "") else float(g["az_desde"]),
                "az_hasta": None if g.get("az_hasta") in (None, "") else float(g["az_hasta"]),
            })
        except (KeyError, ValueError, TypeError) as e:
            raise HTTPException(400, f"Grúa con datos inválidos: {e}")
    with p.lock:
        p.gruas = limpias
        p.guardar()
    return limpias


@app.post("/api/gruas/analizar")
def analizar_gruas(vuelo: str = Body(..., embed=True)):
    p = P(); v = _vuelo(vuelo)
    dsm = _rej(vuelo, "dsm"); dtm = _rej(vuelo, "dtm", False)
    if not p.gruas:
        raise HTTPException(400, "Agrega al menos una grúa")

    def tarea(progreso):
        filas, det = [], []
        for i, g in enumerate(p.gruas):
            progreso(i / len(p.gruas), f"Analizando {g['nombre']}…")
            gg = an.Grua(**{k: g[k] for k in ("nombre", "x", "y", "cota_base", "altura_pluma", "radio", "contrapluma",
                                              "margen", "az_desde", "az_hasta")})
            r = an.analizar_grua(gg, dsm, dtm)
            filas.append(r.tabla())
            det.append({"id": g["id"], "nombre": g["nombre"], "x": g["x"], "y": g["y"], "radio": g["radio"],
                        "contrapluma": g["contrapluma"], "paso": r.paso, "sectores": r.sectores.tolist(),
                        "cota_base": r.cota_base, "cota_pluma": r.cota_pluma,
                        "cota_max": [None if not np.isfinite(c) else round(float(c), 2) for c in r.cota_max_az],
                        "az_desde": g["az_desde"], "az_hasta": g["az_hasta"], "fila": r.tabla()})
        res = p.agregar_resultado("gruas", f"Grúas ({len(filas)}) · {v['nombre']}", filas, None, vuelo,
                                  {"detalle": det, "nota": "Giro libre = mayor arco continuo sin obstáculos. Extra = metros a subir la "
                                   "pluma para pasar con el margen. Ruta = sentido de giro más favorable entre los azimuts pedidos."})
        return {"resultado": res["id"]}
    return gestor.lanzar(f"Grúas · {v['nombre']}", tarea).a_dict()


@app.delete("/api/resultados/{rid}")
def borrar_resultado(rid: str):
    p = P()
    with p.lock:
        p.resultados = [r for r in p.resultados if r["id"] != rid]
        p.guardar()
    return {"ok": True}


@app.patch("/api/resultados/{rid}")
def editar_resultado(rid: str, datos: dict = Body(...)):
    p = P()
    with p.lock:
        for r in p.resultados:
            if r["id"] == rid:
                if "titulo" in datos:
                    r["titulo"] = datos["titulo"]
                if "nota" in datos:
                    r["nota"] = datos["nota"]
                if "descripcion" in datos and r["tipo"] == "etiqueta":
                    r["descripcion"] = str(datos["descripcion"])[:60]
        p.guardar()
    return {"ok": True}


# =========================================================================== exportar
def _descarga(ruta, nombre=None):
    return FileResponse(ruta, filename=nombre or Path(ruta).name)


@app.get("/api/exportar/raster")
def exportar_raster(vuelo: str, tipo: str):
    p = P(); v = _vuelo(vuelo)
    if tipo == "ndsm":
        r = alturas_objetos_vuelo(vuelo)
    else:
        r = _rej(vuelo, tipo)
    ruta = p.exportes / f"{_seguro(v['nombre'])}_{tipo.upper()}.tif"
    r.guardar(ruta)
    return _descarga(ruta)


@app.get("/api/exportar/diferencia/{did}")
def exportar_dif(did: str):
    p = P()
    if did not in p.diferencias:
        raise HTTPException(404)
    return _descarga(p.diferencias[did]["ruta"], f"diferencia_{_seguro(p.diferencias[did]['nombre'])}.tif")


def alturas_objetos_vuelo(vid):
    dsm, dtm = _rej(vid, "dsm"), _rej(vid, "dtm")
    return Rejilla((dsm.data - dtm.data).astype(np.float32), dsm.x0, dsm.y0, dsm.res, dsm.crs, "nDSM")


def _seguro(t):
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in t)


@app.get("/api/exportar/curvas")
def exportar_curvas(vuelo: str, equidistancia: float = 1.0, tipo: str = "dtm"):
    from matplotlib.figure import Figure
    p = P(); v = _vuelo(vuelo)
    r = _rej(vuelo, tipo)
    d = r.data
    xs, ys = r.centros()
    lo, hi = np.floor(np.nanmin(d) / equidistancia) * equidistancia, np.ceil(np.nanmax(d) / equidistancia) * equidistancia
    if (hi - lo) / equidistancia > 2000:
        raise HTTPException(400, "Demasiadas curvas: aumenta la equidistancia")
    ax = Figure().add_subplot(111)
    cs = ax.contour(xs, ys, np.ma.masked_invalid(d), levels=np.arange(lo, hi + equidistancia, equidistancia))
    ruta = p.exportes / f"{_seguro(v['nombre'])}_curvas_{equidistancia:g}m.dxf"
    _escribir_dxf(ruta, cs, equidistancia)
    return _descarga(ruta)


def _escribir_dxf(ruta, cs, eq):
    with open(ruta, "w", encoding="ascii", errors="replace") as fh:
        w = fh.write
        w("0\nSECTION\n2\nENTITIES\n")
        for nivel, camino in zip(cs.levels, cs.get_paths()):
            capa = "CURVAS_MAESTRAS" if abs(nivel / (eq * 5) - round(nivel / (eq * 5))) < 1e-6 else "CURVAS"
            for s in camino.to_polygons(closed_only=False):
                if len(s) < 2:
                    continue
                w(f"0\nPOLYLINE\n8\n{capa}\n66\n1\n70\n8\n")
                for x, y in s:
                    w(f"0\nVERTEX\n8\n{capa}\n10\n{x:.3f}\n20\n{y:.3f}\n30\n{nivel:.3f}\n70\n32\n")
                w("0\nSEQEND\n")
        w("0\nENDSEC\n0\nEOF\n")


@app.post("/api/exportar/las")
def exportar_las(vuelo: str = Body(..., embed=True)):
    p = P(); v = _vuelo(vuelo)
    n = p.nube(vuelo)
    if n is None or n.dtm is None:
        raise HTTPException(400, "Hace falta la nube con el terreno calculado")
    partes = partes_nube(n.ruta)
    falta = [r for r in partes if not Path(r).exists()]
    if falta:
        raise HTTPException(400, f"No se encuentra el archivo original: {falta[0]}")
    sels = _sels_con_desfase(v)
    desp = v.get("ajuste")
    org = p.meta.get("origen")

    def tarea(progreso, cancelar):
        if len(partes) == 1:
            ruta = p.exportes / f"{_seguro(v['nombre'])}_clasificada.laz"
            exportar_las_clasificada(n, str(ruta), progreso=progreso, cancelar=cancelar, selecciones=sels, origen=org,
                                     desplazar=desp)
        else:   # vuelo en varias partes: una nube clasificada por parte, juntas en un zip
            ruta = _exportar_por_partes(p, v, partes, "clasificada", progreso, lambda ent, sal, pr: exportar_las_clasificada(
                n, sal, progreso=pr, cancelar=cancelar, entrada=ent, selecciones=sels, origen=org, desplazar=desp))
        return {"archivo": str(ruta), "descarga": f"/api/exportes/{ruta.name}"}
    return gestor.lanzar(f"Nube clasificada · {v['nombre']}", tarea).a_dict()


def _exportar_por_partes(p, v, partes, sufijo, progreso, fn):
    import zipfile
    salidas = []
    for i, ent in enumerate(partes):
        sal = p.exportes / f"{_seguro(Path(ent).stem)}_{sufijo}.laz"
        fn(ent, str(sal), lambda f, m, i=i: progreso((i + f) / len(partes), f"Parte {i + 1} de {len(partes)} · {m}"))
        salidas.append(sal)
    zp = p.exportes / f"{_seguro(v['nombre'])}_{sufijo}.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_STORED) as z:
        for sal in salidas:
            z.write(sal, sal.name)
    for sal in salidas:
        sal.unlink(missing_ok=True)
    return zp


@app.post("/api/vuelos/{vid}/colorear")
def colorear_vuelo(vid: str, orto: str = Body(..., embed=True)):
    from ..colorear import colores_desde_orto
    p = P(); v = _vuelo(vid)
    o = p.ortos.get(orto)
    if not o:
        raise HTTPException(404, "Ortofoto no encontrada")
    n = p.nube(vid)
    if n is None:
        raise HTTPException(400, "Este vuelo no tiene nube de puntos")

    def tarea(progreso):
        rgb, ok = colores_desde_orto(o["cog"], n.x, n.y, progreso=lambda f, m: progreso(0.9 * f, m))
        if not ok.any():
            raise RuntimeError("La ortofoto no cubre la nube de este vuelo")
        base = n.rgb.copy() if n.rgb is not None else np.full((n.n, 3), 128, np.uint8)
        base[ok] = rgb[ok]
        n.rgb = base
        progreso(0.95, "Guardando…")
        with p.lock:
            p._guardar_muestra(vid, n)
            v["tiene_rgb"] = True
            v["coloreado_con"] = o["nombre"]
            p.guardar()
        return {"vuelo": vid, "cubiertos": float(ok.mean())}
    return gestor.lanzar(f"Colorear {v['nombre']} con {o['nombre']}", tarea).a_dict()


@app.post("/api/exportar/las_coloreada")
def exportar_las_coloreada(vuelo: str = Body(...), orto: str = Body(...)):
    from ..colorear import exportar_las_coloreada as exp
    p = P(); v = _vuelo(vuelo)
    o = p.ortos.get(orto)
    if not o:
        raise HTTPException(404, "Ortofoto no encontrada")
    n = p.nube(vuelo)
    partes = partes_nube(n.ruta) if n is not None else []
    if not partes or any(not Path(r).exists() for r in partes):
        raise HTTPException(400, "No se encuentra el archivo LAS/LAZ original de este vuelo")

    def tarea(progreso, cancelar):
        if len(partes) == 1:
            ruta = p.exportes / f"{_seguro(v['nombre'])}_coloreada.laz"
            exp(partes[0], str(ruta), o["cog"], n.crs or p.meta.get("crs"), p.meta.get("crs"), progreso, cancelar)
        else:
            ruta = _exportar_por_partes(p, v, partes, "coloreada", progreso, lambda ent, sal, pr: exp(
                ent, sal, o["cog"], n.crs or p.meta.get("crs"), p.meta.get("crs"), pr, cancelar))
        return {"archivo": str(ruta), "descarga": f"/api/exportes/{ruta.name}"}
    return gestor.lanzar(f"Nube coloreada · {v['nombre']}", tarea).a_dict()


@app.get("/api/exportes/{nombre}")
def descargar_exporte(nombre: str):
    f = P().exportes / Path(nombre).name
    if not f.exists():
        raise HTTPException(404)
    return _descarga(f)


@app.get("/api/exportar/informe")
def informe(vuelo: str = "", orto: str = ""):
    from ..reporte import generar_pdf
    p = P()
    if not p.resultados:
        raise HTTPException(400, "Todavía no hay resultados")
    figs = [("Plano", render.plano(p, vuelo or None, orto or None, p.meta.get("nombre", "")))]
    ruta = p.exportes / f"informe_{_seguro(p.meta.get('nombre', 'obra'))}_{dt.datetime.now():%Y%m%d_%H%M}.pdf"
    res = [r for r in p.resultados if not vuelo or r.get("vuelo") in (None, vuelo)]
    generar_pdf(str(ruta), f"Informe · {p.meta.get('nombre', '')}", res, figs, obra=p.meta.get("obra", ""))
    return _descarga(ruta)


@app.get("/api/exportar/csv")
def exportar_csv_():
    from ..reporte import exportar_csv
    p = P()
    ruta = p.exportes / f"resultados_{dt.datetime.now():%Y%m%d_%H%M}.csv"
    exportar_csv(str(ruta), p.resultados)
    return _descarga(ruta)


# =========================================================================== ortofotos con ODM
@app.get("/api/odm/config")
def odm_config():
    from ..ortofoto_odm import CALIDADES, buscar_odm_nativo, docker_disponible
    d = buscar_odm_nativo()
    return {"calidades": list(CALIDADES), "odm_nativo": str(d) if d else "", "docker": docker_disponible()}


@app.post("/api/odm/fotos")
def odm_fotos(carpeta: str = Body(..., embed=True)):
    from ..ortofoto_odm import gps_fotos, listar_fotos
    p = ESTADO["proyecto"]
    if not Path(carpeta).is_dir():
        raise HTTPException(404, "La carpeta no existe")
    fotos = listar_fotos(carpeta)
    gps = gps_fotos(fotos)
    pts, xy = [], {}
    if gps:
        from pyproj import CRS, Transformer
        crs = p.meta.get("crs") if p else None
        if not crs:
            lon = float(np.mean([g[2] for g in gps])); lat = float(np.mean([g[1] for g in gps]))
            crs = CRS.from_epsg((32600 if lat >= 0 else 32700) + int((lon + 180) // 6) + 1).to_wkt()
        t = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
        x, y = t.transform([g[2] for g in gps], [g[1] for g in gps])
        pts = [[float(a), float(b)] for a, b in zip(x, y)]
        xy = {Path(str(g[0])).name: q for g, q in zip(gps, pts)}
    lista = [{"nombre": f.name, "gps": f.name in xy, "xy": xy.get(f.name)} for f in fotos]
    return {"n": len(fotos), "con_gps": len(gps), "puntos": pts, "lista": lista,
            "nombre": f"{Path(carpeta).name}_{dt.date.today():%Y%m%d}"}


@app.post("/api/odm/procesar")
def odm_procesar(cfg: dict = Body(...)):
    from ..ortofoto_odm import CALIDADES, TrabajoODM, listar_fotos
    p = P()
    excl = set(cfg.get("excluir") or [])
    fotos = [f for f in listar_fotos(cfg["carpeta"]) if f.name not in excl]
    if len(fotos) < 5:
        raise HTTPException(400, "Se necesitan al menos 5 fotos (idealmente decenas o cientos con buen traslape)")
    opciones = dict(CALIDADES[cfg.get("calidad") or list(CALIDADES)[1]])
    if cfg.get("resolucion"):
        opciones["orthophoto-resolution"] = float(cfg["resolucion"])
    nombre = _seguro(cfg.get("nombre") or "ortofoto")
    fecha = cfg.get("fecha") or dt.date.today().isoformat()
    if cfg.get("motor", "lmap") == "lmap":
        return _orto_lmap(p, cfg, nombre, fecha, len(fotos))
    trab = Path(cfg.get("trabajo") or (p.carpeta / "odm"))
    trab.mkdir(parents=True, exist_ok=True)
    tr = TrabajoODM(fotos, trab, nombre, opciones, cfg.get("motor", "nativo"),
                    odm_dir=Path(cfg["odm_dir"]) if cfg.get("odm_dir") else None, docker_gpu=bool(cfg.get("gpu")),
                    host=cfg.get("host") or "localhost", puerto=int(cfg.get("puerto") or 3000),
                    token=cfg.get("token") or "", gcp=Path(cfg["gcp"]) if cfg.get("gcp") else None)
    cargar_nube = bool(cfg.get("cargar_nube"))

    def tarea(progreso, log):
        r = tr.ejecutar(lambda f, m: progreso(0.97 * f, m), log)
        progreso(0.97, "Cargando resultados en la obra…")
        _cargar_odm(p, r, nombre, fecha, cargar_nube, log)
        return {"carpeta": str(r.carpeta)}
    t = gestor.lanzar(f"Ortofoto ODM · {nombre} ({len(fotos)} fotos)", tarea, "odm", largo=True, al_cancelar=tr.cancelar)
    return t.a_dict()


LADO_LMAP = {0: 1200, 1: 1600, 2: 2400}


def _orto_lmap(p: Proyecto, cfg, nombre, fecha, n):
    """Ortofoto con el motor propio de LMap: fotogrametría 3D (COLMAP como librería) y, si falla,
    mosaico plano por imagen + GPS. Sin programas externos."""
    from ..ortofoto_odm import CALIDADES
    nivel = list(CALIDADES).index(cfg["calidad"]) if cfg.get("calidad") in CALIDADES else 1
    gsd = float(cfg["resolucion"]) / 100 if cfg.get("resolucion") else None
    base = p.cache / "fotos"
    base.mkdir(parents=True, exist_ok=True)
    salida, salida_dsm = base / f"{nombre}.tif", base / f"{nombre}_dsm.tif"

    def tarea(progreso, cancelar, log, mapa):
        r = None
        try:
            from ..fotogrametria import procesar as procesar_3d
            log("Motor 3D: reconstrucción fotogramétrica (corrige pendientes y lente)")
            r = procesar_3d(cfg["carpeta"], salida, salida_dsm, mapa=mapa, crs=p.meta.get("crs"), nivel=nivel, gsd_salida=gsd,
                            excluir=cfg.get("excluir") or (),
                            progreso=lambda f, m: progreso(0.9 * f, m), cancelar=cancelar, log=log)
        except Exception as e:  # noqa: BLE001
            if e.__class__.__name__ == "CanceladoOrto":
                raise
            log(f"La reconstrucción 3D no fue posible ({e}). Se arma un mosaico plano (menos preciso en pendientes).")
            from ..fotos_orto import procesar as procesar_plano
            r = procesar_plano(cfg["carpeta"], salida, crs=p.meta.get("crs"), gsd_salida=gsd,
                               excluir=cfg.get("excluir") or (),
                               lado_proceso=LADO_LMAP[nivel], progreso=lambda f, m: progreso(0.9 * f, m),
                               cancelar=cancelar, log=log)
            r["dsm"] = None
        p.adoptar_crs(r["crs"])
        progreso(0.92, "Preparando la ortofoto para el mapa…")
        oid = nuevo_id()
        info = render.crear_cog(str(salida), p.cache / "ortos" / f"{oid}.tif", p.meta.get("crs"))
        o = {"id": oid, "nombre": f"Orto {nombre}", "fecha": fecha, "ruta": str(salida), **info,
             "fotos": r["fotos"], "unidas": r["unidas"], "rms_cm": r.get("rms_cm"), "motor": "LMap 3D" if r.get("dsm") else "LMap plano",
             "error_gps_m": r.get("error_gps_m")}
        o.pop("crs_original", None); o.pop("crs", None)
        o["teselas"] = render.rejilla_teselas(o)
        with p.lock:
            p.ortos[oid] = o
            p.fijar_origen(o["extent"][0], o["extent"][2], 0)
            p.guardar()
        vid = None
        if r.get("nube"):   # la nube densa coloreada queda como vuelo: modelo 3D en color, volúmenes, perfiles
            try:
                progreso(0.95, "Cargando el modelo 3D en la obra…")
                destino = p.carpeta / "modelos3d"; destino.mkdir(exist_ok=True)
                laz = destino / f"{nombre}_{nuevo_id()}.laz"
                shutil.move(r["nube"], laz)
                n3 = leer_nube(str(laz), 0.25, crs_manual=p.meta.get("crs"))
                vid = p.registrar_nube(n3, f"Fotos {nombre}", fecha, {"res": 0.25}, tipo="fotogrametria")["id"]
            except Exception as e:  # noqa: BLE001
                log(f"(no se pudo cargar la nube 3D: {e})")
        if vid is None and r.get("dsm"):   # el modelo de superficie de las fotos queda como vuelo
            rj = Rejilla.abrir(r["dsm"], "DSM")
            vid = p.registrar_raster(rj, "dsm", f"Fotos {nombre}", fecha, None, "fotogrametria")["id"]
        for f in (salida, salida_dsm):
            try:
                Path(f).unlink()
            except Exception:
                pass
        _png_cache.clear()
        return {"orto": oid, "vuelo": vid, "fotos": r["fotos"], "unidas": r["unidas"], "rms_cm": r.get("rms_cm"),
                "gsd_cm": r["gsd"] * 100, "segundos": r["segundos"], "error_gps_m": r.get("error_gps_m"),
                "motor": o["motor"]}
    t = gestor.lanzar(f"Ortofoto LMap · {nombre} ({n} fotos)", tarea, "odm", largo=True)
    return t.a_dict()


@app.post("/api/video3d/revisar")
def video3d_revisar(cfg: dict = Body(...)):
    """Para cada video elegido dice si existe y si tiene al lado su .SRT (GPS)."""
    from ..modelo3d import EXT_VIDEO, buscar_srt
    out = []
    for v in _lista_videos(cfg):
        p = Path(v)
        ok = p.is_file() and p.suffix.lower() in EXT_VIDEO
        s = buscar_srt(p) if ok else None
        out.append({"video": str(p), "nombre": p.name, "existe": ok, "srt": s.name if s else None})
    return {"videos": out}


def _lista_videos(cfg):
    v = cfg.get("videos") or cfg.get("video") or []
    if isinstance(v, str):
        v = [x.strip() for x in v.split("|")]
    return [x for x in v if x]


@app.post("/api/video3d/procesar")
def video3d_procesar(cfg: dict = Body(...)):
    """Modelo 3D (nube densa en color) desde uno o varios videos del dron, sin programas externos."""
    from ..modelo3d import EXT_VIDEO, buscar_srt, procesar as procesar_video
    p = P()
    videos = [Path(v) for v in _lista_videos(cfg)]
    if not videos:
        raise HTTPException(400, "Elige el video (MP4, MOV…)")
    for video in videos:
        if not video.is_file() or video.suffix.lower() not in EXT_VIDEO:
            raise HTTPException(400, f"No es un video válido (MP4, MOV…): {video.name or video}")
    nivel = int(cfg.get("nivel", 1))
    nv = len(videos)
    nombre = _seguro(cfg.get("nombre") or (videos[0].stem + (f" +{nv - 1}" if nv > 1 else "")))
    fecha = cfg.get("fecha") or dt.datetime.fromtimestamp(max(v.stat().st_mtime for v in videos)).date().isoformat()
    crs = p.meta.get("crs") or "EPSG:9377"
    destino = p.carpeta / "modelos3d"; destino.mkdir(exist_ok=True)
    laz = destino / f"{nombre}_{nuevo_id()}.laz"
    origen = p.meta.get("origen") or [0.0, 0.0, 0.0]

    def tarea(progreso, cancelar, log, mapa):
        r = procesar_video(videos if nv > 1 else videos[0], laz, crs, mapa=mapa, nivel=nivel,
                           progreso=lambda f, m: progreso(0.92 * f, m),
                           cancelar=cancelar, log=log, origen_local=origen)
        progreso(0.94, "Cargando el modelo 3D en la obra…")
        n3 = leer_nube(str(laz), 0.1 if not r["georreferenciado"] else 0.25, crs_manual=crs)
        etiqueta = (f"Video {nombre}" if nv == 1 else f"Videos {nombre}") + ("" if r["georreferenciado"] else " (sin georref.)")
        v = p.registrar_nube(n3, etiqueta, fecha, {"res": 0.25, "video": " | ".join(str(x) for x in videos)}, tipo="fotogrametria")
        return {"vuelo": v["id"], **{k: r[k] for k in ("puntos", "cuadros", "ubicados", "georreferenciado", "srt",
                                                        "videos", "videos_con_srt", "segundos")}}
    con = sum(1 for v in videos if buscar_srt(v))
    srt = ("con GPS" if con else "sin GPS") if nv == 1 else f"{nv} videos, {con} con GPS"
    t = gestor.lanzar(f"Modelo 3D · {nombre} ({'video ' if nv == 1 else ''}{srt})", tarea, "odm", largo=True)
    return t.a_dict()


@app.get("/api/exportar/orto/{oid}")
def exportar_orto(oid: str, formato: str = "tif"):
    """Ortofoto a resolución completa para otros programas (CaTop, AutoCAD, QGIS…):
    GeoTIFF + .tfw + .prj (o JPG + .jgw + .prj) en un zip, en el sistema de la obra (p. ej. CTM12)."""
    import zipfile
    import rasterio
    from rasterio.crs import CRS
    p = P()
    o = p.ortos.get(oid)
    if not o:
        raise HTTPException(404)
    base = p.exportes / _seguro(o["nombre"])
    if formato == "kmz":
        zp = f"{base}.kmz"
        _kmz_orto(o["cog"], zp, o["nombre"])
        return _descarga(zp)
    with rasterio.open(o["cog"]) as src:
        t = src.transform
        prj = CRS.from_user_input(src.crs).to_wkt(version="WKT1_ESRI") if src.crs else ""
        mundo = f"{t.a:.10f}\n{t.b:.10f}\n{t.d:.10f}\n{t.e:.10f}\n{t.c + t.a / 2:.6f}\n{t.f + t.e / 2:.6f}\n"
        if formato == "jpg":
            from PIL import Image
            Image.MAX_IMAGE_PIXELS = None
            # JPG máx. ~150 Mpx (memoria y límite del formato); si es mayor se reduce y se ajusta el .jgw
            k = max(1.0, math.sqrt(src.width * src.height / 150e6), max(src.width, src.height) / 65000)
            wj, hj = int(src.width / k), int(src.height / k)
            from rasterio.enums import Resampling
            a = src.read([1, 2, 3], out_shape=(3, hj, wj), resampling=Resampling.average)
            alfa = src.read(4, out_shape=(hj, wj)) if src.count >= 4 else None
            if k > 1:
                ta, te = t.a * src.width / wj, t.e * src.height / hj
                mundo = f"{ta:.10f}\n{t.b:.10f}\n{t.d:.10f}\n{te:.10f}\n{t.c + ta / 2:.6f}\n{t.f + te / 2:.6f}\n"
            if alfa is not None:
                a[:, alfa == 0] = 255
            Image.fromarray(np.transpose(a, (1, 2, 0))).save(f"{base}.jpg", quality=92)
            archivos = [f"{base}.jpg", f"{base}.jgw", f"{base}.prj"]
            Path(f"{base}.jgw").write_text(mundo)
        else:
            perfil = src.profile.copy()
            perfil.update(driver="GTiff", tiled=True, compress="deflate", BIGTIFF="IF_SAFER")
            perfil.pop("blockxsize", None); perfil.pop("blockysize", None)
            with rasterio.open(f"{base}.tif", "w", **perfil, blockxsize=512, blockysize=512) as dst:
                for _, w in src.block_windows(1):
                    dst.write(src.read(window=w), window=w)
            Path(f"{base}.tfw").write_text(mundo)
            archivos = [f"{base}.tif", f"{base}.tfw", f"{base}.prj"]
        Path(f"{base}.prj").write_text(prj)
    zp = f"{base}_{formato}.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_STORED) as z:
        for a in archivos:
            z.write(a, Path(a).name)
    for a in archivos:
        Path(a).unlink(missing_ok=True)
    return _descarga(zp)


def _kmz_orto(cog, salida, nombre, max_mpx=200e6, lado=4096):
    """Ortofoto → KMZ (Google Earth, CaTop…): reproyectada a WGS84 y partida en teselas
    GroundOverlay (JPG donde está completa, PNG con transparencia en los bordes)."""
    import io
    import zipfile
    from xml.sax.saxutils import escape
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.vrt import WarpedVRT
    from rasterio.windows import Window
    from PIL import Image
    with rasterio.open(cog) as src, WarpedVRT(src, crs="EPSG:4326", resampling=Resampling.bilinear) as vrt:
        k = max(1.0, math.sqrt(vrt.width * vrt.height / max_mpx))
        W, H = int(vrt.width / k), int(vrt.height / k)
        tr = vrt.transform * vrt.transform.scale(vrt.width / W, vrt.height / H)
        capas = []
        with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
            n = 0
            for r0 in range(0, H, lado):
                for c0 in range(0, W, lado):
                    w, h = min(lado, W - c0), min(lado, H - r0)
                    win = Window(c0 * k, r0 * k, w * k, h * k)
                    a = vrt.read(out_shape=(vrt.count, h, w), window=win, resampling=Resampling.average)
                    alfa = a[3] if a.shape[0] >= 4 else np.full((h, w), 255, np.uint8)
                    if not alfa.any():
                        continue
                    buf = io.BytesIO()
                    if alfa.min() == 255:
                        Image.fromarray(np.transpose(a[:3], (1, 2, 0))).save(buf, "JPEG", quality=90); ext = "jpg"
                    else:
                        Image.fromarray(np.transpose(np.vstack([a[:3], alfa[None]]), (1, 2, 0)), "RGBA").save(buf, "PNG"); ext = "png"
                    n += 1
                    arch = f"files/t{n:03d}.{ext}"
                    z.writestr(arch, buf.getvalue())
                    oeste, norte = tr * (c0, r0)
                    este, sur = tr * (c0 + w, r0 + h)
                    capas.append(f"""<GroundOverlay><name>{n}</name><drawOrder>1</drawOrder><Icon><href>{arch}</href></Icon>
<LatLonBox><north>{norte:.9f}</north><south>{sur:.9f}</south><east>{este:.9f}</east><west>{oeste:.9f}</west></LatLonBox></GroundOverlay>""")
            kml = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Folder><name>{escape(nombre)}</name>
{chr(10).join(capas)}
</Folder></kml>"""
            z.writestr("doc.kml", kml)
    return salida


def _cargar_odm(p: Proyecto, r, nombre, fecha, cargar_nube, log=print):
    vid = None
    if r.nube and cargar_nube:
        n = leer_nube(str(r.nube), 0.25)
        vid = p.registrar_nube(n, f"Foto {nombre}", fecha, {"res": 0.25}, tipo="fotogrametria")["id"]
        log("Nube de fotogrametría cargada")
    for tipo, ruta in (("dsm", r.dsm), ("dtm", r.dtm)):
        if ruta and not (vid and tipo == "dsm"):
            rj = Rejilla.abrir(ruta, tipo.upper())
            if p.meta.get("crs") and rj.crs and not mismo_crs(rj.crs, p.meta["crs"]):
                rj = _reproyectar_rej(rj, p.meta["crs"])
            vid = p.registrar_raster(rj, tipo, f"Foto {nombre}", fecha, vid, "fotogrametria")["id"]
            log(f"{tipo.upper()} cargado")
    if r.ortofoto:
        oid = nuevo_id()
        with __import__("rasterio").open(r.ortofoto) as s:
            p.adoptar_crs(s.crs.to_wkt() if s.crs else None)
        info = render.crear_cog(str(r.ortofoto), p.cache / "ortos" / f"{oid}.tif", p.meta.get("crs"))
        o = {"id": oid, "nombre": f"Orto {nombre}", "fecha": fecha, "ruta": str(r.ortofoto), **info}
        o.pop("crs_original", None); o.pop("crs", None)
        o["teselas"] = render.rejilla_teselas(o)
        with p.lock:
            p.ortos[oid] = o
            p.fijar_origen(o["extent"][0], o["extent"][2], 0)
            p.guardar()
        log("Ortofoto cargada")
    _png_cache.clear()


@app.post("/api/odm/abrir")
def odm_abrir(carpeta: str = Body(..., embed=True), cargar_nube: bool = Body(False, embed=True)):
    from ..ortofoto_odm import ResultadosODM
    p = P()
    r = ResultadosODM.buscar(carpeta)
    if r.vacio():
        raise HTTPException(404, "No hay resultados de ODM en esa carpeta (odm_orthophoto/, odm_dem/ …)")
    nombre = _seguro(Path(carpeta).name)
    return gestor.lanzar(f"Cargar resultados ODM · {nombre}",
                         lambda log: _cargar_odm(p, r, nombre, _fecha_archivo(r.ortofoto or r.dsm or carpeta), cargar_nube, log)).a_dict()


# =========================================================================== trabajos
@app.get("/api/trabajos")
def trabajos():
    return gestor.lista()


@app.get("/api/trabajos/{tid}")
def trabajo(tid: str):
    t = gestor.trabajos.get(tid)
    if not t:
        raise HTTPException(404)
    return t.a_dict(con_log=True)


@app.post("/api/trabajos/{tid}/cancelar")
def cancelar(tid: str):
    t = gestor.cancelar(tid)
    return t.a_dict() if t else {}


# =========================================================================== actualizaciones
@app.get("/api/actualizacion")
def actualizacion():
    from .. import actualizador as A
    r = A.buscar()
    r["config"] = A.leer_config()
    return r


@app.put("/api/actualizacion/config")
def actualizacion_config(origen: str = Body(""), buscar_al_abrir: bool = Body(True)):
    from .. import actualizador as A
    c = A.leer_config()
    c.update(origen=origen.strip(), buscar_al_abrir=buscar_al_abrir)
    A.guardar_config(c)
    return actualizacion()


@app.post("/api/actualizacion/instalar")
def actualizacion_instalar():
    from .. import actualizador as A
    activos = [t for t in gestor.trabajos.values() if t.estado in ("en cola", "corriendo") and t.tipo != "actualizar"]
    if activos:
        raise HTTPException(409, "Espera a que terminen los trabajos en curso antes de actualizar")
    return gestor.lanzar("Actualizar LMap LiDAR", lambda progreso, log: A.instalar(progreso, log), "actualizar",
                         largo=True).a_dict()


@app.post("/api/reiniciar")
def reiniciar_app():
    from .. import actualizador as A
    import threading
    threading.Thread(target=A.reiniciar, daemon=True).start()
    return {"ok": True}


@app.get("/api/info")
def info():
    import socket
    try:
        ip = socket.gethostbyname(socket.gethostname())
    except Exception:
        ip = ""
    from ..actualizador import version_actual
    return {"version": version_actual(), "ip": ip, "puerto": int(os.environ.get("OBRALIDAR_PUERTO", 8765)),
            "red": os.environ.get("OBRALIDAR_RED") == "1"}


# =========================================================================== interfaz
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
