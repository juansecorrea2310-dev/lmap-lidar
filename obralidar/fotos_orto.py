"""Motor propio de ortofotos de LMap LiDAR (sin programas externos).

Para fotos cenitales de drones DJI (Mini, Air, Mavic, Phantom, Matrice…):
  1. Lee de cada foto el GPS, la altura relativa, el rumbo del gimbal y el lente (EXIF + XMP de DJI).
  2. Busca puntos homólogos entre fotos vecinas (SIFT + RANSAC, OpenCV).
  3. Ajuste global por mínimos cuadrados: cada foto recibe una transformación de semejanza
     (escala, giro, traslación) que hace coincidir los puntos homólogos y respeta el GPS.
  4. Arma el mosaico por bloques, con mezcla suave ponderada hacia el centro de cada foto,
     y lo guarda como GeoTIFF en el sistema de coordenadas de la obra.

Supone terreno aproximadamente plano dentro de cada foto (adecuado para obra con relieve moderado).
"""
from __future__ import annotations

import math
import os
import re
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}


class CanceladoOrto(Exception):
    pass


# ============================================================================ metadatos
@dataclass
class Foto:
    ruta: str
    ancho: int
    alto: int
    lat: float
    lon: float
    alt_rel: float | None       # altura sobre el despegue (DJI)
    yaw: float                  # rumbo del gimbal (0 = norte, horario)
    pitch: float | None
    f35: float | None           # focal equivalente 35 mm
    x: float = 0.0              # posición proyectada
    y: float = 0.0
    gsd0: float = 0.0           # tamaño de píxel estimado (m)
    params: np.ndarray = field(default=None, repr=False)   # a, b, tx, ty
    kp: np.ndarray = field(default=None, repr=False)
    des: np.ndarray = field(default=None, repr=False)
    escala_kp: float = 1.0
    enlaces: int = 0


_RX = {k: re.compile(rb'drone-dji:' + k.encode() + rb'(?:="|>)\s*([+-]?[0-9.]+)')
       for k in ("RelativeAltitude", "AbsoluteAltitude", "GimbalYawDegree", "GimbalPitchDegree", "FlightYawDegree")}


def _xmp(raw, k):
    m = _RX[k].search(raw)
    return float(m.group(1)) if m else None


def leer_foto(ruta) -> Foto | None:
    from PIL import Image
    with Image.open(ruta) as im:
        w, h = im.size
        ex = im.getexif()
        gps = ex.get_ifd(0x8825)
        sub = ex.get_ifd(0x8769)
        orient = ex.get(274, 1)
    if not gps or 2 not in gps or 4 not in gps:
        return None

    def dms(v, ref):
        d = float(v[0]) + float(v[1]) / 60 + float(v[2]) / 3600
        return -d if ref in ("S", "W") else d
    lat, lon = dms(gps[2], gps.get(1, "N")), dms(gps[4], gps.get(3, "E"))
    with open(ruta, "rb") as fh:
        raw = fh.read(600_000)
    yaw = _xmp(raw, "GimbalYawDegree")
    if yaw is None:
        yaw = _xmp(raw, "FlightYawDegree")
    f35 = sub.get(41989)
    if not f35 and sub.get(37386):
        f35 = float(sub.get(37386)) * 5.6     # aproximación para sensores 1/2.3"–1"
    if orient in (6, 8):
        w, h = h, w
    return Foto(str(ruta), w, h, lat, lon, _xmp(raw, "RelativeAltitude"), yaw if yaw is not None else 0.0,
                _xmp(raw, "GimbalPitchDegree"), float(f35) if f35 else None)


def listar(carpeta, excluir=()):
    """Fotos de la carpeta, sin las que la usuaria quitó (por nombre de archivo)."""
    excl = set(excluir or ())
    return sorted(str(p) for p in Path(carpeta).iterdir() if p.suffix.lower() in EXT and p.is_file() and p.name not in excl)


# ============================================================================ geometría
def _semejanza_inicial(f: Foto):
    """Parámetros (a, b, tx, ty): X = a·u' − b·w' + tx ;  Y = b·u' + a·w' + ty,
    con u' = u − ancho/2 (derecha) y w' = alto/2 − v (arriba)."""
    psi = math.radians(f.yaw or 0.0)
    return np.array([f.gsd0 * math.cos(psi), -f.gsd0 * math.sin(psi), f.x, f.y])


