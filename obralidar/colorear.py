"""Colorear nubes de puntos con una ortofoto (RGB tomado desde arriba)."""
from __future__ import annotations

import numpy as np

BLOQUE = 2048   # píxeles por lado de cada ventana leída de la ortofoto


def colores_desde_orto(cog, x, y, progreso=None):
    """Devuelve (rgb uint8 (n,3), máscara bool) para los puntos (x, y) en el SRC de la ortofoto.

    Lee la ortofoto por ventanas, así funciona con ortofotos de varios GB.
    """
    import rasterio
    from rasterio.windows import Window
    prog = progreso or (lambda f, m: None)
    x = np.asarray(x, float); y = np.asarray(y, float)
    n = len(x)
    rgb = np.zeros((n, 3), np.uint8)
    ok = np.zeros(n, bool)
    with rasterio.open(cog) as ds:
        inv = ~ds.transform
        col, fil = inv * (x, y)
        col = np.floor(col).astype(np.int64); fil = np.floor(fil).astype(np.int64)
        dentro = (col >= 0) & (col < ds.width) & (fil >= 0) & (fil < ds.height)
        idx = np.nonzero(dentro)[0]
        if not len(idx):
            return rgb, ok
        bc, bf = col[idx] // BLOQUE, fil[idx] // BLOQUE
        clave = bf * (ds.width // BLOQUE + 1) + bc
        orden = np.argsort(clave, kind="stable")
        idx, clave = idx[orden], clave[orden]
        cortes = np.flatnonzero(np.diff(clave)) + 1
        grupos = np.split(np.arange(len(idx)), cortes)
        nb = ds.count
        bandas = [1, 2, 3] if nb >= 3 else [1, 1, 1]
        estirar = None
        if ds.dtypes[0] != "uint8":
            a = ds.read(bandas, out_shape=(3, 256, 256))
            estirar = np.percentile(a, [2, 98])
        for k, g in enumerate(grupos):
            sel = idx[g]
            c0 = int(col[sel].min()); f0 = int(fil[sel].min())
            c1 = int(col[sel].max()) + 1; f1 = int(fil[sel].max()) + 1
            w = Window(c0, f0, c1 - c0, f1 - f0)
            a = ds.read(bandas, window=w)
            if estirar is not None:
                a = np.clip((a.astype(np.float32) - estirar[0]) / max(estirar[1] - estirar[0], 1e-6) * 255, 0, 255).astype(np.uint8)
            alfa = ds.read(4, window=w) if nb >= 4 else ds.read_masks(1, window=w)
            cc, ff = col[sel] - c0, fil[sel] - f0
            v = alfa[ff, cc] > 0
            rgb[sel[v]] = np.stack([a[0, ff, cc], a[1, ff, cc], a[2, ff, cc]], 1)[v]
            ok[sel[v]] = True
            if k % 4 == 0:
                prog(k / max(len(grupos), 1), "Tomando colores de la ortofoto…")
    return rgb, ok


def exportar_las_coloreada(ruta_entrada, ruta_salida, cog, crs_nube=None, crs_orto=None, progreso=None, cancelar=None):
    """Escribe una copia completa del LAS/LAZ con el color RGB de la ortofoto.

    Si el formato original no tiene color, se pasa al formato equivalente con RGB (3 u 7).
    Los puntos fuera de la ortofoto conservan su color original (o quedan grises).
    """
    import laspy
    prog = progreso or (lambda f, m: None)
    transformar = None
    if crs_nube and crs_orto:
        from pyproj import CRS, Transformer
        if CRS.from_user_input(crs_nube) != CRS.from_user_input(crs_orto):
            transformar = Transformer.from_crs(crs_nube, crs_orto, always_xy=True)
    with laspy.open(ruta_entrada) as f:
        pf = f.header.point_format.id
        nuevo_pf = pf if pf in (2, 3, 5, 7, 8, 10) else ({0: 2, 1: 3, 4: 5, 6: 7, 9: 10}.get(pf, 3))
        hdr = laspy.LasHeader(point_format=nuevo_pf, version=f.header.version)
        hdr.offsets = f.header.offsets
        hdr.scales = f.header.scales
        for v in f.header.vlrs:
            hdr.vlrs.append(v)
        for ed in f.header.point_format.extra_dimensions:
            hdr.add_extra_dim(laspy.ExtraBytesParams(name=ed.name, type=ed.dtype))
        total = f.header.point_count
        hechos = 0
        destino = set(hdr.point_format.dimension_names)
        with laspy.open(ruta_salida, mode="w", header=hdr) as w:
            for pts in f.chunk_iterator(2_000_000):
                if cancelar and cancelar():
                    from .nube import Cancelado
                    raise Cancelado()
                rec = laspy.ScaleAwarePointRecord.zeros(len(pts), header=hdr)
                for nm in pts.point_format.dimension_names:
                    if nm in destino:
                        rec[nm] = pts[nm]
                x, y = np.asarray(pts.x), np.asarray(pts.y)
                if transformar is not None:
                    x, y = transformar.transform(x, y)
                rgb, ok = colores_desde_orto(cog, x, y)
                if "red" not in pts.point_format.dimension_names:
                    rec.red[:] = rec.green[:] = rec.blue[:] = 128 * 256
                r16 = rgb.astype(np.uint16) * 257
                rec.red[ok] = r16[ok, 0]; rec.green[ok] = r16[ok, 1]; rec.blue[ok] = r16[ok, 2]
                w.write_points(rec)
                hechos += len(pts)
                prog(hechos / max(total, 1), f"Coloreando… {hechos/1e6:.1f} de {total/1e6:.1f} M puntos")
