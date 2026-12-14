"""Genera datos de ensayo: dos vuelos LiDAR (LAZ) y una ortofoto (GeoTIFF) de una obra ficticia.

Uso: python pruebas/generar_demo.py carpeta_salida
"""
import sys
from pathlib import Path

import numpy as np

X0, Y0 = 4_800_000.0, 2_100_000.0   # MAGNA-SIRGAS Origen Nacional (EPSG:9377), valores ficticios
W, H = 300.0, 200.0
EPSG = 9377


def terreno(x, y):
    u, v = x - X0, y - Y0
    return (1500 + 0.04 * u + 0.02 * v + 4 * np.exp(-((u - 220) ** 2 + (v - 150) ** 2) / 900)
            - 6 * np.exp(-((v - 100) ** 2) / 300))   # cañada por el centro (río)


def escena(rng, n, vuelo=1):
    x = X0 + rng.random(n) * W
    y = Y0 + rng.random(n) * H
    z = terreno(x, y) + rng.normal(0, 0.04, n)
    rgb = np.stack([rng.integers(110, 140, n), rng.integers(120, 150, n), rng.integers(70, 95, n)], 1)
    u, v = x - X0, y - Y0
    # acopio (montaña de material): crece en el vuelo 2
    hpil = (6 if vuelo == 1 else 9) * np.clip(1 - np.hypot(u - 60, v - 40) / 18, 0, 1)
    z += hpil
    rgb[hpil > 0.1] = [150, 120, 90]
    # excavación en vuelo 2
    if vuelo == 2:
        ex = (np.abs(u - 240) < 15) & (np.abs(v - 40) < 10)
        z[ex] -= 3
        rgb[ex] = [120, 95, 70]
    # losa del puente (tablero) sobre la cañada a ~14 m, ancho 12 m, x 60..260
    los = (np.abs(v - 100) < 6) & (u > 60) & (u < 260)
    zlos = 1500 + 0.04 * u + 0.02 * 100 + 14
    z[los] = np.maximum(z[los], zlos[los])
    rgb[los] = [175, 175, 170]
    # pilas (columnas) cada 40 m
    for px in range(80, 260, 40):
        pil = np.hypot(u - px, v - 100) < 1.5
        z[pil] = np.maximum(z[pil], 1500 + 0.04 * px + 2 + 14)
    # edificio
    ed = (np.abs(u - 150) < 12) & (np.abs(v - 170) < 8)
    z[ed] = terreno(x[ed], y[ed]) + 9
    rgb[ed] = [190, 80, 60]
    # árboles
    for tx, ty, th in [(30, 150, 12), (40, 160, 10), (200, 60, 14), (280, 20, 11), (120, 30, 9)]:
        d = np.hypot(u - tx, v - ty)
        t = d < 4
        z[t] = np.maximum(z[t], terreno(x[t], y[t]) + th * np.sqrt(np.clip(1 - (d[t] / 4) ** 2, 0, 1)))
        rgb[t] = [40, 90, 40]
    return x, y, z, rgb.astype(np.uint16)


def cable(rng):
    # línea eléctrica de (0,130) a (300,135), catenaria 12-18 m sobre terreno
    t = rng.random(4000)
    u = t * W
    v = 130 + 5 * t
    x, y = X0 + u, Y0 + v
    z = terreno(x, y) + 18 - 6 * 4 * t * (1 - t)
    return x, y, z, np.tile([[30, 30, 30]], (len(t), 1)).astype(np.uint16)


def ruido(rng):
    x = X0 + rng.random(30) * W
    y = Y0 + rng.random(30) * H
    return x, y, terreno(x, y) + 60 + rng.random(30) * 30, np.zeros((30, 3), np.uint16)


def escribir_las(ruta, partes):
    import laspy
    from pyproj import CRS
    x, y, z, rgb = [np.concatenate(p) for p in zip(*partes)]
    hdr = laspy.LasHeader(point_format=3, version="1.4")
    hdr.offsets = [X0, Y0, 1400]
    hdr.scales = [0.001, 0.001, 0.001]
    hdr.add_crs(CRS.from_epsg(EPSG))
    las = laspy.LasData(hdr)
    las.x, las.y, las.z = x, y, z
    las.red, las.green, las.blue = rgb[:, 0] * 256, rgb[:, 1] * 256, rgb[:, 2] * 256
    las.write(ruta)


def ortofoto(ruta, x, y, z, rgb, res=0.10):
    import rasterio
    from rasterio.transform import from_origin
    nc, nf = int(W / res), int(H / res)
    c = ((x - X0) / res).astype(int).clip(0, nc - 1)
    r = ((Y0 + H - y) / res).astype(int).clip(0, nf - 1)
    idx = r * nc + c
    orden = np.argsort(z)            # el punto más alto queda encima
    img = np.zeros((nf * nc, 3), np.uint8)
    img[idx[orden]] = rgb[orden].astype(np.uint8)
    img = img.reshape(nf, nc, 3)
    # rellenar huecos
    from scipy import ndimage
    vacio = img.sum(2) == 0
    ii = ndimage.distance_transform_edt(vacio, return_distances=False, return_indices=True)
    img = img[tuple(ii)]
    with rasterio.open(ruta, "w", driver="GTiff", width=nc, height=nf, count=3, dtype="uint8",
                       crs=f"EPSG:{EPSG}", transform=from_origin(X0, Y0 + H, res, res),
                       compress="deflate") as ds:
        ds.write(np.transpose(img, (2, 0, 1)))


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "demo")
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(1)
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 1_500_000
    p1 = [escena(rng, n, 1), cable(rng), ruido(rng)]
    escribir_las(out / "vuelo1_demo.laz", p1)
    p2 = [escena(rng, n, 2), cable(rng)]
    escribir_las(out / "vuelo2_demo.laz", p2)
    x, y, z, rgb = [np.concatenate(p) for p in zip(*p1[:2])]
    ortofoto(out / "ortofoto_demo.tif", x, y, z, rgb)
    print("Listo:", out.resolve())
