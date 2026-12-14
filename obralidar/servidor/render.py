"""Imágenes para el mapa: capas de modelos, teselas de ortofoto (COG) y plano para el informe."""
from __future__ import annotations

import io
import math
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

from ..raster import Rejilla, rellenar_huecos

MODOS = {
    "cota_dsm": ("terrain", "Cota superficie (DSM)", "m"),
    "cota_dtm": ("terrain", "Cota terreno (DTM)", "m"),
    "objetos": ("turbo", "Altura de objetos sobre el terreno", "m"),
    "pendiente": ("magma_r", "Pendiente del terreno", "%"),
    "diferencia": ("RdBu_r", "Diferencia (después − antes)", "m"),
}


def _decimar(a, max_lado):
    f = max(1, int(math.ceil(max(a.shape) / max_lado)))
    return a[::f, ::f], f


def sombreado(d, res):
    f = rellenar_huecos(d)
    gy, gx = np.gradient(f, res)
    pend = np.pi / 2 - np.arctan(np.hypot(gx, gy))
    asp = np.arctan2(-gx, gy)
    a, h = np.radians(315), np.radians(45)
    s = np.sin(h) * np.sin(pend) + np.cos(h) * np.cos(pend) * np.cos(a - asp)
    return np.clip(s, 0, 1)


def leyenda(cmap, vmin, vmax, titulo, unidad, n=7):
    import matplotlib
    cm = matplotlib.colormaps[cmap]
    cols = ["#%02x%02x%02x" % tuple(int(c * 255) for c in cm(i / (n - 1))[:3]) for i in range(n)]
    return {"colores": cols, "vmin": float(vmin), "vmax": float(vmax), "titulo": titulo, "unidad": unidad}


def capa(modo, dsm: Rejilla | None, dtm: Rejilla | None, dif: Rejilla | None = None, max_lado=3000):
    """Devuelve (PNG bytes, extent, leyenda)."""
    import matplotlib
    cmap, titulo, unidad = MODOS[modo]
    sombra = None
    if modo == "diferencia":
        r = dif
        d, f = _decimar(r.data, max_lado)
        fin = np.isfinite(d)
        lim = max(0.2, float(np.nanpercentile(np.abs(d[fin]), 99))) if fin.any() else 1.0
        vmin, vmax = -lim, lim
    elif modo == "objetos":
        r = dsm
        h = dsm.data - dtm.data
        d, f = _decimar(h, max_lado)
        sombra = sombreado(_decimar(dsm.data, max_lado)[0], dsm.res * f)
        vmin, vmax = 0.0, max(5.0, float(np.nanpercentile(d, 99.5)) if np.isfinite(d).any() else 5.0)
    elif modo == "pendiente":
        r = dtm
        d0, f = _decimar(dtm.data, max_lado)
        gy, gx = np.gradient(rellenar_huecos(d0), dtm.res * f)
        d = np.hypot(gx, gy) * 100
        d[np.isnan(d0)] = np.nan
        sombra = sombreado(d0, dtm.res * f)
        vmin, vmax = 0.0, 100.0
    else:
        r = dsm if modo == "cota_dsm" else dtm
        d, f = _decimar(r.data, max_lado)
        sombra = sombreado(d, r.res * f)
        fin = np.isfinite(d)
        vmin, vmax = (np.nanpercentile(d[fin], [1, 99]) if fin.any() else (0, 1))
    v = np.clip((d - vmin) / max(vmax - vmin, 1e-6), 0, 1)
    rgba = matplotlib.colormaps[cmap](np.nan_to_num(v))
    if sombra is not None:
        k = 0.45 + 0.55 * sombra[..., None]
        rgba[..., :3] *= k
    rgba[..., 3] = np.where(np.isfinite(d), 1.0, 0.0)
    if modo == "objetos":   # transparente donde no hay objetos
        rgba[..., 3] = np.where(np.isfinite(d), np.where(d > 0.5, 0.95, 0.35), 0)
    img = Image.fromarray((rgba * 255).astype(np.uint8), "RGBA")
    b = io.BytesIO()
    img.save(b, "PNG", compress_level=3)
    return b.getvalue(), list(r.extent), leyenda(cmap, vmin, vmax, titulo, unidad)


