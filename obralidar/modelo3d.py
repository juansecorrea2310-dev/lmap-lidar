"""Modelo 3D desde un video del dron (sin programas externos).

Pasos: cuadros nítidos del video → reconstrucción (pycolmap, emparejado secuencial) →
georreferencia con el subtítulo .SRT de DJI (si existe) → nube densa coloreada (correlación estéreo)
→ filtro de consistencia entre pares → LAZ en el sistema de la obra.
"""
from __future__ import annotations

import math
import re
import shutil
import tempfile
import time
from pathlib import Path

import numpy as np

EXT_VIDEO = {".mp4", ".mov", ".m4v", ".avi", ".mkv"}


class Cancelado(Exception):
    pass


# ---------------------------------------------------------------- subtítulos DJI (.SRT)
_RE_T = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->")
_RE_LAT = re.compile(r"latitude\s*[:=]\s*([-\d.]+)", re.I)
_RE_LON = re.compile(r"longitude\s*[:=]\s*([-\d.]+)", re.I)
_RE_ABS = re.compile(r"abs_alt\s*[:=]\s*([-\d.]+)", re.I)
_RE_REL = re.compile(r"rel_alt\s*[:=]\s*([-\d.]+)", re.I)
_RE_GPS = re.compile(r"GPS\s*\(\s*([-\d.]+)\s*,\s*([-\d.]+)\s*,\s*([-\d.]+)", re.I)   # modelos antiguos (lon, lat, alt)
_RE_ALT_H = re.compile(r"\bH\s*[:=]?\s*([-\d.]+)\s*m", re.I)


def buscar_srt(video: Path) -> Path | None:
    for ext in (".SRT", ".srt"):
        p = video.with_suffix(ext)
        if p.exists():
            return p
    return None


def leer_srt(ruta) -> list[tuple[float, float, float, float]]:
    """[(segundo, lat, lon, alt)] del subtítulo de DJI."""
    txt = Path(ruta).read_text(encoding="utf-8", errors="ignore")
    out = []
    for bloque in re.split(r"\n\s*\n", txt):
        m = _RE_T.search(bloque)
        if not m:
            continue
        t = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + int(m[4]) / 10 ** len(m[4])
        la, lo = _RE_LAT.search(bloque), _RE_LON.search(bloque)
        if la and lo:
            lat, lon = float(la[1]), float(lo[1])
            a = _RE_ABS.search(bloque) or _RE_REL.search(bloque)
            alt = float(a[1]) if a else float("nan")
        else:
            g = _RE_GPS.search(bloque)
            if not g:
                continue
            lon, lat, alt = float(g[1]), float(g[2]), float(g[3])
            h = _RE_ALT_H.search(bloque)
            if h and not alt:
                alt = float(h[1])
        if abs(lat) < 1e-6 and abs(lon) < 1e-6:
            continue
        out.append((t, lat, lon, alt))
    return out


