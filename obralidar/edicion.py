"""Edición del terreno (DTM): suavizar, aplanar, quitar montículos / rellenar huecos, subir o bajar zonas.

Todas las funciones reciben y devuelven la matriz de cotas (float32, NaN = sin dato) y no tocan el disco.
Se trabaja en float64 y con cotas relativas a la mediana: con cotas de ~2000 m el float32 pierde precisión.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage

from .analisis import mascara_poligono
from .raster import Rejilla


def _caja(m, margen):
    r, c = np.nonzero(m)
    return (slice(max(0, r.min() - margen), r.max() + margen + 1),
            slice(max(0, c.min() - margen), c.max() + margen + 1))


def _peso(m, res, transicion):
    """1 en el interior; si hay transición, sube de 0 a 1 en los primeros `transicion` metros desde el borde."""
    if not transicion or transicion <= 0:
        return m.astype(np.float64)
    d = ndimage.distance_transform_edt(m) * res
    return np.clip(d / transicion, 0, 1) * m


def suavizado(d, nivel):
    """Promedio gaussiano normalizado (respeta los huecos sin correr los bordes)."""
    ok = np.isfinite(d)
    if not ok.any() or nivel <= 0:
        return d.astype(np.float64)
    med = float(np.nanmedian(d))
    z = np.where(ok, d.astype(np.float64) - med, 0.0)
    s = 0.8 * float(nivel)
    a = ndimage.gaussian_filter(z, s)
    w = ndimage.gaussian_filter(ok.astype(np.float64), s)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(ok, a / w + med, np.nan)


def relleno_desde_borde(d, m, anillo=2):
    """Reemplaza el interior de `m` por una superficie interpolada desde el borde (borra montículos,
    objetos o huecos y deja el terreno como si siguiera de lado a lado)."""
    from scipy.interpolate import griddata
    caja = _caja(m, anillo + 2)
    sub = d[caja].astype(np.float64)
    mm = m[caja]
    borde = ndimage.binary_dilation(mm, iterations=anillo) & ~mm & np.isfinite(sub)
    if borde.sum() < 3:
        raise ValueError("La zona no tiene terreno alrededor para tomar las cotas del borde")
    rb, cb = np.nonzero(borde)
    ri, ci = np.nonzero(mm)
    med = float(np.median(sub[rb, cb]))
    v = griddata(np.c_[rb, cb], sub[rb, cb] - med, np.c_[ri, ci], method="linear")
    falta = ~np.isfinite(v)
    if falta.any():
        v[falta] = griddata(np.c_[rb, cb], sub[rb, cb] - med, np.c_[ri[falta], ci[falta]], method="nearest")
    out = d.astype(np.float64).copy()
    blk = out[caja]
    blk[ri, ci] = v + med
    out[caja] = blk
    return out


def editar(rej: Rejilla, accion: str, coords=None, nivel=2.0, cota=None, delta=0.0, transicion=0.0):
    """Devuelve (nueva matriz float32, resumen dict)."""
    d = rej.data
    if coords:
        m = mascara_poligono(rej, coords)
        if not m.any():
            raise ValueError("La zona dibujada no cae sobre el terreno")
    else:
        if accion not in ("suavizar",):
            raise ValueError("Dibuja la zona en el mapa")
        m = np.isfinite(d)
    ok = np.isfinite(d)
    antes = d.astype(np.float64)

    if accion == "suavizar":
        nuevo = suavizado(d, nivel)
        w = _peso(m, rej.res, transicion) if coords else m.astype(np.float64)
        out = np.where(ok, antes + w * (nuevo - antes), np.nan)
    elif accion == "aplanar":
        if cota is None:
            cota = float(np.nanmean(np.where(m, d, np.nan)))
        w = _peso(m, rej.res, transicion)
        out = np.where(ok | m, np.where(ok, antes, cota) + w * (cota - np.where(ok, antes, cota)), np.nan)
    elif accion == "rellenar":
        out = relleno_desde_borde(d, m)
    elif accion == "desplazar":
        w = _peso(m, rej.res, transicion)
        out = np.where(ok, antes + w * float(delta), np.nan)
    else:
        raise ValueError(f"Acción desconocida: {accion}")

    dif = out - antes
    tocado = m & np.isfinite(dif)
    area = float(tocado.sum() * rej.res ** 2)
    cel = rej.res ** 2
    corte = float(-np.nansum(np.where(tocado & (dif < 0), dif, 0)) * cel)
    relleno = float(np.nansum(np.where(tocado & (dif > 0), dif, 0)) * cel)
    resumen = {"accion": accion, "area_m2": round(area, 1), "corte_m3": round(corte, 1), "relleno_m3": round(relleno, 1),
               "cambio_max_m": round(float(np.nanmax(np.abs(dif[tocado]))) if tocado.any() else 0.0, 2)}
    if accion == "aplanar":
        resumen["cota"] = round(float(cota), 3)
    return out.astype(np.float32), resumen