# ---------------------------------------------------------------------------- ortofotos (COG)
def crear_cog(origen, destino, crs_destino=None, progreso=None):
    """Convierte la ortofoto en un Cloud Optimized GeoTIFF (con pirámides) en el SRC del proyecto."""
    import rasterio
    from rasterio.shutil import copy as rcopy
    from rasterio.vrt import WarpedVRT
    from rasterio.enums import Resampling
    prog = progreso or (lambda f, m: None)
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".tmp.tif")
    with rasterio.open(origen) as src:
        if src.crs is None:
            raise ValueError("La ortofoto no está georreferenciada (no tiene sistema de coordenadas)")
        info = {"ancho": src.width, "alto": src.height, "bandas": src.count, "dtype": src.dtypes[0],
                "res_original": abs(src.transform.a), "crs_original": src.crs.to_wkt()}
        prog(0.05, "Preparando ortofoto…")
        ds = src
        vrt = None
        from rasterio.crs import CRS
        reproyectar = bool(crs_destino) and CRS.from_user_input(crs_destino) != src.crs
        if reproyectar or (src.count == 3 and src.nodata is not None):
            if reproyectar:
                prog(0.1, "Reproyectando al sistema del proyecto…")
            vrt = WarpedVRT(src, crs=crs_destino if reproyectar else src.crs, resampling=Resampling.bilinear,
                            add_alpha=src.count == 3)
            ds = vrt
        prog(0.2, "Creando pirámides (COG)… puede tardar en ortofotos grandes")
        opts = dict(driver="COG", compress="DEFLATE", predictor=2, blocksize=256, overview_resampling="average",
                    BIGTIFF="IF_SAFER", num_threads="ALL_CPUS")
        if ds.dtypes[0] == "uint8" and ds.count in (3, 4):
            opts.update(compress="JPEG" if ds.count == 3 else "DEFLATE", quality=90)
            opts.pop("predictor", None) if ds.count == 3 else None
        rcopy(ds, tmp, **opts)
        if vrt is not None:
            vrt.close()
    tmp.replace(destino)
    with rasterio.open(destino) as c:
        t = c.transform
        info.update(cog=str(destino), extent=[t.c, t.c + c.width * t.a, t.f + c.height * t.e, t.f],
                    res=abs(t.a), ancho_cog=c.width, alto_cog=c.height, bandas_cog=c.count,
                    crs=c.crs.to_wkt())
        if c.dtypes[0] != "uint8":
            a = c.read(list(range(1, min(3, c.count) + 1)), out_shape=(min(3, c.count), 512, 512), masked=True)
            info["estirar"] = [float(np.percentile(a.compressed(), 2)), float(np.percentile(a.compressed(), 98))]
    prog(1.0, "Ortofoto lista")
    return info


def rejilla_teselas(info, tam=256):
    """Resoluciones (de menos a más detalle) y origen para la teselación en el SRC del proyecto."""
    res = info["res"]
    lado = max(info["ancho_cog"], info["alto_cog"])
    niveles = max(1, int(math.ceil(math.log2(lado / tam))) + 1)
    resoluciones = [res * 2 ** (niveles - 1 - i) for i in range(niveles)]
    # dos niveles extra de acercamiento (sobremuestreo)
    resoluciones += [res / 2, res / 4]
    x0, x1, y0, y1 = info["extent"]
    return {"origen": [x0, y1], "resoluciones": resoluciones, "tam": tam, "extent": info["extent"]}


@lru_cache(maxsize=4096)
def tesela(cog, z, x, y, estirar=None, tam=256):
    import rasterio
    from rasterio.windows import Window
    from rasterio.enums import Resampling
    with rasterio.open(cog) as c:
        info_res = abs(c.transform.a)
        lado = max(c.width, c.height)
        niveles = max(1, int(math.ceil(math.log2(lado / tam))) + 1)
        reso = [info_res * 2 ** (niveles - 1 - i) for i in range(niveles)] + [info_res / 2, info_res / 4]
        if z < 0 or z >= len(reso):
            return None
        px = tam * reso[z] / info_res           # píxeles del COG por tesela
        win = Window(x * px, y * px, px, px)
        if win.col_off >= c.width or win.row_off >= c.height or win.col_off + px <= 0 or win.row_off + px <= 0:
            return None
        nb = c.count
        bandas = [1, 2, 3] if nb >= 3 else [1, 1, 1]
        a = c.read(bandas, window=win, out_shape=(3, tam, tam), boundless=True, fill_value=0,
                   resampling=Resampling.bilinear if px < tam else Resampling.average)
        if nb >= 4:
            alfa = c.read(4, window=win, out_shape=(tam, tam), boundless=True, fill_value=0,
                          resampling=Resampling.nearest)
        else:
            m = c.read_masks(1, window=win, out_shape=(tam, tam), boundless=True, resampling=Resampling.nearest)
            alfa = m
    if a.dtype != np.uint8:
        lo, hi = estirar or (float(a.min()), float(a.max()))
        a = np.clip((a.astype(np.float32) - lo) / max(hi - lo, 1e-6) * 255, 0, 255).astype(np.uint8)
    if not alfa.any():
        return None
    img = np.dstack([np.transpose(a, (1, 2, 0)), (alfa > 0).astype(np.uint8) * 255])
    b = io.BytesIO()
    Image.fromarray(img, "RGBA").save(b, "WEBP", quality=85, method=2)
    return b.getvalue()


