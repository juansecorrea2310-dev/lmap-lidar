"""Entregables para Civil 3D / AutoCAD: polilíneas 3D (líneas de quiebre), puntos PNEZD y superficie LandXML."""
from __future__ import annotations

import datetime as dt
from xml.sax.saxutils import escape

import numpy as np
from scipy import ndimage


def densificar(xy, paso):
    """Agrega vértices cada `paso` m conservando los vértices originales."""
    xy = np.asarray(xy, float)
    if paso is None or paso <= 0 or len(xy) < 2:
        return xy
    out = [xy[0]]
    for a, b in zip(xy[:-1], xy[1:]):
        L = float(np.hypot(*(b - a)))
        n = max(1, int(np.ceil(L / paso)))
        for k in range(1, n + 1):
            out.append(a + (b - a) * k / n)
    return np.array(out)


def cotas(xy, rej_dtm=None, rej_dsm=None, modo="dtm", radio=0.5):
    """Cota de cada vértice según el modo:
    dtm = terreno · dsm = superficie (lo que se ve desde arriba) ·
    alto = punto más alto en `radio` (corona de talud, borde de losa) · bajo = más bajo en `radio` (pie de talud, cuneta)."""
    xy = np.asarray(xy, float)
    if modo == "dtm":
        r = rej_dtm or rej_dsm
        return r.muestrear(xy[:, 0], xy[:, 1]).astype(float)
    if modo == "dsm":
        r = rej_dsm or rej_dtm
        return r.muestrear(xy[:, 0], xy[:, 1]).astype(float)
    r = rej_dsm if modo == "alto" else (rej_dtm or rej_dsm)
    k = max(1, int(round(radio / r.res)))
    f = ndimage.maximum_filter if modo == "alto" else ndimage.minimum_filter
    d = np.where(np.isfinite(r.data), r.data, -np.inf if modo == "alto" else np.inf)
    # solo la ventana que toca la polilínea (rejillas grandes)
    fr, fc = r.rc(xy[:, 0], xy[:, 1])
    r0, r1 = max(0, fr.min() - k - 1), min(r.nf, fr.max() + k + 2)
    c0, c1 = max(0, fc.min() - k - 1), min(r.nc, fc.max() + k + 2)
    sub = f(d[r0:r1, c0:c1], size=2 * k + 1)
    rr, cc = np.clip(fr - r0, 0, sub.shape[0] - 1), np.clip(fc - c0, 0, sub.shape[1] - 1)
    z = sub[rr, cc].astype(float)
    z[~np.isfinite(z)] = np.nan
    return z


def dxf_polilineas(ruta, polis, puntos=None):
    """polis: [{'capa': str, 'xyz': [[x,y,z],...]}] → DXF R12 con POLYLINE 3D (las abre AutoCAD y Civil 3D).
    puntos: etiquetas [{'nombre','xyz'}] → POINT + TEXT en la capa ETIQUETAS."""
    puntos = [q for q in (puntos or []) if q["xyz"][2] is not None]
    capas = sorted({p["capa"] for p in polis} | ({"ETIQUETAS"} if puntos else set()))
    colores = [1, 3, 5, 6, 4, 2, 30, 140, 210, 7]
    with open(ruta, "w", encoding="ascii", errors="replace") as fh:
        w = fh.write
        w("0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n70\n%d\n" % len(capas))
        for i, c in enumerate(capas):
            w(f"0\nLAYER\n2\n{c}\n70\n0\n62\n{colores[i % len(colores)]}\n6\nCONTINUOUS\n")
        w("0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n")
        for p in polis:
            pts = [q for q in p["xyz"] if q[2] is not None and np.isfinite(q[2])]
            if len(pts) < 2:
                continue
            cerrada = 1 if p.get("cerrada") else 0
            w(f"0\nPOLYLINE\n8\n{p['capa']}\n66\n1\n10\n0\n20\n0\n30\n0\n70\n{8 | cerrada}\n")
            for x, y, z in pts:
                w(f"0\nVERTEX\n8\n{p['capa']}\n10\n{x:.3f}\n20\n{y:.3f}\n30\n{z:.3f}\n70\n32\n")
            w(f"0\nSEQEND\n8\n{p['capa']}\n")
        for q in puntos:
            x, y, z = q["xyz"]
            w(f"0\nPOINT\n8\nETIQUETAS\n10\n{x:.3f}\n20\n{y:.3f}\n30\n{z:.3f}\n")
            w(f"0\nTEXT\n8\nETIQUETAS\n10\n{x + 0.3:.3f}\n20\n{y + 0.3:.3f}\n30\n{z:.3f}\n40\n0.5\n1\n{q['nombre']} Z={z:.3f}\n")
        w("0\nENDSEC\n0\nEOF\n")


