"""Nube densa por correlación estéreo entre fotos vecinas (SGBM de OpenCV).

Para cada foto se elige una vecina con buena base estéreo, se rectifican ambas con las poses y el lente
calibrados por COLMAP, se calcula la disparidad (Semi-Global Block Matching) y se convierte a puntos 3D.
Da cientos de miles / millones de puntos: un modelo del terreno fiel para la ortofoto verdadera.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np


def _K_dist(cam, s):
    p = np.asarray(cam.params, float)
    m = cam.model.name if hasattr(cam.model, "name") else str(cam.model)
    if "OPENCV" in m and len(p) >= 8:
        fx, fy, cx, cy, k1, k2, p1, p2 = p[:8]
        d = np.array([k1, k2, p1, p2, 0.0])
    elif "RADIAL" in m and len(p) >= 5:
        f, cx, cy, k1, k2 = p[:5]; fx = fy = f
        d = np.array([k1, k2, 0, 0, 0.0])
    elif len(p) >= 4:
        f, cx, cy, k1 = p[:4]; fx = fy = f
        d = np.array([k1, 0, 0, 0, 0.0])
    else:
        f, cx, cy = p[:3]; fx = fy = f
        d = np.zeros(5)
    K = np.array([[fx * s, 0, (cx + 0.5) * s - 0.5], [0, fy * s, (cy + 0.5) * s - 0.5], [0, 0, 1.0]])
    return K, d


def pares_estereo(rec, reg, max_por_foto=3):
    """Elige para cada foto vecinas con base/altura entre 0.12 y 0.5 y mucho traslape."""
    C = np.array([im.projection_center() for im in reg])
    zs = np.median([p.xyz[2] for p in list(rec.points3D.values())[:20000]])
    alt = np.abs(C[:, 2] - zs)
    pares = set()
    for i in range(len(reg)):
        d = np.linalg.norm(C[:, :2] - C[i, :2], axis=1)
        r = d / max(alt[i], 1)
        cand = [j for j in np.argsort(np.abs(r - 0.25)) if j != i and 0.10 < r[j] < 0.5]
        for j in cand[:max_por_foto]:
            pares.add((min(i, j), max(i, j)))
    return sorted(pares)


def nube_densa(rec, reg, carpeta, lado=1400, progreso=None, cancelar=None, log=print, zrango=None,
               pares=None, con_par=False, rutas=None):
    """Devuelve puntos (N,3) en el sistema de la reconstrucción (ya transformada) y colores (N,3)."""
    import cv2
    prog = progreso or (lambda f, m: None)
    pares = pares_estereo(rec, reg) if pares is None else pares
    log(f"Nube densa: {len(pares)} pares estéreo")
    todos, cols, ids_par = [], [], []
    cache = {}

    def gris(im, s):
        k = im.image_id
        if k not in cache:
            a = cv2.imread(rutas[k] if rutas else str(Path(carpeta) / im.name), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
            a = cv2.resize(a, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            cache[k] = a
            if len(cache) > 10:
                cache.pop(next(iter(cache)))
        return cache[k]

    for n, (i, j) in enumerate(pares):
        if cancelar and cancelar():
            from .fotos_orto import CanceladoOrto
            raise CanceladoOrto()
        a, b = reg[i], reg[j]
        ca, cb = rec.cameras[a.camera_id], rec.cameras[b.camera_id]
        s = lado / max(ca.width, ca.height)
        size = (int(round(ca.width * s)), int(round(ca.height * s)))
        K1, d1 = _K_dist(ca, s); K2, d2 = _K_dist(cb, s)
        Ta, Tb = a.cam_from_world(), b.cam_from_world()
        Ra, ta = Ta.rotation.matrix(), np.asarray(Ta.translation)
        Rb, tb = Tb.rotation.matrix(), np.asarray(Tb.translation)
        R = Rb @ Ra.T
        T = tb - R @ ta
        try:
            R1, R2, P1, P2, Q, _, _ = cv2.stereoRectify(K1, d1, K2, d2, size, R.astype(np.float64), T.reshape(3, 1).astype(np.float64), alpha=0,
                                                        flags=cv2.CALIB_ZERO_DISPARITY)
        except cv2.error:
            continue
        vertical = abs(P2[1, 3]) > abs(P2[0, 3])
        m1 = cv2.initUndistortRectifyMap(K1, d1, R1, P1, size, cv2.CV_32FC1)
        m2 = cv2.initUndistortRectifyMap(K2, d2, R2, P2, size, cv2.CV_32FC1)
        A = cv2.remap(gris(a, s), *m1, cv2.INTER_LINEAR)
        B = cv2.remap(gris(b, s), *m2, cv2.INTER_LINEAR)
        if vertical:   # SGBM trabaja en horizontal: girar 90°
            A = cv2.rotate(A, cv2.ROTATE_90_CLOCKWISE); B = cv2.rotate(B, cv2.ROTATE_90_CLOCKWISE)
        f = P1[1, 1] if vertical else P1[0, 0]
        base = abs(P2[1, 3] if vertical else P2[0, 3]) / f
        signo = np.sign(P2[1, 3] if vertical else P2[0, 3])
        espejo = signo > 0
        if espejo:      # la cámara 2 debe estar a la derecha: si no, se trabaja en espejo
            A, B = cv2.flip(A, 1), cv2.flip(B, 1)
        # rango de disparidad esperado a partir de las alturas sobre el terreno
        ids_a = [q.point3D_id for q in a.points2D if q.has_point3D()]
        zc = np.array([rec.points3D[k].xyz for k in ids_a[:5000]]) if len(ids_a) > 50 else \
            np.array([p.xyz for p in list(rec.points3D.values())[:5000]])
        dist = np.abs((zc @ Ra.T + ta)[:, 2])
        dmin = f * base / np.percentile(dist, 99.5); dmax = f * base / np.percentile(dist, 0.5)
        if not (np.isfinite(dmin) and np.isfinite(dmax)) or dmax <= 0:
            continue
        dmin = max(0, int(dmin * 0.85)); nd = int(math.ceil((dmax * 1.15 - dmin) / 16.0)) * 16
        nd = max(16, min(nd, 512))
        if dmin + nd > 0.8 * A.shape[1]:   # par con base demasiado grande para correlacionar
            continue
        bs = 5
        sg = cv2.StereoSGBM_create(minDisparity=dmin, numDisparities=nd, blockSize=bs, P1=8 * 3 * bs * bs,
                                   P2=32 * 3 * bs * bs, disp12MaxDiff=1, uniquenessRatio=12, speckleWindowSize=150,
                                   speckleRange=2, preFilterCap=31, mode=cv2.STEREO_SGBM_MODE_SGBM_3WAY)
        mejor = None
        for invertir in (False, True):   # según el lado de la segunda cámara, la disparidad sale con un signo u otro
            A2, B2 = (cv2.flip(A, 1), cv2.flip(B, 1)) if invertir else (A, B)
            try:
                disp = sg.compute(A2, B2).astype(np.float32) / 16.0
            except cv2.error:
                continue
            ok = disp > dmin
            if invertir:
                disp = cv2.flip(disp, 1); ok = cv2.flip(ok.astype(np.uint8), 1).astype(bool)
            if mejor is None or ok.sum() > mejor[1].sum():
                mejor = (disp, ok)
        if mejor is None:
            continue
        disp, valido = mejor
        if espejo:      # volver a la orientación real de la imagen (si no, los puntos salen reflejados)
            disp = cv2.flip(disp, 1); valido = cv2.flip(valido.astype(np.uint8), 1).astype(bool); A = cv2.flip(A, 1)
        if vertical:
            disp = cv2.rotate(disp, cv2.ROTATE_90_COUNTERCLOCKWISE)
            valido = cv2.rotate(valido.astype(np.uint8), cv2.ROTATE_90_COUNTERCLOCKWISE).astype(bool)
            A = cv2.rotate(A, cv2.ROTATE_90_COUNTERCLOCKWISE)
        paso = 2
        hh, ww = disp.shape
        yy, xx = np.mgrid[0:hh:paso, 0:ww:paso]
        sel = valido[::paso, ::paso]
        dd = disp[::paso, ::paso][sel]; xs = xx[sel].astype(np.float64); ys = yy[sel].astype(np.float64)
        # profundidad por la magnitud de la disparidad (Z = f·B/d) en el sistema rectificado de la cámara 1
        Z = f * base / np.maximum(dd, 1e-3)
        X = (xs - P1[0, 2]) * Z / P1[0, 0]; Y = (ys - P1[1, 2]) * Z / P1[1, 1]
        prect = np.c_[X, Y, Z]
        pcam = prect @ R1          # R1^T · p
        pw = (pcam - ta) @ Ra      # Ra^T · (p − t)
        c = A[::paso, ::paso][sel]
        if zrango is not None:
            ok = (pw[:, 2] > zrango[0]) & (pw[:, 2] < zrango[1])
            pw, c = pw[ok], c[ok]
        todos.append(pw.astype(np.float32)); cols.append(c[:, ::-1].astype(np.uint8)); ids_par.append(np.full(len(pw), n, np.int32))
        prog((n + 1) / len(pares), f"Nube densa… par {n+1}/{len(pares)}")
    if not todos:
        vacio = (np.zeros((0, 3)), np.zeros((0, 3), np.uint8))
        return vacio + (np.zeros(0, np.int32),) if con_par else vacio
    if con_par:
        return np.vstack(todos), np.vstack(cols), np.concatenate(ids_par)
    return np.vstack(todos), np.vstack(cols)