def imagen_orto(cog, max_lado=4096, formato="WEBP"):
    """Ortofoto completa reducida (para texturizar el 3D o el plano del informe)."""
    import rasterio
    from rasterio.enums import Resampling
    with rasterio.open(cog) as c:
        f = max(1, c.width / max_lado, c.height / max_lado)
        w, h = int(c.width / f), int(c.height / f)
        nb = c.count
        a = c.read([1, 2, 3] if nb >= 3 else [1, 1, 1], out_shape=(3, h, w), resampling=Resampling.average)
        alfa = c.read(4, out_shape=(h, w)) if nb >= 4 else c.read_masks(1, out_shape=(h, w))
    if a.dtype != np.uint8:
        lo, hi = np.percentile(a, [2, 98])
        a = np.clip((a.astype(np.float32) - lo) / max(hi - lo, 1e-6) * 255, 0, 255).astype(np.uint8)
    img = np.dstack([np.transpose(a, (1, 2, 0)), (alfa > 0).astype(np.uint8) * 255])
    if formato is None:
        return img
    b = io.BytesIO()
    Image.fromarray(img, "RGBA").save(b, formato, quality=88)
    return b.getvalue()


# ---------------------------------------------------------------------------- plano para el informe
COL_SECTOR = {0: "#33d973", 1: "#f28c1a", 2: "#ff1a1a", 3: "#737880"}


def plano(proyecto, vid=None, oid=None, titulo=""):
    """Figura matplotlib (A4 apaisado) con la ortofoto o el sombreado y los resultados dibujados."""
    from matplotlib.figure import Figure
    from matplotlib.patches import Circle, Polygon as MPoly, Wedge
    from matplotlib.collections import PatchCollection
    from matplotlib.ticker import ScalarFormatter
    fig = Figure(figsize=(11.69, 8.27))
    ax = fig.add_axes([0.07, 0.07, 0.9, 0.86])
    ext = None
    if oid and oid in proyecto.ortos:
        o = proyecto.ortos[oid]
        img = imagen_orto(o["cog"], 2500, None)
        ax.imshow(img, extent=o["extent"], interpolation="bilinear")
        ext = o["extent"]
    elif vid:
        r = proyecto.rejilla(vid, "dsm") or proyecto.rejilla(vid, "dtm")
        if r is not None:
            d, f = _decimar(r.data, 2500)
            ax.imshow(np.where(np.isfinite(d), sombreado(d, r.res * f), np.nan), extent=r.extent, cmap="gray")
            ext = r.extent
    for res in proyecto.resultados:
        g = res.get("geometria")
        if not g or (vid and res.get("vuelo") and res["vuelo"] != vid):
            continue
        p = np.asarray(g)
        col = {"volumen": "#ff8800", "area": "#00b4d8", "distancia": "#00b4d8", "perfil": "#e040fb"}.get(res["tipo"], "#00b4d8")
        if res["tipo"] in ("volumen", "area"):
            ax.add_patch(MPoly(p, closed=True, fc=col, alpha=0.2, ec=col, lw=1.5))
            c = p.mean(0)
        elif res["tipo"] in ("distancia", "perfil"):
            ax.plot(p[:, 0], p[:, 1], "-o", color=col, ms=2.5, lw=1.5)
            c = p[-1]
        else:
            continue
        ax.annotate(res.get("etiqueta") or res["titulo"], c, fontsize=7, color="white", ha="center",
                    bbox=dict(boxstyle="round,pad=0.2", fc=col, ec="none", alpha=0.85))
    for res in reversed(proyecto.resultados):
        if res["tipo"] != "gruas" or (vid and res.get("vuelo") != vid):
            continue
        for gr in res.get("detalle", []):
            x, y, R, paso, s = gr["x"], gr["y"], gr["radio"], gr["paso"], gr["sectores"]
            parches, cols = [], []
            i, n = 0, len(s)
            while i < n:
                j = i
                while j + 1 < n and s[j + 1] == s[i]:
                    j += 1
                parches.append(Wedge((x, y), R, 90 - (j * paso + paso / 2), 90 - (i * paso - paso / 2), width=R * 0.14))
                cols.append(COL_SECTOR[int(s[i])]); i = j + 1
            ax.add_collection(PatchCollection(parches, fc=cols, ec="none", alpha=0.8))
            ax.add_patch(Circle((x, y), R, fill=False, ls="--", ec="#ffd24d", lw=0.8))
            ax.plot(x, y, "s", color="#ffd24d", mec="black", ms=6)
            ax.annotate(gr["nombre"], (x, y), xytext=(5, 5), textcoords="offset points", fontsize=7,
                        bbox=dict(boxstyle="round,pad=0.2", fc="#ffd24d", ec="none"))
        break   # solo el último análisis de grúas
    if ext:
        ax.set_xlim(ext[0], ext[1]); ax.set_ylim(ext[2], ext[3])
    ax.set_aspect("equal")
    for e in (ax.xaxis, ax.yaxis):
        fm = ScalarFormatter(useOffset=False); fm.set_scientific(False); e.set_major_formatter(fm)
    ax.tick_params(labelsize=7)
    ax.set_title(titulo, fontsize=10)
    return fig