def csv_pnezd(ruta, polis, puntos=None):
    """Puntos P,N,E,Z,D (formato de importación de puntos de Civil 3D, 'PNEZD separado por comas')."""
    n = 1
    with open(ruta, "w", encoding="utf-8") as fh:
        for q in puntos or []:
            x, y, z = q["xyz"]
            if z is None:
                continue
            fh.write(f"{n},{y:.3f},{x:.3f},{z:.3f},{q['nombre']}\n")
            n += 1
        for p in polis:
            for x, y, z in p["xyz"]:
                if z is None or not np.isfinite(z):
                    continue
                fh.write(f"{n},{y:.3f},{x:.3f},{z:.3f},{p['capa']}\n")
                n += 1
    return n - 1


def landxml_superficie(ruta, rej, nombre="Terreno LMap", paso=1.0, polis=None, crs_nombre=""):
    """Superficie TIN en LandXML 1.2 desde una rejilla (DTM): Civil 3D → Crear superficie a partir de LandXML.
    Las polilíneas 3D van como líneas de quiebre de la superficie."""
    k = max(1, int(round(paso / rej.res)))
    a = rej.data[::k, ::k].astype(float)
    nf, nc = a.shape
    r = rej.res * k
    xs = rej.x0 + (np.arange(nc) + 0.5) * r
    ys = rej.y0 - (np.arange(nf) + 0.5) * r
    ok = np.isfinite(a)
    ids = np.zeros(a.shape, np.int64)
    ids[ok] = np.arange(1, ok.sum() + 1)
    hoy = dt.date.today().isoformat()
    with open(ruta, "w", encoding="utf-8") as fh:
        w = fh.write
        w('<?xml version="1.0" encoding="UTF-8"?>\n')
        w(f'<LandXML xmlns="http://www.landxml.org/schema/LandXML-1.2" version="1.2" date="{hoy}" time="00:00:00">\n')
        w('<Units><Metric areaUnit="squareMeter" linearUnit="meter" volumeUnit="cubicMeter" temperatureUnit="celsius" pressureUnit="milliBars"/></Units>\n')
        if crs_nombre:
            w(f'<CoordinateSystem name="{escape(crs_nombre)}"/>\n')
        w('<Application name="LMap LiDAR" manufacturer="LMap"/>\n')
        w(f'<Surfaces><Surface name="{escape(nombre)}"><Definition surfType="TIN">\n<Pnts>\n')
        rr, cc = np.nonzero(ok)
        # LandXML: "norte este cota"
        for i, j in zip(rr, cc):
            w(f'<P id="{ids[i, j]}">{ys[i]:.3f} {xs[j]:.3f} {a[i, j]:.3f}</P>\n')
        w('</Pnts>\n<Faces>\n')
        A, B, C, D = ids[:-1, :-1], ids[:-1, 1:], ids[1:, :-1], ids[1:, 1:]
        for t1, t2, t3 in ((A, C, B), (B, C, D)):
            m = (t1 > 0) & (t2 > 0) & (t3 > 0)
            for p1, p2, p3 in zip(t1[m], t2[m], t3[m]):
                w(f'<F>{p1} {p2} {p3}</F>\n')
        w('</Faces>\n</Definition>\n')
        if polis:
            w('<SourceData><Breaklines>\n')
            for p in polis:
                pts = [q for q in p["xyz"] if q[2] is not None and np.isfinite(q[2])]
                if len(pts) < 2:
                    continue
                lista = " ".join(f"{y:.3f} {x:.3f} {z:.3f}" for x, y, z in pts)
                w(f'<Breakline name="{escape(p["capa"])}" brkType="standard"><PntList3D>{lista}</PntList3D></Breakline>\n')
            w('</Breaklines></SourceData>\n')
        w('</Surface></Surfaces>\n</LandXML>\n')
    return int(ok.sum())