# ---------------------------------------------------------------- cuadros del video
def extraer_cuadros(video, destino, max_cuadros=180, cada_s=None, log=print, progreso=None, cancelar=None):
    """Guarda los cuadros más nítidos, repartidos a lo largo del video. Devuelve [(archivo, segundo)]."""
    import cv2
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise ValueError("No se pudo abrir el video (formato no soportado)")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    dur = total / fps if total else 0
    if dur <= 0:
        raise ValueError("El video no tiene duración legible")
    paso_s = cada_s or max(0.5, dur / max_cuadros)
    paso = max(1, int(round(paso_s * fps)))
    log(f"Video: {dur:.0f} s a {fps:.0f} fps · un cuadro cada {paso / fps:.1f} s")
    destino = Path(destino); destino.mkdir(parents=True, exist_ok=True)
    salida, mejor, i = [], None, 0
    while True:
        if cancelar and cancelar():
            raise Cancelado()
        ok = cap.grab()
        if not ok:
            break
        # dentro de cada intervalo se evalúan ~6 candidatos y se queda el más nítido (menos movido)
        if i % max(1, paso // 6) == 0:
            ok, fr = cap.retrieve()
            if ok:
                g = cv2.cvtColor(cv2.resize(fr, None, fx=0.25, fy=0.25), cv2.COLOR_BGR2GRAY)
                nit = cv2.Laplacian(g, cv2.CV_64F).var()
                if mejor is None or nit > mejor[0]:
                    mejor = (nit, fr, i)
        if (i + 1) % paso == 0 and mejor is not None:
            nombre = destino / f"cuadro_{len(salida):04d}.jpg"
            cv2.imwrite(str(nombre), mejor[1], [cv2.IMWRITE_JPEG_QUALITY, 94])
            salida.append((str(nombre), mejor[2] / fps))
            mejor = None
            if progreso and total:
                progreso(i / total, f"Extrayendo cuadros… {len(salida)}")
        i += 1
    if mejor is not None:
        nombre = destino / f"cuadro_{len(salida):04d}.jpg"
        cv2.imwrite(str(nombre), mejor[1], [cv2.IMWRITE_JPEG_QUALITY, 94])
        salida.append((str(nombre), mejor[2] / fps))
    cap.release()
    log(f"{len(salida)} cuadros extraídos")
    return salida


# ---------------------------------------------------------------- pares estéreo para vistas oblicuas
def pares_generales(rec, reg, max_por_foto=3):
    """Pares para cualquier geometría (órbitas, fachadas, vuelos oblicuos): base/profundidad 0.05–0.35,
    ejes ópticos parecidos y muchos puntos en común."""
    C = np.array([im.projection_center() for im in reg])
    ejes = np.array([im.cam_from_world().rotation.matrix()[2] for im in reg])   # dirección de vista
    vis, prof = [], []
    for im in reg:
        ids = {p.point3D_id for p in im.points2D if p.has_point3D()}
        vis.append(ids)
        if ids:
            xyz = np.array([rec.points3D[k].xyz for k in list(ids)[:400]])
            prof.append(float(np.median(np.linalg.norm(xyz - im.projection_center(), axis=1))))
        else:
            prof.append(np.nan)
    prof = np.array(prof)
    pares = set()
    for i in range(len(reg)):
        if not np.isfinite(prof[i]) or not vis[i]:
            continue
        r = np.linalg.norm(C - C[i], axis=1) / prof[i]
        ang = np.degrees(np.arccos(np.clip(ejes @ ejes[i], -1, 1)))
        cand = []
        for j in np.argsort(np.abs(r - 0.15)):
            if j == i or not (0.05 < r[j] < 0.35) or ang[j] > 25:
                continue
            comun = len(vis[i] & vis[j])
            if comun >= 60:
                cand.append(j)
            if len(cand) >= max_por_foto:
                break
        for j in cand:
            pares.add((min(i, j), max(i, j)))
    return sorted(pares)


def filtrar_consistencia(pts, col, par, voxel, min_pares=2):
    """Deja solo los vóxeles vistos por al menos `min_pares` pares distintos (quita el ruido de un solo par)
    y promedia cada vóxel en un punto."""
    q = np.floor((pts - pts.min(0)) / voxel).astype(np.int64)
    q -= q.min(0)
    dims = q.max(0) + 1
    clave = (q[:, 0] * dims[1] + q[:, 1]) * dims[2] + q[:, 2]
    orden = np.lexsort((par, clave))
    clave, par_o = clave[orden], par[orden]
    ini = np.r_[0, np.flatnonzero(np.diff(clave)) + 1]
    # pares distintos por vóxel
    nuevo_par = np.r_[True, (np.diff(clave) != 0) | (np.diff(par_o) != 0)]
    distintos = np.add.reduceat(nuevo_par.astype(np.int32), ini)
    n = np.diff(np.r_[ini, len(clave)])
    p_o, c_o = pts[orden], col[orden].astype(np.float32)
    media = np.add.reduceat(p_o, ini, axis=0) / n[:, None]
    cmedia = np.add.reduceat(c_o, ini, axis=0) / n[:, None]
    ok = distintos >= min_pares
    return media[ok], cmedia[ok].astype(np.uint8)


def _orientar_sin_gps(rec, reg):
    """Sin GPS: gira el modelo para que 'arriba' de las cámaras sea +Z (escala y ubicación arbitrarias)."""
    import pycolmap
    abajo = np.mean([im.cam_from_world().rotation.matrix()[1] for im in reg], axis=0)   # eje y de imagen = abajo
    abajo /= np.linalg.norm(abajo)
    z = -abajo
    x = np.cross([0, 1, 0], z) if abs(z[1]) < 0.9 else np.cross([1, 0, 0], z)
    x /= np.linalg.norm(x); y = np.cross(z, x)
    R = np.vstack([x, y, z])
    c = np.mean([p.xyz for p in rec.points3D.values()], axis=0)
    t = -R @ c
    sim = pycolmap.Sim3d(1.0, pycolmap.Rotation3d(R), t)
    rec.transform(sim)


# ---------------------------------------------------------------- proceso completo
def procesar(video, salida_laz, crs, nivel=1, max_cuadros=None, progreso=None, cancelar=None, log=print,
             origen_local=(0.0, 0.0, 0.0), mapa=None):
    """`video` puede ser un archivo o una lista de archivos (varios videos de la misma obra → un solo modelo)."""
    import pycolmap
    from pyproj import Transformer

    from .densa import nube_densa
    from .fotogrametria import _guardar_nube

    t0 = time.time()
    prog = progreso or (lambda f, m: None)
    canc = cancelar or (lambda: False)
    videos = [Path(v) for v in (video if isinstance(video, (list, tuple)) else [video])]
    trabajo = Path(tempfile.mkdtemp(prefix="lmap_video_"))
    try:
        maxc = max_cuadros or {0: 100, 1: 160, 2: 240}.get(nivel, 160)
        nv = len(videos)
        # con varios videos se reparten los cuadros (algo más en total, para que se unan bien)
        por_video = maxc if nv == 1 else max(60, int(maxc * 1.5 / nv))
        cuadros, gps, geo, srts = [], {}, {}, []
        tr = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
        for iv, vid in enumerate(videos):
            if nv > 1:
                log(f"Video {iv + 1} de {nv}: {vid.name}")
            sub = f"v{iv}"
            cv = extraer_cuadros(vid, trabajo / "cuadros" / sub, por_video, log=log, cancelar=canc,
                                 progreso=lambda f, m, iv=iv: prog(0.02 + 0.12 * (iv + f) / nv, m))
            cuadros += [(ruta, seg, sub) for ruta, seg in cv]
            # GPS desde el .SRT de DJI de ESTE video
            srt = buscar_srt(vid)
            reg_srt = leer_srt(srt) if srt else []
            if len(reg_srt) >= 5:
                srts.append(srt)
                ts = np.array([r[0] for r in reg_srt])
                for ruta, seg in cv:
                    k = int(np.clip(np.searchsorted(ts, seg), 0, len(ts) - 1))
                    _, lat, lon, alt = reg_srt[k]
                    x, y = tr.transform(lon, lat)
                    nombre = f"{sub}/{Path(ruta).name}"
                    gps[nombre] = np.array([x, y, alt if math.isfinite(alt) else 0.0])
                    geo[nombre] = (lat, lon, alt if math.isfinite(alt) else 0.0)
                log(f"Subtítulo DJI encontrado ({srt.name}): {len(reg_srt)} posiciones GPS")
            elif nv > 1:
                log(f"⚠ {vid.name} no tiene su .SRT al lado: sus cuadros entran sin GPS")
        srt = srts[0] if srts else None
        if len(cuadros) < 8:
            raise ValueError("El video es muy corto: se necesitan al menos 8 cuadros útiles")
        if not gps:
            log("Sin GPS (no está el .SRT del video): el modelo queda con escala y ubicación aproximadas. "
                "Activa «Subtítulos de video» en DJI Fly/GO para georreferenciarlo.")
            if nv > 1:
                log("⚠ Sin GPS, los videos solo se unen si se ven partes comunes de la obra; si no, queda el más grande.")

        # mapa en vivo: dónde está cada cuadro (0 pendiente, 1 en proceso, 2 ubicado, 3 no ubicado)
        from .vigia import vigilar
        orden = sorted(f"{sub}/{Path(r).name}" for r, _, sub in cuadros)
        estado = {n: 0 for n in orden}

        def pub():
            if mapa and gps:
                mapa([[round(float(gps[n][0]), 2), round(float(gps[n][1]), 2), estado[n]] for n in orden if n in gps])
        pub()
        N = len(orden)

        # reconstrucción
        prog(0.15, "Buscando puntos en los cuadros…")
        bd = trabajo / "bd.db"
        lado = {0: 1600, 1: 2000, 2: 2600}.get(nivel, 2000)
        ext = pycolmap.FeatureExtractionOptions()
        ext.max_image_size = lado
        ext.sift.max_num_features = {0: 6000, 1: 8000, 2: 12000}.get(nivel, 8000)
        ro = pycolmap.ImageReaderOptions(); ro.camera_model = "OPENCV"
        def av_ext(f, n):
            for k in orden[:n]:
                estado[k] = 1
            pub(); prog(0.15 + 0.15 * f, f"Buscando puntos en los cuadros… {n}/{N}")
        with vigilar(bd, "select count(*) from keypoints", N, av_ext):
            pycolmap.extract_features(bd, trabajo / "cuadros",
                                      camera_mode=pycolmap.CameraMode.SINGLE if nv == 1 else pycolmap.CameraMode.PER_FOLDER,
                                      reader_options=ro, extraction_options=ext)
        if canc():
            raise Cancelado()
        prog(0.30, "Emparejando cuadros…")
        sq = pycolmap.SequentialPairingOptions(); sq.overlap = 12; sq.loop_detection = False
        # pares esperados: ~12 vecinos en orden + (con GPS) hasta 25 cercanos, muchos repetidos
        esperados = N * 12 + (N * 14 if geo else 0)
        vig = vigilar(bd, "select count(*) from two_view_geometries", esperados,
                      lambda f, n: prog(0.30 + 0.10 * f, f"Emparejando cuadros… {n:,} pares".replace(",", ".")))
        with vig:
            pycolmap.match_sequential(bd, pairing_options=sq)
            if geo:
                # además, cuadros cercanos según el GPS del video: une las pasadas entre sí (si no, se "abren")
                try:
                    db = pycolmap.Database.open(str(bd))
                    for im in db.read_all_images():
                        if im.name in geo:
                            pp = pycolmap.PosePrior()
                            pp.position = np.array(geo[im.name], float)
                            pp.coordinate_system = pycolmap.PosePriorCoordinateSystem.WGS84
                            pp.corr_data_id = im.data_id
                            db.write_pose_prior(pp)
                    db.close()
                    alt_vuelo = float(np.median([g[2] for g in gps.values()]) - np.percentile([g[2] for g in gps.values()], 5)) or 50
                    sp = pycolmap.SpatialPairingOptions(); sp.max_num_neighbors = 25
                    sp.max_distance = max(40.0, 1.5 * abs(alt_vuelo) + 40)
                    pycolmap.match_spatial(bd, pairing_options=sp)
                    log("Cuadros emparejados también por GPS (une las pasadas)")
                except Exception as e:  # noqa: BLE001
                    log(f"(emparejado por GPS no disponible: {e})")
        if canc():
            raise Cancelado()
        prog(0.40, "Reconstruyendo en 3D…")
        mp = pycolmap.IncrementalPipelineOptions(); mp.multiple_models = False
        if geo:
            mp.use_prior_position = True
        n_reg = [0]

        def siguiente():
            n_reg[0] += 1
            prog(0.40 + 0.20 * min(1.0, n_reg[0] / N), f"Reconstruyendo en 3D… {min(n_reg[0], N)}/{N} cuadros ubicados")
        modelos = pycolmap.incremental_mapping(bd, trabajo / "cuadros", trabajo / "sparse", options=mp,
                                               next_image_callback=siguiente)
        if not modelos:
            raise RuntimeError("No se pudo reconstruir: el video necesita movimiento suave y buena textura")
        rec = max(modelos.values(), key=lambda r: r.num_reg_images())
        reg = [im for im in rec.images.values() if getattr(im, "has_pose", True)]
        ub = {im.name for im in reg}
        for k in orden:
            estado[k] = 2 if k in ub else 3
        pub()
        log(f"Reconstrucción: {len(reg)} de {len(cuadros)} cuadros ubicados, {rec.num_points3D():,} puntos".replace(",", "."))

        centro = np.zeros(3)
        georef = False
        if gps:
            nombres = [im.name for im in reg if im.name in gps]
            if len(nombres) >= 5:
                loc = np.array([gps[n] for n in nombres])
                centro = loc.mean(0)
                rop = pycolmap.RANSACOptions(); rop.max_error = 8.0
                sim = pycolmap.align_reconstruction_to_locations(rec, nombres, loc - centro, 3, rop)
                if sim is not None:
                    rec.transform(sim)
                    err = [np.linalg.norm(im.projection_center() - (gps[im.name] - centro)) for im in reg if im.name in gps]
                    log(f"Georreferenciado con el GPS del video (error mediano {np.median(err) if err else 0:.1f} m)")
                    georef = True
        if not georef:
            _orientar_sin_gps(rec, reg)
            centro = np.asarray(origen_local, float)

        # nube densa
        prog(0.60, "Calculando nube densa…")
        pares = pares_generales(rec, reg)
        lado_d = {0: 1200, 1: 1600, 2: 2000}.get(nivel, 1600)
        dp, dc, par = nube_densa(rec, reg, None, lado=lado_d, cancelar=canc, log=log, pares=pares, con_par=True,
                                 rutas={im.image_id: str(trabajo / "cuadros" / im.name) for im in reg},
                                 progreso=lambda f, m: prog(0.60 + 0.30 * f, m))
        if len(dp) == 0:
            raise RuntimeError("No se pudo calcular la nube densa")
        log(f"Nube densa: {len(dp):,} puntos antes de filtrar".replace(",", "."))
        # tamaño de vóxel ≈ 1/600 de la profundidad típica
        # vóxel según la distancia típica cámara–objeto (cada cuadro con sus propios puntos)
        dist = []
        for im in reg[:: max(1, len(reg) // 25)]:
            ids = [q.point3D_id for q in im.points2D if q.has_point3D()][:300]
            if ids:
                xyz = np.array([rec.points3D[k].xyz for k in ids])
                dist.append(np.median(np.linalg.norm(xyz - im.projection_center(), axis=1)))
        prof = float(np.median(dist)) if dist else 30.0
        voxel = max(0.01, prof / {0: 500, 1: 900, 2: 1400}.get(nivel, 900))
        pts, col = filtrar_consistencia(dp.astype(np.float64), dc, par, voxel)
        log(f"Nube filtrada: {len(pts):,} puntos (vóxel {voxel*100:.1f} cm, confirmados por 2+ pares)".replace(",", "."))
        pts = pts + centro
        _guardar_nube(salida_laz, pts, col, crs if georef else None)
        prog(1.0, "Modelo 3D listo")
        return {"ruta": str(salida_laz), "puntos": int(len(pts)), "cuadros": len(cuadros), "ubicados": len(reg),
                "georreferenciado": georef, "srt": bool(srt), "videos": nv, "videos_con_srt": len(srts),
                "segundos": time.time() - t0}
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)


# ---------------------------------------------------------------- cuadros georreferenciados para la ortofoto
def _exif_gps(lat, lon, alt):
    import piexif

    def dms(v):
        v = abs(v); d = int(v); m = int((v - d) * 60); s = (v - d - m / 60) * 3600
        return ((d, 1), (m, 1), (int(round(s * 10000)), 10000))
    gps = {piexif.GPSIFD.GPSLatitudeRef: b"N" if lat >= 0 else b"S", piexif.GPSIFD.GPSLatitude: dms(lat),
           piexif.GPSIFD.GPSLongitudeRef: b"E" if lon >= 0 else b"W", piexif.GPSIFD.GPSLongitude: dms(lon),
           piexif.GPSIFD.GPSAltitudeRef: 0 if alt >= 0 else 1,
           piexif.GPSIFD.GPSAltitude: (int(round(abs(alt) * 1000)), 1000)}
    return piexif.dump({"0th": {piexif.ImageIFD.Make: b"DJI", piexif.ImageIFD.Model: b"LMap video"}, "GPS": gps})


def cuadros_para_orto(video, destino, log=print, progreso=None, cancelar=None, traslape=0.8, max_cuadros=350):
    """Saca del video cuadros georreferenciados (GPS del .SRT) como si fueran fotos del dron,
    uno cada cierta distancia recorrida para lograr el traslape pedido. Devuelve cuántos guardó."""
    import cv2
    from PIL import Image
    video = Path(video)
    srt = buscar_srt(video)
    if not srt:
        raise ValueError("Para la ortofoto el video necesita su archivo .SRT (GPS de cada cuadro). "
                         "En DJI Fly activa Ajustes → Cámara → «Subtítulos de video» y vuelve a grabar.")
    reg = leer_srt(srt)
    if len(reg) < 10:
        raise ValueError("El .SRT del video no trae posiciones GPS")
    texto = Path(srt).read_text(encoding="utf-8", errors="ignore")
    rel = [float(x) for x in _RE_REL.findall(texto)]
    t = np.array([r[0] for r in reg]); lat = np.array([r[1] for r in reg]); lon = np.array([r[2] for r in reg])
    alt = np.array([r[3] for r in reg])
    altura = float(np.median(rel)) if rel else 50.0
    # distancia recorrida (m) y cuadros cada «paso» metros: con el campo de visión típico (~huella = altura)
    # un 80 % de traslape pide avanzar ~20 % de la altura entre cuadros
    R = 6371000.0
    dx = np.radians(np.diff(lon)) * R * np.cos(np.radians(lat[1:])); dy = np.radians(np.diff(lat)) * R
    s = np.r_[0, np.cumsum(np.hypot(dx, dy))]
    paso = max(1.0, altura * (1 - traslape))
    if s[-1] / paso > max_cuadros:
        paso = s[-1] / max_cuadros
    objetivos = np.interp(np.arange(0, s[-1], paso), s, t)
    if len(objetivos) < 8:
        raise ValueError("El recorrido del video es muy corto para una ortofoto")
    log(f"Video: {s[-1]:.0f} m recorridos a ~{altura:.0f} m de altura → un cuadro cada {paso:.1f} m ({len(objetivos)} cuadros)")
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    medio = max(0.1, min(0.3, 0.4 * paso / max(np.median(np.hypot(dx, dy)) * len(t) / max(t[-1] - t[0], 1e-3), 0.1)))
    destino = Path(destino); destino.mkdir(parents=True, exist_ok=True)
    k, i, mejor, guardados = 0, 0, None, 0

    def guardar(cand):
        nonlocal guardados
        nit, fr, tc = cand
        j = int(np.clip(np.searchsorted(t, tc), 0, len(t) - 1))
        a_rel = rel[min(j, len(rel) - 1)] if rel else altura
        nota = (f'drone-dji:RelativeAltitude="{a_rel:+.3f}" drone-dji:GimbalPitchDegree="-90.0" '
                f'drone-dji:AbsoluteAltitude="{alt[j]:+.3f}"')
        im = Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB))
        im.save(destino / f"video_{guardados:04d}.jpg", quality=94,
                exif=_exif_gps(float(lat[j]), float(lon[j]), float(alt[j]) if np.isfinite(alt[j]) else 0.0),
                comment=nota.encode())
        guardados += 1
    while k < len(objetivos):
        if cancelar and cancelar():
            raise Cancelado()
        if not cap.grab():
            break
        tc = i / fps
        i += 1
        if tc < objetivos[k] - medio:
            continue
        if tc <= objetivos[k] + medio:
            ok, fr = cap.retrieve()
            if ok:
                g = cv2.cvtColor(cv2.resize(fr, None, fx=0.25, fy=0.25), cv2.COLOR_BGR2GRAY)
                nit = cv2.Laplacian(g, cv2.CV_64F).var()
                if mejor is None or nit > mejor[0]:
                    mejor = (nit, fr, tc)
            continue
        if mejor is not None:
            guardar(mejor)
        mejor = None
        k += 1
        while k < len(objetivos) and tc > objetivos[k] + medio:
            k += 1
        if progreso and total:
            progreso(i / total, f"Sacando cuadros del video… {guardados}")
    if mejor is not None:
        guardar(mejor)
    cap.release()
    log(f"{guardados} cuadros georreferenciados listos para la ortofoto")
    return guardados