def a_terreno(p, u, v, ancho, alto):
    a, b, tx, ty = p
    uu = np.asarray(u, float) - ancho / 2
    ww = alto / 2 - np.asarray(v, float)
    return a * uu - b * ww + tx, b * uu + a * ww + ty


def esquinas(f: Foto, p=None):
    p = f.params if p is None else p
    u = np.array([0, f.ancho, f.ancho, 0]); v = np.array([0, 0, f.alto, f.alto])
    return np.stack(a_terreno(p, u, v, f.ancho, f.alto), 1)


# ============================================================================ proceso
def procesar(carpeta, salida, crs=None, gsd_salida=None, lado_proceso=1600, max_fotos=None,
             progreso=None, cancelar=None, log=print, excluir=()):
    """Genera la ortofoto. Devuelve dict con ruta, resolución, estadísticas."""
    import cv2
    from pyproj import CRS, Transformer
    prog = progreso or (lambda f, m: None)
    canc = cancelar or (lambda: False)
    cv2.setNumThreads(max(1, (os.cpu_count() or 2)))
    t0 = time.time()

    # ---- 1. metadatos
    rutas = listar(carpeta, excluir)
    if max_fotos:
        rutas = rutas[:max_fotos]
    fotos, sin_gps, oblicuas = [], 0, 0
    for i, r in enumerate(rutas):
        try:
            f = leer_foto(r)
        except Exception:
            f = None
        if f is None:
            sin_gps += 1
            continue
        if f.pitch is not None and f.pitch > -65:   # foto oblicua: no sirve para ortofoto
            oblicuas += 1
            continue
        fotos.append(f)
        if i % 20 == 0:
            prog(0.02 * i / max(len(rutas), 1), f"Leyendo fotos… {i}/{len(rutas)}")
    log(f"{len(rutas)} fotos · {len(fotos)} cenitales con GPS · {sin_gps} sin GPS · {oblicuas} oblicuas descartadas")
    if len(fotos) < 2:
        raise ValueError("Se necesitan al menos 2 fotos cenitales con GPS")

    lat0 = float(np.mean([f.lat for f in fotos])); lon0 = float(np.mean([f.lon for f in fotos]))
    if crs is None:
        crs = CRS.from_epsg((32600 if lat0 >= 0 else 32700) + int((lon0 + 180) // 6) + 1).to_wkt()
    tr = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    for f in fotos:
        f.x, f.y = tr.transform(f.lon, f.lat)
        h = f.alt_rel if f.alt_rel and f.alt_rel > 2 else 80.0
        f35 = f.f35 or 24.0
        f.gsd0 = h * 43.27 / (f35 * math.hypot(f.ancho, f.alto))
        f.params = _semejanza_inicial(f)
    gsd_nat = float(np.median([f.gsd0 for f in fotos]))
    log(f"Tamaño de píxel estimado en las fotos: {gsd_nat*100:.1f} cm")

    # ---- 2. puntos característicos
    sift = cv2.SIFT_create(nfeatures=5000, contrastThreshold=0.02)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))

    def detectar(f: Foto):
        if canc():
            return
        im = cv2.imread(f.ruta, cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION)
        if im is None:
            return
        if im.shape[1] != f.ancho:   # orientación EXIF
            im = cv2.rotate(im, cv2.ROTATE_90_CLOCKWISE)
        s = min(1.0, lado_proceso / max(im.shape))
        if s < 1:
            im = cv2.resize(im, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        im = clahe.apply(im)
        kp, des = sift.detectAndCompute(im, None)
        f.kp = np.array([k.pt for k in kp], np.float32) / s if kp else np.zeros((0, 2), np.float32)
        f.des = des
        f.escala_kp = s

    hechos = 0
    with ThreadPoolExecutor(max_workers=max(1, min(8, (os.cpu_count() or 2)))) as ex:
        for _ in ex.map(detectar, fotos):
            hechos += 1
            if canc():
                raise CanceladoOrto()
            prog(0.02 + 0.25 * hechos / len(fotos), f"Analizando fotos… {hechos}/{len(fotos)}")

    # ---- 3. pares vecinos y emparejamiento
    centros = np.array([[f.x, f.y] for f in fotos])
    huella = np.array([max(f.ancho, f.alto) * f.gsd0 for f in fotos])
    pares = []
    for i in range(len(fotos)):
        d = np.hypot(*(centros - centros[i]).T)
        cand = [j for j in np.argsort(d)[1:14] if j > i and d[j] < 0.95 * (huella[i] + huella[j]) / 2]
        pares += [(i, int(j)) for j in cand]
    flann = cv2.FlannBasedMatcher(dict(algorithm=1, trees=5), dict(checks=48))
    enlaces = []   # (i, j, pts_i (n,2), pts_j (n,2))

    def emparejar(par):
        i, j = par
        a, b = fotos[i], fotos[j]
        if a.des is None or b.des is None or len(a.kp) < 20 or len(b.kp) < 20:
            return None
        m = flann.knnMatch(a.des, b.des, k=2)
        buenos = [x[0] for x in m if len(x) == 2 and x[0].distance < 0.75 * x[1].distance]
        if len(buenos) < 20:
            return None
        pa = a.kp[[g.queryIdx for g in buenos]]; pb = b.kp[[g.trainIdx for g in buenos]]
        M, inl = cv2.estimateAffinePartial2D(pb, pa, method=cv2.RANSAC,
                                             ransacReprojThreshold=4.0 / min(a.escala_kp, 1.0), maxIters=4000, confidence=0.995)
        if M is None or inl is None or inl.sum() < 18:
            return None
        inl = inl.ravel().astype(bool)
        # coherencia con el GPS: el giro y la escala relativos deben parecerse a los esperados
        giro = math.degrees(math.atan2(M[1, 0], M[0, 0]))
        esc = math.hypot(M[0, 0], M[1, 0])
        esp_giro = (b.yaw - a.yaw + 180) % 360 - 180
        dif = (giro + esp_giro + 180) % 360 - 180   # en píxeles el eje v va hacia abajo
        if abs(dif) > 25 or not (0.6 < esc * a.gsd0 / b.gsd0 < 1.6):
            return None
        pa, pb = pa[inl], pb[inl]
        # descartar puntos en los bordes (distorsión del lente, sobre todo en gran angular)
        ra = np.hypot((pa[:, 0] - a.ancho / 2) / (a.ancho / 2), (pa[:, 1] - a.alto / 2) / (a.alto / 2))
        rb = np.hypot((pb[:, 0] - b.ancho / 2) / (b.ancho / 2), (pb[:, 1] - b.alto / 2) / (b.alto / 2))
        cen = (ra < 0.85) & (rb < 0.85)
        if cen.sum() >= 12:
            pa, pb = pa[cen], pb[cen]
        if len(pa) > 160:
            s = np.random.default_rng(i * 7919 + j).choice(len(pa), 160, replace=False)
            pa, pb = pa[s], pb[s]
        return (i, j, pa.astype(np.float64), pb.astype(np.float64))

    hechos = 0
    with ThreadPoolExecutor(max_workers=max(1, min(8, (os.cpu_count() or 2)))) as ex:
        for r in ex.map(emparejar, pares):
            hechos += 1
            if r is not None:
                enlaces.append(r)
            if canc():
                raise CanceladoOrto()
            if hechos % 10 == 0:
                prog(0.27 + 0.25 * hechos / max(len(pares), 1), f"Uniendo fotos vecinas… {hechos}/{len(pares)}")
    for i, j, *_ in enlaces:
        fotos[i].enlaces += 1; fotos[j].enlaces += 1
    log(f"{len(pares)} pares vecinos revisados · {len(enlaces)} unidos")
    if not enlaces:
        log("Ninguna foto se pudo unir por imagen: se usará solo el GPS (precisión baja)")

    # ---- 3b. orientación y escala reales a partir del movimiento de la imagen vs. el GPS
    #      (el rumbo guardado por algunos DJI no coincide con la imagen; el lente puede variar)
    _calibrar_rumbo_escala(fotos, enlaces, log)
    gsd_nat = float(np.median([f.gsd0 for f in fotos]))

    # ---- 4. ajuste global (mínimos cuadrados dispersos)
    prog(0.53, "Ajustando todas las fotos a la vez…")
    sig_gps = 2.5
    sig_tie = 2.0 * gsd_nat
    sig_ab = 0.02 * gsd_nat
    params = _ajustar(fotos, enlaces, sig_gps, sig_tie, sig_ab)
    resid = _residuos(fotos, enlaces, params)
    if len(resid):
        lim = max(4 * sig_tie, 3 * float(np.median(resid)) * 1.4826)
        if (resid > lim).any():   # segunda pasada sin puntos malos
            enlaces = _filtrar(fotos, enlaces, params, lim)
            params = _ajustar(fotos, enlaces, sig_gps, sig_tie, sig_ab)
            resid = _residuos(fotos, enlaces, params)
    for k, f in enumerate(fotos):
        f.params = params[4 * k:4 * k + 4]
    rms = float(np.sqrt(np.mean(resid ** 2))) if len(resid) else float("nan")
    desp = np.array([math.hypot(f.params[2] - f.x, f.params[3] - f.y) for f in fotos])
    log(f"Error medio entre fotos: {rms*100:.1f} cm · corrección media del GPS: {np.mean(desp):.2f} m")

    # ---- 5. mosaico por bloques
    if canc():
        raise CanceladoOrto()
    g = float(gsd_salida) if gsd_salida else round(max(gsd_nat, 0.01) * 1.05, 3)
    todas = np.vstack([esquinas(f) for f in fotos])
    x0 = math.floor(todas[:, 0].min() / g) * g; x1 = math.ceil(todas[:, 0].max() / g) * g
    y0 = math.floor(todas[:, 1].min() / g) * g; y1 = math.ceil(todas[:, 1].max() / g) * g
    ncol, nfil = int(round((x1 - x0) / g)), int(round((y1 - y0) / g))
    while ncol * nfil > 1.2e9:     # límite de tamaño
        g *= 1.25
        ncol, nfil = int(round((x1 - x0) / g)), int(round((y1 - y0) / g))
    log(f"Mosaico: {ncol}×{nfil} px a {g*100:.1f} cm/px")
    reducir = 1
    for r in (8, 4, 2):
        if g >= gsd_nat * r * 0.95:
            reducir = r
            break
    flag = {1: cv2.IMREAD_COLOR, 2: cv2.IMREAD_REDUCED_COLOR_2, 4: cv2.IMREAD_REDUCED_COLOR_4, 8: cv2.IMREAD_REDUCED_COLOR_8}[reducir]
    cache: OrderedDict = OrderedDict()

    def imagen(k):
        if k in cache:
            cache.move_to_end(k)
            return cache[k]
        f = fotos[k]
        im = cv2.imread(f.ruta, flag | cv2.IMREAD_IGNORE_ORIENTATION)
        if im.shape[1] * reducir < f.ancho * 0.9:
            im = cv2.rotate(im, cv2.ROTATE_90_CLOCKWISE)
        cache[k] = im
        if len(cache) > 18:
            cache.popitem(last=False)
        return im

    cajas = []
    for f in fotos:
        c = esquinas(f)
        cajas.append((c[:, 0].min(), c[:, 0].max(), c[:, 1].min(), c[:, 1].max()))
    import rasterio
    from rasterio.transform import from_origin
    from rasterio.windows import Window
    T = 2048
    Path(salida).parent.mkdir(parents=True, exist_ok=True)
    perfil = dict(driver="GTiff", width=ncol, height=nfil, count=4, dtype="uint8", crs=crs,
                  transform=from_origin(x0, y1, g, g), tiled=True, blockxsize=512, blockysize=512,
                  compress="deflate", BIGTIFF="IF_SAFER", photometric="RGB")
    total_bloques = math.ceil(ncol / T) * math.ceil(nfil / T)
    hecho = 0
    with rasterio.open(salida, "w", **perfil) as dst:
        dst.colorinterp = [rasterio.enums.ColorInterp.red, rasterio.enums.ColorInterp.green,
                           rasterio.enums.ColorInterp.blue, rasterio.enums.ColorInterp.alpha]
        for r0 in range(0, nfil, T):
            for c0 in range(0, ncol, T):
                if canc():
                    raise CanceladoOrto()
                h, w = min(T, nfil - r0), min(T, ncol - c0)
                bx0, bx1 = x0 + c0 * g, x0 + (c0 + w) * g
                by1, by0 = y1 - r0 * g, y1 - (r0 + h) * g
                acc = np.zeros((h, w, 3), np.float32)
                peso = np.zeros((h, w), np.float32)
                for k, (cx0, cx1, cy0, cy1) in enumerate(cajas):
                    if cx1 < bx0 or cx0 > bx1 or cy1 < by0 or cy0 > by1:
                        continue
                    f = fotos[k]
                    a, b, tx, ty = f.params
                    det = a * a + b * b
                    # (X, Y) del píxel (c, r) del bloque
                    # u' = ( a·dX + b·dY)/det ; w' = (−b·dX + a·dY)/det ; u = u' + W/2 ; v = H/2 − w'
                    # X = bx0 + (c+0.5)g ; Y = by1 − (r+0.5)g
                    au, bu = a / det, b / det
                    m = np.array([
                        [au * g, -bu * g, au * (bx0 + 0.5 * g - tx) + bu * (by1 - 0.5 * g - ty) + f.ancho / 2],
                        [bu * g, au * g, f.alto / 2 - (-bu * (bx0 + 0.5 * g - tx) + au * (by1 - 0.5 * g - ty))],
                    ], np.float64)
                    # fila 2: v = H/2 − w' con w' = (−b dX + a dY)/det ; dX = X−tx, dY = Y−ty
                    # ∂v/∂c = −(−b g)/det = b g/det ; ∂v/∂r = −(a·(−g))/det = a g/det
                    src = imagen(k)
                    mr = m / reducir
                    parche = cv2.warpAffine(src, mr, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_CONSTANT,
                                            borderValue=(0, 0, 0))
                    cc, rr = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
                    uu = m[0, 0] * cc + m[0, 1] * rr + m[0, 2]
                    vv = m[1, 0] * cc + m[1, 1] * rr + m[1, 2]
                    du = (uu - f.ancho / 2) / (f.ancho / 2); dv = (vv - f.alto / 2) / (f.alto / 2)
                    wgt = np.clip(1 - du * du, 0, 1) * np.clip(1 - dv * dv, 0, 1)
                    wgt = wgt ** 3
                    wgt[(np.abs(du) >= 0.985) | (np.abs(dv) >= 0.985)] = 0
                    if not wgt.any():
                        continue
                    acc += parche.astype(np.float32) * wgt[..., None]
                    peso += wgt
                hay = peso > 0
                out = np.zeros((h, w, 4), np.uint8)
                out[hay, :3] = np.clip(acc[hay] / peso[hay, None], 0, 255).astype(np.uint8)[:, ::-1]  # BGR → RGB
                out[hay, 3] = 255
                dst.write(np.transpose(out, (2, 0, 1)), window=Window(c0, r0, w, h))
                hecho += 1
                prog(0.55 + 0.43 * hecho / total_bloques, f"Armando ortofoto… bloque {hecho}/{total_bloques}")
    unidas = sum(1 for f in fotos if f.enlaces > 0)
    res = {"ruta": str(salida), "gsd": g, "fotos": len(fotos), "unidas": unidas, "pares": len(enlaces),
           "rms_cm": rms * 100 if np.isfinite(rms) else None, "correccion_gps_m": float(np.mean(desp)),
           "crs": crs, "segundos": time.time() - t0, "ancho": ncol, "alto": nfil}
    prog(1.0, "Ortofoto lista")
    log(f"Listo en {res['segundos']:.0f} s · {unidas}/{len(fotos)} fotos unidas por imagen")
    return res


def _calibrar_rumbo_escala(fotos, enlaces, log=print):
    import cv2
    est_yaw = [[] for _ in fotos]
    ratios = []
    for i, j, pa, pb in enlaces:
        M, _ = cv2.estimateAffinePartial2D(pb.astype(np.float32), pa.astype(np.float32), method=cv2.LMEDS)
        if M is None:
            continue
        fi, fj = fotos[i], fotos[j]
        dE, dN = fj.x - fi.x, fj.y - fi.y
        dist = math.hypot(dE, dN)
        if dist < 3.0:
            continue
        c = M @ np.array([fj.ancho / 2, fj.alto / 2, 1.0])
        du, dup = c[0] - fi.ancho / 2, fi.alto / 2 - c[1]
        pix = math.hypot(du, dup)
        if pix < 20:
            continue
        rumbo_gps = math.atan2(dE, dN)
        ang_cam = math.atan2(du, dup)
        est_yaw[i].append(rumbo_gps - ang_cam)
        # lo mismo visto desde la foto j
        Mi = cv2.invertAffineTransform(M)
        c2 = Mi @ np.array([fi.ancho / 2, fi.alto / 2, 1.0])
        du2, dup2 = c2[0] - fj.ancho / 2, fj.alto / 2 - c2[1]
        est_yaw[j].append(math.atan2(-dE, -dN) - math.atan2(du2, dup2))
        ratios.append(dist / (pix * fi.gsd0))
    corr = []
    for f, e in zip(fotos, est_yaw):
        if e:
            ang = math.degrees(math.atan2(np.mean(np.sin(e)), np.mean(np.cos(e))))
            corr.append(((ang - f.yaw + 180) % 360) - 180)
            f.yaw = ang
    if corr:
        off = float(np.median(corr))
        for f, e in zip(fotos, est_yaw):
            if not e:
                f.yaw = f.yaw + off
        if abs(off) > 2:
            log(f"Rumbo corregido con el recorrido del GPS: {off:+.1f}° respecto al guardado en las fotos")
    if len(ratios) >= 3:
        k = float(np.median(ratios))
        if 0.5 < k < 2.0 and abs(k - 1) > 0.03:
            for f in fotos:
                f.gsd0 *= k
            log(f"Escala del lente ajustada con el GPS: ×{k:.3f}")
    for f in fotos:
        f.params = _semejanza_inicial(f)


def _ajustar(fotos, enlaces, sig_gps, sig_tie, sig_ab):
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import lsqr
    filas, cols, vals, rhs = [], [], [], []
    fila = 0

    def ec(coefs, valor, peso):
        nonlocal fila
        for c, v in coefs:
            filas.append(fila); cols.append(c); vals.append(v * peso)
        rhs.append(valor * peso)
        fila += 1

    n = len(fotos)
    escala_x = 1.0
    for k, f in enumerate(fotos):
        a0, b0, _, _ = _semejanza_inicial(f)
        ec([(4 * k + 2, 1.0)], f.x, 1 / sig_gps)
        ec([(4 * k + 3, 1.0)], f.y, 1 / sig_gps)
        ec([(4 * k + 0, 1.0)], a0, 1 / sig_ab)
        ec([(4 * k + 1, 1.0)], b0, 1 / sig_ab)
    for i, j, pa, pb in enlaces:
        fi, fj = fotos[i], fotos[j]
        ui = pa[:, 0] - fi.ancho / 2; wi = fi.alto / 2 - pa[:, 1]
        uj = pb[:, 0] - fj.ancho / 2; wj = fj.alto / 2 - pb[:, 1]
        # cada par pesa como ~8 puntos, para que miles de puntos no dominen al GPS y a la escala
        pt = 1 / sig_tie / math.sqrt(max(len(ui) / 8.0, 1.0))
        for k in range(len(ui)):
            # X_i − X_j = 0
            ec([(4 * i, ui[k]), (4 * i + 1, -wi[k]), (4 * i + 2, 1.0),
                (4 * j, -uj[k]), (4 * j + 1, wj[k]), (4 * j + 2, -1.0)], 0.0, pt)
            # Y_i − Y_j = 0
            ec([(4 * i, wi[k]), (4 * i + 1, ui[k]), (4 * i + 3, 1.0),
                (4 * j, -wj[k]), (4 * j + 1, -uj[k]), (4 * j + 3, -1.0)], 0.0, pt)
    A = coo_matrix((vals, (filas, cols)), shape=(fila, 4 * n)).tocsr()
    # centrar traslaciones para mejor condicionamiento
    x0 = np.array([v for f in fotos for v in _semejanza_inicial(f)])
    r = np.array(rhs) - A @ x0
    # escalar columnas: los coeficientes de escala/giro (×píxeles) y de traslación difieren en órdenes de magnitud
    from scipy.sparse import diags
    norma = np.sqrt(np.asarray(A.multiply(A).sum(0)).ravel())
    norma[norma == 0] = 1.0
    D = diags(1.0 / norma)
    sol = lsqr(A @ D, r, atol=1e-14, btol=1e-14, conlim=1e12, iter_lim=50000)[0]
    return x0 + D @ sol


def _residuos(fotos, enlaces, params):
    out = []
    for i, j, pa, pb in enlaces:
        Xi = np.stack(a_terreno(params[4 * i:4 * i + 4], pa[:, 0], pa[:, 1], fotos[i].ancho, fotos[i].alto), 1)
        Xj = np.stack(a_terreno(params[4 * j:4 * j + 4], pb[:, 0], pb[:, 1], fotos[j].ancho, fotos[j].alto), 1)
        out.append(np.hypot(*(Xi - Xj).T))
    return np.concatenate(out) if out else np.zeros(0)


def _filtrar(fotos, enlaces, params, lim):
    nuevos = []
    for i, j, pa, pb in enlaces:
        Xi = np.stack(a_terreno(params[4 * i:4 * i + 4], pa[:, 0], pa[:, 1], fotos[i].ancho, fotos[i].alto), 1)
        Xj = np.stack(a_terreno(params[4 * j:4 * j + 4], pb[:, 0], pb[:, 1], fotos[j].ancho, fotos[j].alto), 1)
        ok = np.hypot(*(Xi - Xj).T) <= lim
        if ok.sum() >= 8:
            nuevos.append((i, j, pa[ok], pb[ok]))
    return nuevos
