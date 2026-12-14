"""Rejillas (DSM/DTM) y ortofotos georreferenciadas."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage


@dataclass
class Rejilla:
    """Raster de una banda en coordenadas proyectadas (metros).

    data[fila, col]; la fila 0 es el borde norte (y0). NaN = sin dato.
    """
    data: np.ndarray
    x0: float          # borde oeste
    y0: float          # borde norte
    res: float         # tamaño de celda (m)
    crs: str | None = None
    nombre: str = ""

    @property
    def nf(self):
        return self.data.shape[0]

    @property
    def nc(self):
        return self.data.shape[1]

    @property
    def extent(self):
        """(xmin, xmax, ymin, ymax) para matplotlib imshow."""
        return (self.x0, self.x0 + self.nc * self.res, self.y0 - self.nf * self.res, self.y0)

    def transform(self):
        from rasterio.transform import from_origin
        return from_origin(self.x0, self.y0, self.res, self.res)

    def rc(self, x, y):
        c = np.floor((np.asarray(x) - self.x0) / self.res).astype(np.int64)
        r = np.floor((self.y0 - np.asarray(y)) / self.res).astype(np.int64)
        return r, c

    def centros(self):
        xs = self.x0 + (np.arange(self.nc) + 0.5) * self.res
        ys = self.y0 - (np.arange(self.nf) + 0.5) * self.res
        return xs, ys

    def muestrear(self, x, y, bilineal=True):
        """Valor en (x, y). NaN fuera de la rejilla."""
        x = np.atleast_1d(np.asarray(x, float))
        y = np.atleast_1d(np.asarray(y, float))
        if not bilineal:
            r, c = self.rc(x, y)
            ok = (r >= 0) & (r < self.nf) & (c >= 0) & (c < self.nc)
            out = np.full(x.shape, np.nan, np.float32)
            out[ok] = self.data[r[ok], c[ok]]
            return out
        fc = (x - self.x0) / self.res - 0.5
        fr = (self.y0 - y) / self.res - 0.5
        out = ndimage.map_coordinates(self.data.astype(np.float32), [fr, fc], order=1,
                                      mode="nearest", cval=np.nan)
        fuera = (fr < -0.5) | (fr > self.nf - 0.5) | (fc < -0.5) | (fc > self.nc - 0.5)
        # si algún vecino es NaN, map_coordinates devuelve NaN: caer al vecino más cercano
        nan = np.isnan(out) & ~fuera
        if nan.any():
            out[nan] = self.muestrear(x[nan], y[nan], bilineal=False)
        out[fuera] = np.nan
        return out

    def guardar(self, ruta):
        import rasterio
        with rasterio.open(ruta, "w", driver="GTiff", height=self.nf, width=self.nc, count=1,
                           dtype="float32", crs=self.crs, transform=self.transform(),
                           nodata=-9999.0, compress="deflate", tiled=True) as ds:
            ds.write(np.where(np.isnan(self.data), -9999.0, self.data).astype(np.float32), 1)

    @classmethod
    def abrir(cls, ruta, nombre=""):
        import rasterio
        with rasterio.open(ruta) as ds:
            a = ds.read(1, masked=True).astype(np.float32).filled(np.nan)
            t = ds.transform
            if abs(abs(t.a) - abs(t.e)) > 1e-6 * abs(t.a):
                raise ValueError("Píxeles no cuadrados: no soportado")
            crs = ds.crs.to_wkt() if ds.crs else None
            return cls(a, t.c, t.f, t.a, crs, nombre or str(ruta))

    def remuestrear_a(self, ref: "Rejilla"):
        """Lleva esta rejilla a la geometría de `ref` (misma proyección o reproyecta)."""
        import rasterio
        from rasterio.warp import reproject, Resampling
        dst = np.full(ref.data.shape, np.nan, np.float32)
        reproject(self.data.astype(np.float32), dst,
                  src_transform=self.transform(), src_crs=self.crs or ref.crs,
                  dst_transform=ref.transform(), dst_crs=ref.crs or self.crs,
                  src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.bilinear)
        return Rejilla(dst, ref.x0, ref.y0, ref.res, ref.crs, self.nombre)

    def sombreado(self, az=315, alt=45, z=1.0):
        d = rellenar_huecos(self.data)
        gy, gx = np.gradient(d * z, self.res)
        pend = np.pi / 2 - np.arctan(np.hypot(gx, gy))
        asp = np.arctan2(-gx, gy)
        a, h = np.radians(az), np.radians(alt)
        s = np.sin(h) * np.sin(pend) + np.cos(h) * np.cos(pend) * np.cos(a - asp)
        s = np.clip(s, 0, 1)
        s[np.isnan(self.data)] = np.nan
        return s


def rellenar_huecos(a, suavizar=False):
    """Rellena NaN con el valor válido más cercano (y opcionalmente suaviza lo rellenado)."""
    a = np.asarray(a, np.float32)
    m = np.isnan(a)
    if not m.any():
        return a.copy()
    if m.all():
        return np.zeros_like(a)
    idx = ndimage.distance_transform_edt(m, return_distances=False, return_indices=True)
    out = a[tuple(idx)]
    if suavizar:
        g = ndimage.gaussian_filter(out, 1.5)
        out[m] = g[m]
    return out


@dataclass
class Ortofoto:
    """Imagen RGB(A) georreferenciada, en uint8."""
    rgb: np.ndarray          # (filas, cols, 3 o 4)
    x0: float
    y0: float
    resx: float
    resy: float
    crs: str | None = None
    ruta: str = ""
    factor: int = 1          # reducción aplicada al cargar

    @property
    def extent(self):
        h, w = self.rgb.shape[:2]
        return (self.x0, self.x0 + w * self.resx, self.y0 - h * self.resy, self.y0)

    def color_en(self, x, y):
        h, w = self.rgb.shape[:2]
        c = np.floor((np.asarray(x) - self.x0) / self.resx).astype(np.int64)
        r = np.floor((self.y0 - np.asarray(y)) / self.resy).astype(np.int64)
        ok = (r >= 0) & (r < h) & (c >= 0) & (c < w)
        out = np.zeros((len(c), 3), np.uint8)
        out[ok] = self.rgb[r[ok], c[ok], :3]
        if self.rgb.shape[2] == 4:
            ok = ok.copy()
            ok[ok] = self.rgb[r[ok], c[ok], 3] > 0
        return out, ok


def abrir_ortofoto(ruta, max_lado=8000, crs_destino=None):
    """Carga una ortofoto GeoTIFF reducida para visualización (lado mayor <= max_lado px).

    Si crs_destino se da y difiere, se reproyecta.
    """
    import rasterio
    from rasterio.enums import Resampling
    with rasterio.open(ruta) as ds:
        if ds.crs is None:
            raise ValueError("La ortofoto no tiene sistema de coordenadas (no está georreferenciada).")
        f = max(1, int(np.ceil(max(ds.width, ds.height) / max_lado)))
        h, w = ds.height // f, ds.width // f
        nb = min(ds.count, 4)
        bandas = list(range(1, nb + 1)) if nb >= 3 else [1, 1, 1]
        a = ds.read(bandas, out_shape=(len(bandas), h, w), resampling=Resampling.average)
        if a.dtype != np.uint8:
            # estirar 2-98 % (p. ej. ortofotos de 16 bits)
            v = a[:3].astype(np.float32)
            lo, hi = np.nanpercentile(v, [2, 98])
            a3 = np.clip((v - lo) / max(hi - lo, 1e-6) * 255, 0, 255).astype(np.uint8)
            if nb == 4:
                a = np.concatenate([a3, ((a[3:4] > 0) * 255).astype(np.uint8)])
            else:
                a = a3
        rgb = np.transpose(a, (1, 2, 0)).copy()
        if rgb.shape[2] == 3 and ds.nodata is not None:
            alfa = np.where(np.all(rgb == ds.nodata, axis=2), 0, 255).astype(np.uint8)
            rgb = np.dstack([rgb, alfa])
        t = ds.transform * ds.transform.scale(ds.width / w, ds.height / h)
        crs = ds.crs
        orto = Ortofoto(rgb, t.c, t.f, t.a, -t.e, crs.to_wkt(), str(ruta), f)

    if crs_destino:
        from rasterio.crs import CRS
        if CRS.from_user_input(crs_destino) != crs:
            orto = _reproyectar_orto(orto, crs_destino)
    return orto


def _reproyectar_orto(o: Ortofoto, crs_destino):
    from rasterio.warp import calculate_default_transform, reproject, Resampling
    from rasterio.transform import from_origin
    h, w = o.rgb.shape[:2]
    src_t = from_origin(o.x0, o.y0, o.resx, o.resy)
    xmin, xmax, ymin, ymax = o.extent
    t, w2, h2 = calculate_default_transform(o.crs, crs_destino, w, h, left=xmin, bottom=ymin,
                                            right=xmax, top=ymax)
    nb = o.rgb.shape[2]
    dst = np.zeros((nb, h2, w2), np.uint8)
    for b in range(nb):
        reproject(np.ascontiguousarray(o.rgb[:, :, b]), dst[b], src_transform=src_t, src_crs=o.crs,
                  dst_transform=t, dst_crs=crs_destino, resampling=Resampling.bilinear)
    rgb = np.transpose(dst, (1, 2, 0))
    if nb == 3:
        rgb = np.dstack([rgb, np.where(rgb.sum(2) > 0, 255, 0).astype(np.uint8)])
    from rasterio.crs import CRS
    return Ortofoto(rgb, t.c, t.f, t.a, -t.e, CRS.from_user_input(crs_destino).to_wkt(), o.ruta, o.factor)
