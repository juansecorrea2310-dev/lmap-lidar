"""Fotogrametría integrada de LMap LiDAR (COLMAP como librería, sin programas externos).

Fotos de dron DJI  →  reconstrucción 3D (posición y orientación exacta de cada foto, lente calibrado)
                   →  georreferenciación con el GPS de las fotos (en el sistema de la obra, p. ej. CTM12)
                   →  modelo de superficie (DSM) a partir de la nube de puntos
                   →  ortofoto verdadera: cada píxel se proyecta sobre el DSM y se toma de la foto más vertical.

Funciona en terreno con pendiente (cada punto del terreno usa su propia altura).
"""
from __future__ import annotations

import math
import os
import shutil
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np

from .fotos_orto import CanceladoOrto, leer_foto, listar

CALIDAD = {   # lado máximo de imagen para buscar puntos, número de puntos por foto
    0: (1600, 6000),
    1: (2400, 9000),
    2: (3200, 12000),
}


def _altitud_gps(ruta):
    from PIL import Image
    with Image.open(ruta) as im:
        g = im.getexif().get_ifd(0x8825)
    try:
        a = float(g.get(6, 0.0))
        return -a if g.get(5, 0) == 1 else a
    except Exception:
        return 0.0


def procesar(carpeta, salida_orto, salida_dsm=None, crs=None, nivel=1, gsd_salida=None, trabajo=None,
             progreso=None, cancelar=None, log=print, reusar=False, excluir=(), mapa=None):
    import pycolmap
    from pyproj import CRS, Transformer
    prog = progreso or (lambda f, m: None)
    canc = cancelar or (lambda: False)
    t0 = time.time()
    carpeta = Path(carpeta)
    trabajo = Path(trabajo or (Path(salida_orto).parent / (Path(salida_orto).stem + "_trabajo")))
    previo = reusar and (trabajo / "sparse" / "0" / "images.bin").exists()
    if not previo:
        shutil.rmtree(trabajo, ignore_errors=True)
    trabajo.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------------- fotos
    prog(0.01, "Leyendo fotos…")
    fotos = {}
    if excluir:
        log(f"{len(set(excluir))} fotos quitadas a mano no se usan")
    for r in listar(carpeta, excluir):
        try:
            f = leer_foto(r)
        except Exception:
            f = None
        if f is None or (f.pitch is not None and f.pitch > -60):
            continue
        fotos[Path(r).name] = f
    if len(fotos) < 3:
        raise ValueError("Se necesitan al menos 3 fotos cenitales con GPS")
    log(f"{len(fotos)} fotos cenitales con GPS")
    lat0 = float(np.mean([f.lat for f in fotos.values()])); lon0 = float(np.mean([f.lon for f in fotos.values()]))
    if crs is None:
        crs = CRS.from_epsg((32600 if lat0 >= 0 else 32700) + int((lon0 + 180) // 6) + 1).to_wkt()
    tr = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    gps = {}
    for n, f in fotos.items():
        x, y = tr.transform(f.lon, f.lat)
        gps[n] = np.array([x, y, _altitud_gps(f.ruta)])

    if canc():
        raise CanceladoOrto()
    lado, npts = CALIDAD.get(nivel, CALIDAD[1])
    db = trabajo / "fotos.db"
    nombres = sorted(fotos)
    from .vigia import vigilar
    estado = {n: 0 for n in nombres}      # 0 pendiente, 1 en proceso, 2 ubicada, 3 no ubicada

    def pub():
        if mapa:
            mapa([[round(float(gps[n][0]), 2), round(float(gps[n][1]), 2), estado[n]] for n in nombres])
    pub()
    N = len(nombres)

    if previo:
        rec = pycolmap.Reconstruction(trabajo / "sparse" / "0")
        log("Reutilizando reconstrucción previa")
    else:
        # ---------------------------------------------------------------- 1. puntos característicos
        prog(0.03, f"Buscando puntos en {len(nombres)} fotos…")
        ro = pycolmap.ImageReaderOptions(); ro.camera_model = "OPENCV"
        eo = pycolmap.FeatureExtractionOptions(); eo.max_image_size = lado; eo.sift.max_num_features = npts
        eo.num_threads = max(1, os.cpu_count() or 2)
        def av_ext(f, n):
            for k in nombres[:n]:
                estado[k] = 1
            pub(); prog(0.03 + 0.22 * f, f"Buscando puntos… {n}/{N} fotos")
        with vigilar(db, "select count(*) from keypoints", N, av_ext):
            pycolmap.extract_features(db, carpeta, image_names=nombres, camera_mode=pycolmap.CameraMode.AUTO,
                                      reader_options=ro, extraction_options=eo)
        log(f"Puntos extraídos en {time.time()-t0:.0f} s")
        if canc():
            raise CanceladoOrto()

        # ---------------------------------------------------------------- 2. emparejar fotos vecinas (por GPS)
        prog(0.25, "Emparejando fotos vecinas…")
        sp = pycolmap.SpatialPairingOptions(); sp.max_num_neighbors = 20
        sp.max_distance = 3.0 * float(np.median([max(f.ancho, f.alto) for f in fotos.values()]) *
                                      np.median([(f.alt_rel or 80) * 43.27 / ((f.f35 or 24) * math.hypot(f.ancho, f.alto))
                                                 for f in fotos.values()]))
        with vigilar(db, "select count(*) from two_view_geometries", N * 12,
                     lambda f, n: prog(0.25 + 0.15 * f, f"Emparejando fotos vecinas… {n:,} pares".replace(",", "."))):
            try:
                pycolmap.match_spatial(db, pairing_options=sp)
            except Exception as e:
                log(f"Emparejamiento por GPS no disponible ({e}); se usa secuencial")
                pycolmap.match_sequential(db)
        log(f"Fotos emparejadas en {time.time()-t0:.0f} s")
        if canc():
            raise CanceladoOrto()

        # ---------------------------------------------------------------- 3. reconstrucción 3D
        prog(0.40, "Reconstruyendo en 3D (posición de cada foto)…")
        io = pycolmap.IncrementalPipelineOptions()
        io.num_threads = max(1, os.cpu_count() or 2)
        io.use_prior_position = True
        io.multiple_models = True
        n_reg = [0]

        def siguiente():
            n_reg[0] += 1
            prog(0.40 + 0.30 * min(1.0, n_reg[0] / len(nombres)), f"Reconstruyendo en 3D… {n_reg[0]}/{len(nombres)} fotos")
        recs = pycolmap.incremental_mapping(db, carpeta, trabajo / "sparse", options=io, next_image_callback=siguiente)
        if not recs:
            raise RuntimeError("No se pudo reconstruir: revisa que las fotos tengan buen traslape (≥ 70 %)")
        rec = max(recs.values(), key=lambda r: r.num_reg_images())
        log(f"Reconstrucción: {rec.num_reg_images()} de {len(nombres)} fotos ubicadas, {rec.num_points3D()} puntos 3D "
            f"({time.time()-t0:.0f} s)")
        if canc():
            raise CanceladoOrto()

    ub = {im.name for im in rec.images.values() if getattr(im, "has_pose", True)}
    for k in nombres:
        estado[k] = 2 if k in ub else 3
    pub()

    # ---------------------------------------------------------------- 4. georreferenciar con el GPS
    prog(0.72, "Georreferenciando…")
    reg = list(rec.images.values())
    loc = np.array([gps[im.name] for im in reg])
    centro = loc.mean(0)
    rop = pycolmap.RANSACOptions(); rop.max_error = 6.0
    sim = pycolmap.align_reconstruction_to_locations(rec, [im.name for im in reg], loc - centro, 3, rop)
    if sim is None:
        raise RuntimeError("No se pudo georreferenciar con el GPS de las fotos")
    rec.transform(sim)
    xy = np.array([gps[im.name][:2] for im in reg]); xy = xy - xy.mean(0)
    ev = np.linalg.eigvalsh(np.cov(xy.T)) if len(xy) > 2 else np.array([0, 1])
    if ev[0] < 0.02 * ev[1]:
        log("Aviso: las fotos están casi en una sola línea. Para una ortofoto confiable vuela al menos 2 pasadas paralelas.")
    err = np.array([np.linalg.norm(im.projection_center() - (gps[im.name] - centro)) for im in reg])
    log(f"Ajuste al GPS: error mediano {np.median(err):.2f} m (precisión típica del GPS del dron)")

    # ---------------------------------------------------------------- 5. modelo de superficie (DSM)
    prog(0.75, "Creando el modelo del terreno…")
    pts, err_p, trk = [], [], []
    for p in rec.points3D.values():
        pts.append(p.xyz); err_p.append(p.error); trk.append(p.track.length())
    pts = np.array(pts) + centro; err_p = np.array(err_p); trk = np.array(trk)
    ok = (err_p < 2.0) & (trk >= 3)
    pts = pts[ok]
    gsd = float(np.median([_gsd_imagen(rec, im) for im in reg[:20]]))
    # control con los datos del dron (altura de vuelo y lente): si la reconstrucción da algo muy distinto, manda el dron
    ex = [f.alt_rel * 36.0 / (f.f35 * f.ancho) for f in fotos.values() if f.alt_rel and f.f35 and f.alt_rel > 5]
    if ex:
        gsd_ex = float(np.median(ex))
        if not (0.5 * gsd_ex < gsd < 2.0 * gsd_ex):
            log(f"Tamaño de píxel según el dron: {gsd_ex*100:.1f} cm (se usa en vez de {gsd*100:.1f} cm)")
            gsd = gsd_ex
    gsd_out = float(gsd_salida) if gsd_salida else round(gsd * 1.05, 3)
    # pisada de las fotos sobre el terreno (para recortar el mosaico)
    zref = float(np.median(pts[:, 2]))
    huellas = {im.image_id: _huella(rec, im, zref - centro[2]) + centro[:2] for im in reg}
    todas = np.vstack(list(huellas.values()))
    x0, x1 = todas[:, 0].min(), todas[:, 0].max()
    y0, y1 = todas[:, 1].min(), todas[:, 1].max()
    res_dsm = max(0.25, min(1.5, math.sqrt((x1 - x0) * (y1 - y0) / max(len(pts), 1)) * 0.6))
    # nube densa por correlación estéreo (cientos de miles de puntos por par de fotos)
    from .densa import nube_densa
    prog(0.76, "Calculando nube densa…")
    zlo, zhi = np.percentile(pts[:, 2], [0.5, 99.5])
    lado_d = {0: 1200, 1: 1600, 2: 2000}.get(nivel, 1600)
    dpts, dcol = nube_densa(rec, reg, carpeta, lado=lado_d, cancelar=canc, log=log,
                            progreso=lambda f, m: prog(0.76 + 0.10 * f, m),
                            zrango=(zlo - centro[2] - 15, zhi - centro[2] + 15))
    dpts = dpts.astype(np.float64) + centro
    log(f"Nube densa: {len(dpts):,} puntos".replace(",", "."))
    res_dsm = max(0.2, round(gsd * 8, 2)) if len(dpts) > 50 * len(pts) else res_dsm
    dsm, dx0, dy1 = _rejilla_densa(dpts, pts, x0, x1, y0, y1, res_dsm) if len(dpts) > 10 * len(pts) else \
        _rejilla_dsm(pts, x0, x1, y0, y1, res_dsm)
    mascara = getattr(_rejilla_densa, "mascara", None) if len(dpts) > 10 * len(pts) else None
    if salida_dsm and len(dpts):
        _guardar_nube(Path(salida_dsm).with_suffix(".laz"), dpts, dcol, crs)
    log(f"Modelo de superficie: {dsm.shape[1]}×{dsm.shape[0]} celdas de {res_dsm:.2f} m, "
        f"cotas {np.nanmin(dsm):.1f}–{np.nanmax(dsm):.1f} m")
    import rasterio
    from rasterio.transform import from_origin
    if salida_dsm:
        with rasterio.open(salida_dsm, "w", driver="GTiff", width=dsm.shape[1], height=dsm.shape[0], count=1,
                           dtype="float32", crs=crs, transform=from_origin(dx0, dy1, res_dsm, res_dsm),
                           nodata=-9999.0, compress="deflate") as ds:
            ds.write(np.where(np.isfinite(dsm), dsm, -9999).astype(np.float32), 1)

    # ---------------------------------------------------------------- 6. ortofoto verdadera
    from scipy import ndimage as _nd
    # superficie de proyección en dos capas:
    #  · base MUY suave (≈6 m): sigue cerros, taludes y la quebrada sin el ruido de la vegetación
    #  · detalle (≈1 m) solo donde el modelo es plano y consistente (tablero del puente, vías, losas,
    #    techos): ahí se respeta el borde y la estructura no sale corrida ni borrosa
    f = max(1, int(round(1.0 / res_dsm)))
    gruesa = dsm[::f, ::f]
    gruesa = _nd.median_filter(gruesa, size=7)
    gruesa = _nd.gaussian_filter(gruesa, sigma=6.0)
    dsm_orto = _nd.zoom(gruesa, (dsm.shape[0] / gruesa.shape[0], dsm.shape[1] / gruesa.shape[1]), order=1)
    dsm_orto = dsm_orto[:dsm.shape[0], :dsm.shape[1]]
    if dsm_orto.shape != dsm.shape:
        dsm_orto = np.pad(dsm_orto, ((0, dsm.shape[0] - dsm_orto.shape[0]), (0, dsm.shape[1] - dsm_orto.shape[1])), mode="edge")
    try:
        dsm_orto = _superficie_mixta(dsm, dsm_orto, res_dsm, log)
    except Exception as e:  # nunca frenar la ortofoto por esto
        log(f"(superficie de detalle omitida: {e})")
    info = _ortomosaico(rec, reg, carpeta, centro, dsm_orto, dx0, dy1, res_dsm, huellas, x0, x1, y0, y1, gsd, gsd_out,
                        salida_orto, crs, prog, canc, log, mascara=mascara)
    nube_laz = Path(salida_dsm).with_suffix(".laz") if salida_dsm else None
    res = {"ruta": str(salida_orto), "dsm": str(salida_dsm) if salida_dsm else None, "gsd": gsd_out,
           "nube": str(nube_laz) if nube_laz and nube_laz.exists() else None, "puntos_densos": int(len(dpts)),
           "fotos": len(nombres), "unidas": rec.num_reg_images(), "puntos": int(len(pts)),
           "error_gps_m": float(np.median(err)), "rms_cm": float(np.mean(err_p[ok])) * gsd * 100,
           "crs": crs, "segundos": time.time() - t0, **info}
    if not reusar:
        shutil.rmtree(trabajo, ignore_errors=True)
    prog(1.0, "Ortofoto lista")
    log(f"Listo en {res['segundos']/60:.1f} min")
    return res


# ============================================================================ apoyo
def _superficie_mixta(dsm, suave, res, log):
    """Usa el modelo detallado donde es plano y confiable; el resto, la superficie suave."""
    from scipy import ndimage as nd
    k = max(3, int(round(1.0 / res)) | 1)
    fino = nd.median_filter(dsm, size=k)
    v = max(3, int(round(1.4 / res)) | 1)
    m1 = nd.uniform_filter(fino, v); m2 = nd.uniform_filter(fino * fino, v)
    sd = np.sqrt(np.clip(m2 - m1 * m1, 0, None))
    plano = (sd < 0.20) & np.isfinite(fino)
    plano = nd.binary_opening(plano, iterations=2)
    lab, n = nd.label(plano)
    if n:
        area = nd.sum(plano, lab, index=np.arange(1, n + 1)) * res * res
        plano = np.isin(lab, np.flatnonzero(area >= 40) + 1)
    # solo donde de verdad cambia algo (estructura por encima/debajo de la base suave)
    # se extiende ~2 m más allá de la zona plana para que el borde (escalón) quede con la cota real
    plano = nd.binary_dilation(plano, iterations=max(1, int(round(2.0 / res))))
    w = nd.gaussian_filter(plano.astype(np.float32), sigma=max(1.0, 0.4 / res))
    log(f"Superficie de detalle en {plano.mean()*100:.0f}% del área (estructuras y zonas planas)")
    return w * fino + (1 - w) * suave


def _gsd_imagen(rec, im):
    cam = rec.cameras[im.camera_id]
    f = float(np.mean(cam.focal_length_x if hasattr(cam, "focal_length_x") else cam.params[0]))
    altura = abs(im.projection_center()[2] - np.median([p.xyz[2] for p in list(rec.points3D.values())[:5000]]))
    return altura / max(f, 1)


def _rayos(cam, uv):
    """Píxeles → rayos en el sistema de la cámara (sin distorsión)."""
    return np.c_[cam.cam_from_img(np.asarray(uv, float)), np.ones(len(uv))]


def _huella(rec, im, zplano):
    cam = rec.cameras[im.camera_id]
    w, h = cam.width, cam.height
    uv = np.array([[0, 0], [w, 0], [w, h], [0, h], [w / 2, 0], [w, h / 2], [w / 2, h], [0, h / 2]], float)
    d_cam = _rayos(cam, uv)
    T = im.cam_from_world()
    R = T.rotation.matrix()
    c = im.projection_center()
    d = d_cam @ R          # R^T · d  (fila)
    s = (zplano - c[2]) / np.where(np.abs(d[:, 2]) < 1e-9, 1e-9, d[:, 2])
    s = np.where(s > 0, s, np.nan)
    p = c[None, :2] + d[:, :2] * s[:, None]
    return p[np.isfinite(p).all(1)]


def _rejilla_dsm(pts, x0, x1, y0, y1, res):
    from scipy import ndimage
    from scipy.interpolate import griddata
    x0 = math.floor(x0 / res) * res; y1 = math.ceil(y1 / res) * res
    nc = int(math.ceil((x1 - x0) / res)) + 1; nf = int(math.ceil((y1 - y0) / res)) + 1
    c = ((pts[:, 0] - x0) / res).astype(int); r = ((y1 - pts[:, 1]) / res).astype(int)
    ok = (c >= 0) & (c < nc) & (r >= 0) & (r < nf)
    c, r, z = c[ok], r[ok], pts[ok, 2]
    # superficie triangulada directamente sobre los puntos 3D (sigue mejor bordes de losas y taludes)
    # quitar puntos sueltos: comparar cada punto con la mediana de su vecindario
    from scipy.spatial import cKDTree
    xy = np.c_[c, r].astype(float)
    arbol = cKDTree(pts[ok][:, :2])
    _, vec = arbol.query(pts[ok][:, :2], k=min(12, len(z)))
    medz = np.median(z[vec], axis=1)
    bueno = np.abs(z - medz) < 3.0
    P = pts[ok][bueno]
    todas_r, todas_c = np.mgrid[0:nf, 0:nc]
    gx = x0 + (todas_c + 0.5) * res; gy = y1 - (todas_r + 0.5) * res
    interp = griddata(P[:, :2], P[:, 2], (gx, gy), method="linear")
    cerca = griddata(P[:, :2], P[:, 2], (gx, gy), method="nearest")
    interp = np.where(np.isfinite(interp), interp, cerca)
    interp = ndimage.median_filter(interp, size=3)
    return interp.astype(np.float32), x0, y1


def _rejilla_densa(dpts, spts, x0, x1, y0, y1, res):
    """DSM desde la nube densa: mediana por celda (robusta), con al menos 2 puntos; huecos desde la nube dispersa."""
    from scipy import ndimage
    x0 = math.floor(x0 / res) * res; y1 = math.ceil(y1 / res) * res
    nc = int(math.ceil((x1 - x0) / res)) + 1; nf = int(math.ceil((y1 - y0) / res)) + 1
    c = ((dpts[:, 0] - x0) / res).astype(np.int64); r = ((y1 - dpts[:, 1]) / res).astype(np.int64)
    ok = (c >= 0) & (c < nc) & (r >= 0) & (r < nf)
    idx = (r * nc + c)[ok]; z = dpts[ok, 2]
    orden = np.lexsort((z, idx)); idx, z = idx[orden], z[orden]
    u, ini, cnt = np.unique(idx, return_index=True, return_counts=True)
    # celda válida: ≥ 3 puntos que coinciden entre sí (dispersión intercuartil < 1 m)
    q1 = z[ini + cnt // 4]; q3 = z[ini + (3 * cnt) // 4]
    bien = (cnt >= 3) & ((q3 - q1) < 1.0)
    g = np.full(nf * nc, np.nan, np.float32)
    g[u[bien]] = z[ini[bien] + cnt[bien] // 2]
    g = g.reshape(nf, nc)
    # quitar celdas que se apartan mucho de su entorno (errores de correlación)
    from .raster import rellenar_huecos
    med = ndimage.median_filter(rellenar_huecos(g), size=5)
    g[np.abs(g - med) > 1.5] = np.nan
    # rellenar huecos: interpolación desde el borde y, lejos, desde la nube dispersa
    base, _, _ = _rejilla_dsm(spts, x0, x1, y0, y1, res)
    base = base[:nf, :nc] if base.shape[0] >= nf and base.shape[1] >= nc else np.pad(base, ((0, max(0, nf - base.shape[0])), (0, max(0, nc - base.shape[1]))), mode="edge")[:nf, :nc]
    from .nube import interpolar_huecos
    falta = np.isnan(g)
    lejos = ndimage.distance_transform_edt(falta) * res > 6
    g2 = interpolar_huecos(np.where(lejos, base, g).astype(np.float32))
    g2 = ndimage.median_filter(g2, size=3)
    # zona con datos reales (para no inventar ortofoto donde no hay terreno medido)
    hay = ~falta
    # cerrar huecos interiores (sombras, agua, follaje sin textura): se rellenan con el terreno interpolado
    hay = ndimage.binary_closing(hay, structure=np.ones((3, 3)), iterations=max(1, int(4.0 / res)))
    hay = ndimage.binary_fill_holes(hay)
    # quitar islas sueltas pequeñas en los bordes (< 300 m²)
    et, n = ndimage.label(hay)
    if n > 1:
        tam = ndimage.sum(hay, et, index=np.arange(1, n + 1)) * res * res
        grandes = np.zeros(n + 1, bool); grandes[1:] = tam >= 300
        hay = grandes[et]
    _rejilla_densa.mascara = hay
    return g2.astype(np.float32), x0, y1


def _guardar_nube(ruta, pts, col, crs):
    import laspy
    from pyproj import CRS
    if len(pts) > 30_000_000:
        s = np.random.default_rng(0).choice(len(pts), 30_000_000, replace=False)
        pts, col = pts[s], col[s]
    h = laspy.LasHeader(point_format=3, version="1.2")
    h.offsets = np.floor(pts.min(0)); h.scales = [0.001, 0.001, 0.001]
    try:
        h.add_crs(CRS.from_user_input(crs))
    except Exception:
        pass
    las = laspy.LasData(h)
    las.x, las.y, las.z = pts[:, 0], pts[:, 1], pts[:, 2]
    las.red, las.green, las.blue = (col[:, 0].astype(np.uint16) * 257, col[:, 1].astype(np.uint16) * 257,
                                    col[:, 2].astype(np.uint16) * 257)
    las.write(str(ruta))


def _ortomosaico(rec, reg, carpeta, centro, dsm, dx0, dy1, res_dsm, huellas, x0, x1, y0, y1, gsd, g,
                 salida, crs, prog, canc, log, mascara=None):
    import cv2
    import rasterio
    from rasterio.transform import from_origin
    from rasterio.windows import Window
    from scipy import ndimage
    x0 = math.floor(x0 / g) * g; y1 = math.ceil(y1 / g) * g
    ncol = int(math.ceil((x1 - x0) / g)); nfil = int(math.ceil((y1 - y0) / g))
    while ncol * nfil > 1.2e9:
        g *= 1.25
        ncol = int(math.ceil((x1 - x0) / g)); nfil = int(math.ceil((y1 - y0) / g))
    log(f"Ortofoto: {ncol}×{nfil} px a {g*100:.1f} cm/px")
    reducir = 1
    for r in (8, 4, 2):
        if g >= gsd * r * 0.95:
            reducir = r
            break
    flag = {1: cv2.IMREAD_COLOR, 2: cv2.IMREAD_REDUCED_COLOR_2, 4: cv2.IMREAD_REDUCED_COLOR_4,
            8: cv2.IMREAD_REDUCED_COLOR_8}[reducir]
    cache: OrderedDict = OrderedDict()

    def imagen(im):
        if im.image_id in cache:
            cache.move_to_end(im.image_id)
            return cache[im.image_id]
        a = cv2.imread(str(Path(carpeta) / im.name), flag | cv2.IMREAD_IGNORE_ORIENTATION)
        cache[im.image_id] = a
        if len(cache) > 14:
            cache.popitem(last=False)
        return a

    cajas = {k: (v[:, 0].min(), v[:, 0].max(), v[:, 1].min(), v[:, 1].max()) for k, v in huellas.items()}
    datos = []
    for im in reg:
        cam = rec.cameras[im.camera_id]
        T = im.cam_from_world()
        datos.append((im, cam, T.rotation.matrix(), np.asarray(T.translation)))
    T = 1024
    perfil = dict(driver="GTiff", width=ncol, height=nfil, count=4, dtype="uint8", crs=crs,
                  transform=from_origin(x0, y1, g, g), tiled=True, blockxsize=512, blockysize=512,
                  compress="deflate", BIGTIFF="IF_SAFER", photometric="RGB")
    nb = math.ceil(ncol / T) * math.ceil(nfil / T)
    hecho = 0
    with rasterio.open(salida, "w", **perfil) as dst:
        dst.colorinterp = [rasterio.enums.ColorInterp.red, rasterio.enums.ColorInterp.green,
                           rasterio.enums.ColorInterp.blue, rasterio.enums.ColorInterp.alpha]
        for r0 in range(0, nfil, T):
            for c0 in range(0, ncol, T):
                if canc():
                    raise CanceladoOrto()
                h, w = min(T, nfil - r0), min(T, ncol - c0)
                bx0, by1 = x0 + c0 * g, y1 - r0 * g
                bx1, by0 = bx0 + w * g, by1 - h * g
                cc, rr = np.meshgrid(np.arange(w, dtype=np.float64), np.arange(h, dtype=np.float64))
                X = bx0 + (cc + 0.5) * g; Y = by1 - (rr + 0.5) * g
                # cota de cada píxel desde el DSM
                fc = (X - dx0) / res_dsm - 0.5; fr = (dy1 - Y) / res_dsm - 0.5
                Z = ndimage.map_coordinates(dsm, [fr.ravel(), fc.ravel()], order=1, mode="nearest").reshape(h, w)
                if mascara is not None:
                    dentro_m = ndimage.map_coordinates(mascara.astype(np.uint8), [fr.ravel(), fc.ravel()], order=0,
                                                       mode="constant", cval=0).reshape(-1).astype(bool)
                else:
                    dentro_m = np.ones(h * w, bool)
                P = np.stack([X - centro[0], Y - centro[1], Z - centro[2]], -1).reshape(-1, 3)
                acc = np.zeros((h * w, 3), np.float32); peso = np.zeros(h * w, np.float32)
                mejor = np.zeros(h * w, np.float32)
                for im, cam, R, t in datos:
                    cx0, cx1, cy0, cy1 = cajas[im.image_id]
                    if cx1 < bx0 or cx0 > bx1 or cy1 < by0 or cy0 > by1:
                        continue
                    Pc = P @ R.T + t
                    delante = Pc[:, 2] > 0.1
                    if not delante.any():
                        continue
                    uv = np.full((len(P), 2), -1.0)
                    uv[delante] = cam.img_from_cam(Pc[delante])
                    u, v = uv[:, 0], uv[:, 1]
                    W, H = cam.width, cam.height
                    du = (u - W / 2) / (W / 2); dv = (v - H / 2) / (H / 2)
                    dentro = delante & (np.abs(du) < 0.98) & (np.abs(dv) < 0.98)
                    if not dentro.any():
                        continue
                    # selección dura: cada píxel lo pone UNA sola foto, la que lo ve más de frente.
                    # Sin mezclas no hay fantasmas (objetos transparentes al borde del tablero).
                    base = np.where(dentro, np.clip(1 - du * du, 0, 1) * np.clip(1 - dv * dv, 0, 1), 0)
                    gana = base > mejor
                    if not gana.any():
                        continue
                    mejor[gana] = base[gana]
                    src = imagen(im)
                    mx = (u / reducir).astype(np.float32).reshape(h, w)
                    my = (v / reducir).astype(np.float32).reshape(h, w)
                    col = cv2.remap(src, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT).reshape(-1, 3)
                    acc[gana] = col[gana]
                    peso[gana] = 1
                # solo donde alguna foto lo ve con su parte central: los bordes de foto (muy oblicuos)
                # son los que dan rayas y estiramientos, mejor recortarlos
                hay = (peso > 0) & dentro_m & (mejor > 0.30)
                out = np.zeros((h * w, 4), np.uint8)
                out[hay, :3] = acc[hay].astype(np.uint8)[:, ::-1]
                out[hay, 3] = 255
                dst.write(np.transpose(out.reshape(h, w, 4), (2, 0, 1)), window=Window(c0, r0, w, h))
                hecho += 1
                prog(0.87 + 0.12 * hecho / nb, f"Armando ortofoto… bloque {hecho}/{nb}")
    return {"ancho": ncol, "alto": nfil}
