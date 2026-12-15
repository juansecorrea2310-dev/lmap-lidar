"""Lectura de nubes LAS/LAZ por bloques, rejillas DSM/DTM y clasificación de terreno."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import time

import numpy as np
from scipy import ndimage
from scipy.interpolate import griddata

from .raster import Rejilla, rellenar_huecos

CLASES_RUIDO = (7, 18)
MAX_CELDAS = 60_000_000


class Cancelado(Exception):
    pass


@dataclass
class Nube:
    ruta: str
    crs: str | None
    n_total: int
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    rgb: np.ndarray | None          # (n,3) uint8
    clase: np.ndarray               # uint8
    intensidad: np.ndarray | None
    dsm: Rejilla                    # superficie (máximo por celda)
    zmin: Rejilla                   # mínimo por celda (todas las clases salvo ruido)
    zmin_suelo: Rejilla | None      # mínimo de puntos clase 2 (si el LAS ya trae suelo)
    conteo: np.ndarray              # puntos por celda
    dtm: Rejilla | None = None
    hag: np.ndarray | None = None   # altura sobre terreno de los puntos de muestra
    info: dict = field(default_factory=dict)
    zman: Rejilla | None = None     # mínimo de los puntos marcados a mano como terreno

    @property
    def n(self):
        return len(self.x)


def _crs_las(header):
    try:
        c = header.parse_crs()
        return c.to_wkt() if c is not None else None
    except Exception:
        return None


SEP_PARTES = "|"

# clasificación a mano: cada selección es un "lazo" dibujado en la vista 3D
CLASE_MANUAL = {"suelo": 2, "objeto": 1, "ruido": 7}


def clases_manuales(x, y, z, selecciones, origen):
    """Clase asignada a mano a cada punto (-1 = sin cambio). Una selección guarda la matriz de la cámara
    (proyección·vista·modelo, en coordenadas relativas al `origen` de la obra) y el polígono en pantalla
    (coordenadas normalizadas -1..1): entra todo punto que se vea dentro del polígono, a cualquier
    profundidad, como la selección por cerca de Civil 3D. Las selecciones posteriores mandan."""
    from matplotlib.path import Path as MPath
    out = np.full(len(x), -1, np.int8)
    if not selecciones or len(x) == 0:
        return out
    P = np.c_[np.asarray(x, np.float64) - origen[0], np.asarray(y, np.float64) - origen[1],
              np.asarray(z, np.float64) - origen[2], np.ones(len(x))]
    for s in selecciones:
        M = np.asarray(s["mvp"], np.float64).reshape(4, 4).T     # three.js guarda por columnas
        d = s.get("desfase")   # si la nube se trasladó después de hacer la selección
        c = (P - np.r_[d, 0.0]) @ M.T if d else P @ M.T
        w = c[:, 3]
        delante = w > 1e-9
        if not delante.any():
            continue
        nx = np.where(delante, c[:, 0] / np.where(delante, w, 1), 9)
        ny = np.where(delante, c[:, 1] / np.where(delante, w, 1), 9)
        poly = np.asarray(s["poly"], np.float64)
        caja = delante & (nx >= poly[:, 0].min()) & (nx <= poly[:, 0].max()) & (ny >= poly[:, 1].min()) & (ny <= poly[:, 1].max())
        if not caja.any():
            continue
        idx = np.nonzero(caja)[0]
        dentro = MPath(poly).contains_points(np.c_[nx[idx], ny[idx]])
        out[idx[dentro]] = CLASE_MANUAL.get(s["accion"], -1)
    return out


def partes_nube(ruta) -> list[str]:
    """Un vuelo puede venir en varios LAS/LAZ: se guardan como 'a.laz|b.laz|c.laz'."""
    if isinstance(ruta, (list, tuple)):
        return [str(r) for r in ruta]
    return [r for r in str(ruta).split(SEP_PARTES) if r]


def _cobertura(cnt, nf, nc, x0, y0, res, lado=70):
    """Zona ya leída, para verla en el mapa mientras carga: centros de bloques con puntos."""
    k = max(1, int(np.ceil(max(nf, nc) / lado)))
    a = np.zeros(((nf + k - 1) // k * k, (nc + k - 1) // k * k), bool)
    a[:nf, :nc] = cnt.reshape(nf, nc) > 0
    b = a.reshape(a.shape[0] // k, k, a.shape[1] // k, k).any(axis=(1, 3))
    r, c = np.nonzero(b)
    return [[round(float(x0 + (cc + 0.5) * k * res), 2), round(float(y0 - (rr + 0.5) * k * res), 2), 2] for rr, cc in zip(r, c)]


def leer_nube(ruta, res: float = 0.5, max_puntos: int = 4_000_000,
              progreso: Callable[[float, str], None] | None = None,
              cancelar: Callable[[], bool] | None = None,
              crs_manual: str | None = None, selecciones=None, origen=None, mapa=None, desplazar=None) -> Nube:
    """Lee un LAS/LAZ completo por bloques.

    - Las rejillas (DSM, mínimo, suelo) usan TODOS los puntos.
    - Para visualizar y medir se guarda una muestra aleatoria de hasta `max_puntos`.
    """
    import laspy

    prog = progreso or (lambda f, m: None)
    rutas = partes_nube(ruta)
    # extensión conjunta de todas las partes (p. ej. un vuelo entregado en varios LAZ)
    cabeceras = []
    for r_ in rutas:
        with laspy.open(r_) as f_:
            cabeceras.append(f_.header)
    h = cabeceras[0]
    n_total = int(sum(c.point_count for c in cabeceras))
    xmin = min(c.mins[0] for c in cabeceras); ymin = min(c.mins[1] for c in cabeceras)
    xmax = max(c.maxs[0] for c in cabeceras); ymax = max(c.maxs[1] for c in cabeceras)
    dx, dy, dz = (desplazar or (0.0, 0.0, 0.0))   # ajuste de la nube a un punto conocido
    xmin += dx; xmax += dx; ymin += dy; ymax += dy
    ancho, alto = xmax - xmin, ymax - ymin
    # ajustar resolución si la rejilla sería enorme
    while (ancho / res + 1) * (alto / res + 1) > MAX_CELDAS:
        res *= 1.5
    x0 = np.floor(xmin / res) * res
    y0 = np.floor(ymax / res) * res + res
    nc = int(np.floor((xmax - x0) / res)) + 1
    nf = int(np.floor((y0 - ymin) / res)) + 1
    zmax_g = np.full(nf * nc, -np.inf, np.float32)
    zmin_g = np.full(nf * nc, np.inf, np.float32)
    zsue_g = np.full(nf * nc, np.inf, np.float32)
    zman_g = np.full(nf * nc, np.inf, np.float32) if selecciones else None
    hay_manual = False
    cnt = np.zeros(nf * nc, np.int32)
    ult_mapa = [0.0]
    dims = set.intersection(*[set(c.point_format.dimension_names) for c in cabeceras])
    tiene_rgb = "red" in dims
    p = min(1.0, max_puntos / max(n_total, 1))
    rng = np.random.default_rng(0)
    mx, my, mz, mrgb, mcls, mint = [], [], [], [], [], []
    leidos = 0
    hay_suelo = False
    escala_rgb = None
    bloque = 2_000_000
    for k_, r_ in enumerate(rutas):
      with laspy.open(r_) as f:
        for pts in f.chunk_iterator(bloque):
            if cancelar and cancelar():
                raise Cancelado()
            x = np.asarray(pts.x, np.float64) + dx
            y = np.asarray(pts.y, np.float64) + dy
            z = (np.asarray(pts.z, np.float64) + dz).astype(np.float32)
            cls = np.asarray(pts.classification, np.uint8)
            man = clases_manuales(x, y, z, selecciones, origen) if selecciones else None
            if man is not None:
                cls = np.where(man >= 0, man, cls).astype(np.uint8)
            ok = ~np.isin(cls, CLASES_RUIDO)
            c = ((x - x0) / res).astype(np.int64)
            r = ((y0 - y) / res).astype(np.int64)
            np.clip(c, 0, nc - 1, out=c)
            np.clip(r, 0, nf - 1, out=r)
            idx = r * nc + c
            io, zo = idx[ok], z[ok]
            np.maximum.at(zmax_g, io, zo)
            if man is not None:   # lo marcado a mano como "no es terreno" no puede ser mínimo de suelo
                cand = ok & (man != 1)
                np.minimum.at(zmin_g, idx[cand], z[cand])
                ms = ok & (man == 2)
                if ms.any():
                    hay_manual = True
                    np.minimum.at(zman_g, idx[ms], z[ms])
            else:
                np.minimum.at(zmin_g, io, zo)
            np.add.at(cnt, io, 1)
            s = ok & (cls == 2)
            if s.any():
                hay_suelo = True
                np.minimum.at(zsue_g, idx[s], z[s])
            # muestra
            sel = ok if p >= 1 else (ok & (rng.random(len(x)) < p))
            mx.append(x[sel]); my.append(y[sel]); mz.append(z[sel]); mcls.append(cls[sel])
            if "intensity" in dims:
                mint.append(np.asarray(pts.intensity, np.uint16)[sel])
            if tiene_rgb:
                rgb = np.stack([np.asarray(pts.red), np.asarray(pts.green), np.asarray(pts.blue)], 1)[sel]
                if escala_rgb is None and len(rgb):
                    escala_rgb = 256 if rgb.max() > 255 else 1
                mrgb.append((rgb // (escala_rgb or 1)).astype(np.uint8))
            leidos += len(x)
            parte = f" (parte {k_ + 1} de {len(rutas)})" if len(rutas) > 1 else ""
            prog(0.9 * leidos / max(n_total, 1), f"Leyendo puntos… {leidos/1e6:.1f} de {n_total/1e6:.1f} M{parte}")
            if mapa and time.time() - ult_mapa[0] > 2:
                ult_mapa[0] = time.time()
                mapa(_cobertura(cnt, nf, nc, x0, y0, res))

    def a_rej(g, vacio, nombre):
        a = g.reshape(nf, nc)
        a = np.where(np.isfinite(a), a, np.nan).astype(np.float32)
        return Rejilla(a, x0, y0, res, crs, nombre)

    crs = crs_manual or _crs_las(h)
    cnt2 = cnt.reshape(nf, nc)
    dsm = a_rej(zmax_g, -np.inf, "DSM")
    zmin = a_rej(zmin_g, np.inf, "Mínimo")
    zsue = a_rej(zsue_g, np.inf, "Suelo LAS") if hay_suelo else None
    zman = a_rej(zman_g, np.inf, "Suelo a mano") if hay_manual else None
    nube = Nube(
        ruta=SEP_PARTES.join(rutas), crs=crs, n_total=int(n_total),
        x=np.concatenate(mx) if mx else np.zeros(0), y=np.concatenate(my) if my else np.zeros(0),
        z=np.concatenate(mz) if mz else np.zeros(0, np.float32),
        rgb=np.concatenate(mrgb) if mrgb else None,
        clase=np.concatenate(mcls) if mcls else np.zeros(0, np.uint8),
        intensidad=np.concatenate(mint) if mint else None,
        dsm=dsm, zmin=zmin, zmin_suelo=zsue, conteo=cnt2,
        info={"res": res, "muestra": p, "trae_suelo": hay_suelo, "trae_rgb": tiene_rgb},
    )
    nube.zman = zman
    _cerrar_huecos_pequenos(dsm, np.nanmax)
    _cerrar_huecos_pequenos(zmin, np.nanmin)
    prog(0.93, "Filtrando ruido aislado…")
    nube.info["picos_quitados"] = _quitar_picos(nube)
    if nube.rgb is not None and nube.rgb.max(initial=0) == 0:
        nube.rgb = None
    prog(1.0, "Nube cargada")
    return nube


def _cerrar_huecos_pequenos(rej: Rejilla, func):
    """Celdas vacías sueltas (sin puntos por azar) toman el valor de sus vecinas."""
    a = rej.data
    h = np.isnan(a)
    if not h.any():
        return
    validas = ndimage.convolve((~h).astype(np.uint8), np.ones((3, 3), np.uint8), mode="constant")
    sel = h & (validas >= 3)
    if not sel.any():
        return
    import warnings
    pad = np.pad(a, 1, constant_values=np.nan)
    r, c = np.nonzero(sel)
    vec = np.stack([pad[r + dr, c + dc] for dr in range(3) for dc in range(3)], 1)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        a[r, c] = func(vec, axis=1)


def _quitar_picos(nube: "Nube", salto=5.0):
    """Quita ecos aislados muy por encima del entorno (pájaros, polvo, reflejos).

    Una celda es "pico" si sube más de `salto` m sobre la mediana 5x5, ninguna vecina es alta
    (un cable o una losa sí tienen vecinas altas) y no hay puntos intermedios en la columna
    (un poste o una pila sí los tienen). Ante la duda se conserva: es preferible un obstáculo
    de más que uno de menos.
    """
    dsm = nube.dsm
    a = dsm.data
    med = ndimage.median_filter(rellenar_huecos(a), size=5)
    alto = (a - med) > salto
    # vecina más alta (sin contar la propia celda): si alguna vecina también sobresale, no es un eco aislado
    huella = np.ones((3, 3), bool); huella[1, 1] = False
    vec_max = ndimage.maximum_filter(np.nan_to_num(a, nan=-1e9), footprint=huella, mode="constant", cval=-1e9)
    cand = alto & (vec_max < med + salto)
    if not cand.any():
        return 0
    # ¿hay puntos de la muestra a media altura en la celda candidata (estructura vertical)?
    r, c = dsm.rc(nube.x, nube.y)
    ok = (r >= 0) & (r < dsm.nf) & (c >= 0) & (c < dsm.nc)
    r, c = r[ok], c[ok]
    z = nube.z[ok]
    enc = cand[r, c]
    zi = z[enc]; ri = r[enc]; ci = c[enc]
    intermedio = (zi > med[ri, ci] + 1.5) & (zi < a[ri, ci] - 1.5)
    estructura = np.zeros_like(cand)
    estructura[ri[intermedio], ci[intermedio]] = True
    pico = cand & ~estructura
    a[pico] = med[pico]
    # marcar como ruido los puntos de muestra que quedaron por encima
    idx = np.nonzero(ok)[0]
    arriba = pico[r, c] & (z > med[r, c] + salto)
    nube.clase[idx[arriba]] = 7
    return int(pico.sum())


def filtrar_terreno(zmin: Rejilla, ventana_max_m: float = 20.0, pendiente: float = 0.3,
                    dh0: float = 0.3, dhmax: float = 3.0, suelo_las: Rejilla | None = None,
                    progreso=None, manual: Rejilla | None = None,
                    cubierto: np.ndarray | None = None) -> tuple[Rejilla, np.ndarray]:
    """Filtro morfológico progresivo (Zhang et al. 2003) sobre la rejilla de mínimos.

    Devuelve (DTM, máscara de celdas de suelo).
    Si `suelo_las` se da (puntos clase 2 del propio LAS), se usa como suelo directamente.
    """
    prog = progreso or (lambda f, m: None)
    res = zmin.res
    if suelo_las is not None and np.isfinite(suelo_las.data).sum() > 0.05 * np.isfinite(zmin.data).sum():
        suelo = np.isfinite(suelo_las.data)
        z = suelo_las.data
        prog(0.5, "Usando la clasificación de suelo del LAS")
    else:
        valido = np.isfinite(zmin.data)
        z = rellenar_huecos(zmin.data)
        no_suelo = np.zeros(z.shape, bool)
        sup = z.copy()
        w_prev = 1
        k = 0
        while True:
            w = 2 * (2 ** k) + 1
            if (w - 1) * res > ventana_max_m * 1.5:
                break
            prog(0.1 + 0.6 * min(1, (w * res) / ventana_max_m), f"Filtro de terreno: ventana {w*res:.1f} m")
            ab = ndimage.grey_opening(sup, size=(w, w))
            dh = min(dhmax, pendiente * (w - w_prev) * res + dh0) if k > 0 else dh0
            no_suelo |= (sup - ab) > dh
            sup = ab
            w_prev = w
            k += 1
        suelo = valido & ~no_suelo
        z = zmin.data
    if manual is not None and manual.data.shape == z.shape:
        mf = np.isfinite(manual.data)      # lo marcado a mano como terreno siempre es terreno
        suelo = suelo | mf
        z = np.where(mf, manual.data, z)
    prog(0.75, "Interpolando terreno bajo objetos…")
    dtm = interpolar_huecos(np.where(suelo, z, np.nan).astype(np.float32))
    # suavizado ligero
    dtm = ndimage.gaussian_filter(dtm, 0.7)
    # `cubierto`: celdas con algún punto (p. ej. el DSM). Sin él, las celdas sin mínimo de suelo
    # (todo marcado a mano como "no es terreno") quedarían como huecos en vez de interpolarse.
    fuera = ~(cubierto if cubierto is not None and cubierto.shape == zmin.data.shape else np.isfinite(zmin.data))
    # dejar sin dato lo que está lejos de cualquier punto (> 5 m)
    dist = ndimage.distance_transform_edt(fuera) * res
    dtm[dist > 5] = np.nan
    prog(1.0, "Terreno listo")
    return Rejilla(dtm.astype(np.float32), zmin.x0, zmin.y0, res, zmin.crs, "DTM"), suelo


def interpolar_huecos(a: np.ndarray) -> np.ndarray:
    """Interpola linealmente los NaN a partir de su borde; lo que queda fuera, vecino más cercano."""
    a = a.astype(np.float32)
    h = np.isnan(a)
    if not h.any() or h.all():
        return rellenar_huecos(a)
    borde = ~h & ndimage.binary_dilation(h, np.ones((3, 3), bool))
    rb, cb = np.nonzero(borde)
    rh, ch = np.nonzero(h)
    out = a.copy()
    if len(rb) >= 3:
        # limitar tamaño del Delaunay
        if len(rb) > 1_500_000:
            s = np.random.default_rng(0).choice(len(rb), 1_500_000, replace=False)
            rb, cb = rb[s], cb[s]
        try:
            out[rh, ch] = griddata((rb, cb), a[rb, cb], (rh, ch), method="linear")
        except Exception:
            pass
    return rellenar_huecos(out)


def calcular_hag(nube: Nube):
    """Altura sobre terreno de cada punto de la muestra."""
    if nube.dtm is None:
        raise ValueError("Primero calcula el terreno (DTM)")
    t = nube.dtm.muestrear(nube.x, nube.y)
    nube.hag = (nube.z - t).astype(np.float32)
    return nube.hag


def procesar_terreno(nube: Nube, usar_clase_las=True, progreso=None, **kw):
    dtm, suelo = filtrar_terreno(nube.zmin, suelo_las=nube.zmin_suelo if usar_clase_las else None,
                                 progreso=progreso, **kw)
    nube.dtm = dtm
    calcular_hag(nube)
    return dtm


def alturas_objetos(nube: Nube) -> Rejilla:
    """nDSM = DSM - DTM (altura de los objetos sobre el terreno)."""
    d = nube.dsm.data - nube.dtm.data
    return Rejilla(d.astype(np.float32), nube.dsm.x0, nube.dsm.y0, nube.dsm.res, nube.dsm.crs, "Altura objetos")


def exportar_las_clasificada(nube: Nube, ruta_salida: str, umbral_suelo=0.25, progreso=None,
                             cancelar=None, entrada=None, selecciones=None, origen=None, desplazar=None):
    """Reescribe el LAS/LAZ completo con suelo (2), ruido bajo (7) y altura sobre terreno (HAG)."""
    import laspy
    prog = progreso or (lambda f, m: None)
    if nube.dtm is None:
        raise ValueError("Primero calcula el terreno (DTM)")
    with laspy.open(entrada or partes_nube(nube.ruta)[0]) as f:
        hdr = laspy.LasHeader(point_format=f.header.point_format.id, version=f.header.version)
        hdr.offsets = np.asarray(f.header.offsets) + np.asarray(desplazar or (0, 0, 0), float)
        hdr.scales = f.header.scales
        for v in f.header.vlrs:
            hdr.vlrs.append(v)
        for ed in f.header.point_format.extra_dimensions:
            hdr.add_extra_dim(laspy.ExtraBytesParams(name=ed.name, type=ed.dtype))
        hdr.add_extra_dim(laspy.ExtraBytesParams(name="HAG", type=np.float32,
                                                 description="Altura sobre terreno"))
        n_total = f.header.point_count
        hechos = 0
        with laspy.open(ruta_salida, mode="w", header=hdr) as w:
            for pts in f.chunk_iterator(2_000_000):
                if cancelar and cancelar():
                    raise Cancelado()
                rec = laspy.ScaleAwarePointRecord.zeros(len(pts), header=hdr)
                for nm in pts.point_format.dimension_names:
                    rec[nm] = pts[nm]
                x, y, z = np.asarray(pts.x), np.asarray(pts.y), np.asarray(pts.z)
                if desplazar and any(desplazar):
                    x = x + desplazar[0]; y = y + desplazar[1]; z = z + desplazar[2]
                    rec.x = x; rec.y = y; rec.z = z
                hag = z - nube.dtm.muestrear(x, y)
                cls = np.asarray(pts.classification).copy()
                es_ruido = np.isin(cls, CLASES_RUIDO)
                sue = np.abs(hag) <= umbral_suelo
                bajo = hag < -1.0
                cls[~es_ruido & sue] = 2
                cls[~es_ruido & ~sue & (cls == 2)] = 1
                cls[~es_ruido & (cls == 0)] = 1
                cls[~es_ruido & bajo] = 7
                if selecciones:
                    man = clases_manuales(x, y, z, selecciones, origen)
                    cls = np.where(man >= 0, man, cls).astype(np.uint8)
                rec.classification = cls
                rec.HAG = np.nan_to_num(hag, nan=-9999).astype(np.float32)
                w.write_points(rec)
                hechos += len(pts)
                prog(hechos / max(n_total, 1), f"Escribiendo… {hechos/1e6:.1f} M puntos")
