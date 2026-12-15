"""Avance fino de los pasos largos de pycolmap (que no avisan): se mira la base de datos cada pocos segundos.

    with vigilar(db, "select count(*) from keypoints", total, lambda f, n: prog(0.15 + 0.15 * f, f"… {n}/{total}")):
        pycolmap.extract_features(...)
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager


@contextmanager
def vigilar(db, consulta, total, avisar, cada=2.0):
    alto = threading.Event()

    def mirar():
        while not alto.wait(cada):
            try:
                con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)
                try:
                    n = con.execute(consulta).fetchone()[0] or 0
                finally:
                    con.close()
                avisar(min(0.99, n / max(total, 1)), int(n))
            except Exception:  # noqa: BLE001  (la base aún no existe o está ocupada)
                pass

    h = threading.Thread(target=mirar, daemon=True)
    h.start()
    try:
        yield
    finally:
        alto.set()
        h.join(timeout=3)
