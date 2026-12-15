"""Cálculos de obra: volúmenes, perfiles, comparación entre vuelos y giro de grúas."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict

import numpy as np
from matplotlib.path import Path as MPath

from .raster import Rejilla


# ---------------------------------------------------------------- utilidades geométricas
def distancia(pts):
    p = np.asarray(pts, float)
    if len(p) < 2:
        return 0.0
    return float(np.hypot(*np.diff(p[:, :2], axis=0).T).sum())


def area(pts):
    p = np.asarray(pts, float)
    if len(p) < 3:
        return 0.0
    x, y = p[:, 0], p[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2)


def mascara_poligono(rej: Rejilla, poligono) -> np.ndarray:
    """Celdas cuyo centro cae dentro del polígono [(x, y), ...]."""
    p = np.asarray(poligono, float)[:, :2]
    m = np.zeros(rej.data.shape, bool)
    r0, c0 = rej.rc(p[:, 0].min(), p[:, 1].max())
    r1, c1 = rej.rc(p[:, 0].max(), p[:, 1].min())
    r0, c0 = max(0, int(r0)), max(0, int(c0))
    r1, c1 = min(rej.nf - 1, int(r1)), min(rej.nc - 1, int(c1))
    if r1 < r0 or c1 < c0:
        return m
    xs, ys = rej.centros()
    X, Y = np.meshgrid(xs[c0:c1 + 1], ys[r0:r1 + 1])
    dentro = MPath(p).contains_points(np.c_[X.ravel(), Y.ravel()]).reshape(X.shape)
    m[r0:r1 + 1, c0:c1 + 1] = dentro
    return m


def borde_poligono(poligono, paso):
    p = np.asarray(poligono, float)[:, :2]
    p = np.vstack([p, p[:1]])
    out = []
    for a, b in zip(p[:-1], p[1:]):
        n = max(2, int(np.ceil(np.hypot(*(b - a)) / paso)))
        t = np.linspace(0, 1, n, endpoint=False)
        out.append(a + (b - a) * t[:, None])
    return np.vstack(out)


# ---------------------------------------------------------------- volúmenes
@dataclass
class ResultadoVolumen:
    corte_m3: float          # material por encima de la base (a retirar / acopio)
    relleno_m3: float        # hueco por debajo de la base (a llenar)
    neto_m3: float
    area_m2: float
    area_sin_dato_m2: float
    base: str
    cota_min: float
    cota_max: float
    diferencia: np.ndarray | None = field(default=None, repr=False)
    mascara: np.ndarray | None = field(default=None, repr=False)

    def resumen(self):
        return {k: v for k, v in asdict(self).items() if k not in ("diferencia", "mascara")}


def volumen(superficie: Rejilla, poligono, base="plano_borde", cota=None,
            superficie_base: Rejilla | None = None) -> ResultadoVolumen:
    """Volumen dentro de un polígono.

    base:
      - "plano_cota": plano horizontal a la cota dada (p. ej. nivel de excavación).
      - "plano_borde": plano ajustado a la superficie en el borde del polígono (acopios).
      - "minimo_borde": plano horizontal a la cota más baja del borde.
      - "superficie": otra superficie (p. ej. vuelo anterior o diseño), misma geometría o se remuestrea.
    Corte = superficie por encima de la base; relleno = por debajo.
    """
    m = mascara_poligono(superficie, poligono)
    s = superficie.data
    xs, ys = superficie.centros()
    rr, cc = np.nonzero(m)
    X, Y = xs[cc], ys[rr]
    if base == "plano_cota":
        if cota is None:
            raise ValueError("Falta la cota del plano")
        zb = np.full(len(rr), float(cota))
        etiqueta = f"Plano horizontal a cota {cota:.2f} m"
    elif base in ("plano_borde", "minimo_borde"):
        b = borde_poligono(poligono, superficie.res)
        zbd = superficie.muestrear(b[:, 0], b[:, 1])
        ok = np.isfinite(zbd)
        if ok.sum() < 3:
            raise ValueError("El borde del polígono no tiene datos de superficie")
        if base == "minimo_borde":
            zb = np.full(len(rr), float(np.nanmin(zbd)))
            etiqueta = f"Plano horizontal a la cota mínima del borde ({np.nanmin(zbd):.2f} m)"
        else:
            A = np.c_[b[ok, 0] - b[ok, 0].mean(), b[ok, 1] - b[ok, 1].mean(), np.ones(ok.sum())]
            coef, *_ = np.linalg.lstsq(A, zbd[ok], rcond=None)
            zb = coef[0] * (X - b[ok, 0].mean()) + coef[1] * (Y - b[ok, 1].mean()) + coef[2]
            etiqueta = "Plano ajustado al borde del polígono"
    elif base == "superficie":
        if superficie_base is None:
            raise ValueError("Falta la superficie base")
        sb = superficie_base
        if (sb.data.shape != s.shape or abs(sb.x0 - superficie.x0) > 1e-6 or abs(sb.y0 - superficie.y0) > 1e-6
                or abs(sb.res - superficie.res) > 1e-9):
            sb = sb.remuestrear_a(superficie)
        zb = sb.data[rr, cc]
        etiqueta = f"Superficie: {superficie_base.nombre}"
    else:
        raise ValueError(base)
    zs = s[rr, cc]
    d = zs - zb
    ok = np.isfinite(d)
    a = superficie.res ** 2
    corte = float(d[ok & (d > 0)].sum() * a)
    relleno = float(-d[ok & (d < 0)].sum() * a)
    dif = np.full(s.shape, np.nan, np.float32)
    dif[rr[ok], cc[ok]] = d[ok]
    return ResultadoVolumen(corte, relleno, corte - relleno, float(ok.sum() * a), float((~ok).sum() * a),
                            etiqueta, float(np.nanmin(zs)) if ok.any() else np.nan,
                            float(np.nanmax(zs)) if ok.any() else np.nan, dif, m)


def comparar(antes: Rejilla, despues: Rejilla, umbral=0.10):
    """Diferencia despues - antes sobre la geometría de `antes`. Devuelve (Rejilla diferencia, resumen)."""
    d2 = despues if (despues.data.shape == antes.data.shape and despues.x0 == antes.x0
                     and despues.y0 == antes.y0 and despues.res == antes.res) else despues.remuestrear_a(antes)
    d = d2.data - antes.data
    a = antes.res ** 2
    ok = np.isfinite(d)
    sube = ok & (d > umbral)
    baja = ok & (d < -umbral)
    res = {
        "relleno_m3": float(d[sube].sum() * a),
        "corte_m3": float(-d[baja].sum() * a),
        "area_relleno_m2": float(sube.sum() * a),
        "area_corte_m2": float(baja.sum() * a),
        "area_comun_m2": float(ok.sum() * a),
        "umbral_m": umbral,
    }
    res["neto_m3"] = res["relleno_m3"] - res["corte_m3"]
    return Rejilla(d.astype(np.float32), antes.x0, antes.y0, antes.res, antes.crs, "Diferencia"), res


# ---------------------------------------------------------------- perfiles
def perfil(linea, superficies: dict, paso=None, nube=None, ancho_corredor=1.0, max_puntos=200_000):
    """Perfil a lo largo de una polilínea.

    superficies: {"DTM": Rejilla, "DSM": Rejilla, ...}
    Devuelve {"d": distancias, "x","y", nombre: cotas..., "puntos": (d, z) de la nube en el corredor}
    """
    p = np.asarray(linea, float)[:, :2]
    if len(p) < 2:
        raise ValueError("El perfil necesita al menos 2 puntos")
    paso = paso or min(r.res for r in superficies.values())
    xs, ys, ds = [], [], []
    acum = 0.0
    for a, b in zip(p[:-1], p[1:]):
        L = float(np.hypot(*(b - a)))
        n = max(2, int(np.ceil(L / paso)) + 1)
        t = np.linspace(0, 1, n)
        xs.append(a[0] + (b[0] - a[0]) * t); ys.append(a[1] + (b[1] - a[1]) * t); ds.append(acum + L * t)
        acum += L
    x, y, d = np.concatenate(xs), np.concatenate(ys), np.concatenate(ds)
    out = {"d": d, "x": x, "y": y}
    for k, r in superficies.items():
        out[k] = r.muestrear(x, y)
    if nube is not None and nube.n:
        dd, zz, cc = [], [], []
        acum = 0.0
        for a, b in zip(p[:-1], p[1:]):
            v = b - a
            L = float(np.hypot(*v))
            if L == 0:
                continue
            u = v / L
            pts = np.c_[nube.x - a[0], nube.y - a[1]]
            t = pts @ u
            off = np.abs(pts @ np.array([-u[1], u[0]]))
            sel = (t >= 0) & (t <= L) & (off <= ancho_corredor / 2)
            dd.append(acum + t[sel]); zz.append(nube.z[sel])
            cc.append(nube.rgb[sel] if nube.rgb is not None else np.full((sel.sum(), 3), 200, np.uint8))
            acum += L
        dd, zz, cc = np.concatenate(dd), np.concatenate(zz), np.concatenate(cc)
        if len(dd) > max_puntos:
            s = np.random.default_rng(0).choice(len(dd), max_puntos, replace=False)
            dd, zz, cc = dd[s], zz[s], cc[s]
        out["puntos"] = (dd, zz, cc)
    return out


# ---------------------------------------------------------------- grúas
@dataclass
class Grua:
    nombre: str
    x: float
    y: float
    cota_base: float | None = None     # None = terreno (DTM) en el mástil
    altura_pluma: float = 40.0         # altura de la parte inferior de la pluma sobre la base
    radio: float = 50.0                # largo de pluma
    contrapluma: float = 15.0          # largo de la contrapluma (gira también)
    margen: float = 2.0                # holgura vertical exigida
    radio_mastil: float = 3.0          # zona alrededor del mástil que no se cuenta en el giro
    az_desde: float | None = None      # giro requerido opcional (grados, 0 = norte, horario)
    az_hasta: float | None = None


@dataclass
class ResultadoGrua:
    grua: Grua
    cota_base: float
    cota_pluma: float
    giro_libre_max: float               # mayor arco continuo libre (grados)
    libre_360: bool
    altura_extra_360: float             # m a subir para girar 360°
    altura_extra_giro: float | None     # m a subir para el giro requerido (ruta más favorable)
    ruta_giro: str | None
    sectores: np.ndarray                # por azimut: 0 libre, 1 terreno, 2 objeto, 3 sin datos
    cota_max_az: np.ndarray             # cota máxima en cada azimut
    dist_max_az: np.ndarray             # distancia al mástil del punto más alto
    obst_mastil: float                  # altura sobre la base del objeto más alto a < radio_mastil
    paso: float

    def tabla(self):
        return {
            "Grúa": self.grua.nombre,
            "Cota base (m)": round(self.cota_base, 2),
            "Cota inferior pluma (m)": round(self.cota_pluma, 2),
            "Giro libre máx. (°)": round(self.giro_libre_max),
            "Extra p/ 360° (m)": round(self.altura_extra_360, 1),
            "Extra p/ giro requerido (m)": None if self.altura_extra_giro is None else round(self.altura_extra_giro, 1),
            "Ruta": self.ruta_giro or "",
            "Mástil obstruido (m)": round(self.obst_mastil, 1),
        }


def analizar_grua(g: Grua, dsm: Rejilla, dtm: Rejilla | None = None, paso=1.0, umbral_objeto=1.0):
    """Barre la pluma (y la contrapluma) y busca lo que la toca.

    Para cada azimut (paso en grados) toma la cota máxima del DSM entre `radio_mastil` y `radio`
    (y, para la contrapluma, en el azimut opuesto hasta `contrapluma`).
    """
    base = g.cota_base
    if base is None:
        src = dtm if dtm is not None else dsm
        base = float(src.muestrear([g.x], [g.y])[0])
        if not np.isfinite(base):
            raise ValueError(f"{g.nombre}: el mástil está fuera del levantamiento")
    cota_pluma = base + g.altura_pluma
    naz = int(round(360 / paso))
    az = np.arange(naz) * paso
    # muestreo radial denso (la mitad de la celda) y angular con sub-pasos para no saltar postes
    dr = dsm.res / 2
    radios = np.arange(g.radio_mastil, g.radio + dr, dr)
    sub = max(1, int(np.ceil(paso / np.degrees(dsm.res / max(g.radio, 1)))))
    sub = min(sub, 8)
    cmax = np.full(naz, -np.inf)
    dmax = np.zeros(naz)
    sindato = np.zeros(naz, bool)
    objeto = np.zeros(naz, bool)

    def barrido(radios_, desfase):
        cm = np.full(naz, -np.inf); dm = np.zeros(naz); sd = np.zeros(naz, bool); ob = np.zeros(naz, bool)
        for k in range(sub):
            a = np.radians(az + desfase + (k + 0.5) / sub * paso - paso / 2)
            X = g.x + np.sin(a)[:, None] * radios_[None, :]
            Y = g.y + np.cos(a)[:, None] * radios_[None, :]
            z = dsm.muestrear(X.ravel(), Y.ravel(), bilineal=False).reshape(X.shape)
            sd |= np.isnan(z).mean(1) > 0.25
            zz = np.where(np.isnan(z), -np.inf, z)
            i = np.argmax(zz, 1)
            v = zz[np.arange(naz), i]
            mejor = v > cm
            cm[mejor] = v[mejor]; dm[mejor] = radios_[i[mejor]]
            if dtm is not None:
                t = dtm.muestrear(X.ravel(), Y.ravel(), bilineal=False).reshape(X.shape)
                h = z - t
                # objeto que invade la cota de la pluma
                inv = (z > cota_pluma - g.margen) & (h > umbral_objeto)
                ob |= inv.any(1)
        return cm, dm, sd, ob

    cmax, dmax, sindato, objeto = barrido(radios, 0.0)
    if g.contrapluma > g.radio_mastil:
        rc = np.arange(g.radio_mastil, g.contrapluma + dr, dr)
        cm2, dm2, sd2, ob2 = barrido(rc, 180.0)
        mejor = cm2 > cmax
        cmax[mejor] = cm2[mejor]; dmax[mejor] = -dm2[mejor]   # negativo = lado contrapluma
        sindato |= sd2; objeto |= ob2
    choca = cmax > cota_pluma - g.margen
    sect = np.zeros(naz, np.uint8)
    sect[choca] = 1
    sect[choca & objeto] = 2
    sect[~choca & sindato] = 3
    libre = ~choca
    giro = _arco_libre_max(libre) * paso
    extra360 = float(max(0.0, np.nanmax(cmax[np.isfinite(cmax)]) + g.margen - cota_pluma)) if np.isfinite(cmax).any() else 0.0
    extra_giro, ruta = None, None
    if g.az_desde is not None and g.az_hasta is not None:
        i0 = int(round((g.az_desde % 360) / paso)) % naz
        i1 = int(round((g.az_hasta % 360) / paso)) % naz
        horario = np.arange(i0, i0 + ((i1 - i0) % naz) + 1) % naz
        anti = np.arange(i1, i1 + ((i0 - i1) % naz) + 1) % naz
        e_h = float(max(0.0, np.max(cmax[horario]) + g.margen - cota_pluma))
        e_a = float(max(0.0, np.max(cmax[anti]) + g.margen - cota_pluma))
        if e_h <= e_a:
            extra_giro, ruta = e_h, "horario"
        else:
            extra_giro, ruta = e_a, "antihorario"
    # mástil
    rm = np.arange(0, g.radio_mastil + dr, dr)
    aa = np.radians(np.arange(0, 360, 10))
    X = g.x + np.sin(aa)[:, None] * rm[None, :]
    Y = g.y + np.cos(aa)[:, None] * rm[None, :]
    zm = dsm.muestrear(X.ravel(), Y.ravel(), bilineal=False)
    obst = float(np.nanmax(zm) - base) if np.isfinite(zm).any() else 0.0
    return ResultadoGrua(g, base, cota_pluma, giro, bool(libre.all()), extra360, extra_giro, ruta,
                         sect, cmax, dmax, max(0.0, obst), paso)


def _arco_libre_max(libre: np.ndarray) -> int:
    if libre.all():
        return len(libre)
    if not libre.any():
        return 0
    # rotar para empezar en un sector ocupado y contar corridas
    k = int(np.argmin(libre))
    l = np.roll(libre, -k)
    mejor = run = 0
    for v in l:
        run = run + 1 if v else 0
        mejor = max(mejor, run)
    return mejor


def lineas_quiebre(dtm: Rejilla, angulo=12.0, pend_min=20.0, largo_min=4.0, max_lado=2000, max_puntos=300_000, suave=0.0):
    """Bordes del terreno, como en Cyclone 3DR: crestas (arriba del talud, donde la pendiente
    empieza a crecer) y pies (abajo, donde vuelve a aplanarse).

    Se mide cuánto cambia la pendiente al bajar por el terreno. Si cambia más de `angulo` grados en
    unos 2 m y el lado empinado tiene más de `pend_min` grados, es un borde. Se adelgaza a una celda
    de ancho y se botan los trozos de menos de `largo_min` metros.
    Devuelve {"cresta": [[x,y,z]...], "pie": [[x,y,z]...], "res": m}."""
    from scipy import ndimage
    d = dtm.data
    f = max(1, int(np.ceil(max(d.shape) / max_lado)))
    res = dtm.res * f
    if f > 1:
        d = d[::f, ::f]
    ok = np.isfinite(d)
    if ok.sum() < 25:
        return {"cresta": [], "pie": [], "res": res}
    # cotas en float64 y relativas a la mediana; los vacíos se rellenan con el vecino más cercano
    z = d.astype(np.float64) - float(np.nanmedian(d))
    if not ok.all():
        idx = ndimage.distance_transform_edt(~ok, return_distances=False, return_indices=True)
        z = z[tuple(idx)]
    z = ndimage.gaussian_filter(z, sigma=max(1.0, (0.6 + suave) / res))
    gy, gx = np.gradient(z, res)            # filas crecen hacia el sur
    gy = -gy                                # derivada hacia el norte
    g = np.hypot(gx, gy)
    theta = np.degrees(np.arctan(g))
    ty, tx = np.gradient(ndimage.gaussian_filter(theta, sigma=max(1.0, 0.6 / res)), res)
    ty = -ty
    with np.errstate(invalid="ignore", divide="ignore"):
        ux, uy = -gx / g, -gy / g           # dirección cuesta abajo
    ux = np.nan_to_num(ux); uy = np.nan_to_num(uy)
    k = (tx * ux + ty * uy) * 2.0           # grados de cambio de pendiente en ~2 m de bajada
    vecina = ndimage.maximum_filter(theta, size=max(3, int(round(2.0 / res)) | 1))
    # adelgazar: máximo de |k| comparado con las dos celdas vecinas en la dirección de bajada
    ak = np.abs(k)
    di = np.rint(-uy).astype(int); dj = np.rint(ux).astype(int)   # fila crece hacia el sur
    nf, nc = ak.shape
    ii, jj = np.indices(ak.shape)
    a = ak[np.clip(ii + di, 0, nf - 1), np.clip(jj + dj, 0, nc - 1)]
    b = ak[np.clip(ii - di, 0, nf - 1), np.clip(jj - dj, 0, nc - 1)]
    base = ok & (ak >= angulo) & (vecina >= pend_min) & (ak >= a) & (ak >= b)
    borde = ndimage.binary_erosion(ok, iterations=2)
    base &= borde
    out = {"res": res}
    xs = dtm.x0 + (np.arange(nc) + 0.5) * res
    ys = dtm.y0 - (np.arange(nf) + 0.5) * res
    for nombre, m in (("cresta", base & (k > 0)), ("pie", base & (k < 0))):
        lab, n = ndimage.label(m, structure=np.ones((3, 3)))
        if n:
            tam = ndimage.sum(m, lab, index=np.arange(1, n + 1))
            vale = np.zeros(n + 1, bool); vale[1:] = tam * res >= largo_min
            m = vale[lab]
        r, c = np.nonzero(m)
        if len(r) > max_puntos // 2:
            s = np.linspace(0, len(r) - 1, max_puntos // 2).astype(int); r, c = r[s], c[s]
        zz = z[r, c] + float(np.nanmedian(d)) if suave else d[r, c]
        out[nombre] = np.column_stack([xs[c], ys[r], zz]).tolist()
    return out
