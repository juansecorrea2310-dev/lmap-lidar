"""Informe PDF y CSV de resultados."""
from __future__ import annotations

import csv
import datetime as dt
import textwrap

import numpy as np
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure


def _fmt(v):
    if isinstance(v, float):
        if not np.isfinite(v):
            return "—"
        return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return "" if v is None else str(v)


def generar_pdf(ruta, titulo, resultados, figuras=(), obra=""):
    """resultados: [{"tipo","titulo","datos": dict | [dict], "nota": str}]; figuras: [(titulo, Figure)]"""
    with PdfPages(ruta) as pdf:
        # portada + resumen
        f = Figure(figsize=(8.27, 11.69))
        ax = f.add_axes([0, 0, 1, 1]); ax.axis("off")
        y = 0.95
        ax.text(0.07, y, titulo, fontsize=18, weight="bold"); y -= 0.03
        ax.text(0.07, y, f"{obra}  ·  generado {dt.datetime.now():%d-%m-%Y %H:%M}", fontsize=9, color="#555")
        y -= 0.04
        for r in resultados:
            if y < 0.12:
                pdf.savefig(f); f = Figure(figsize=(8.27, 11.69))
                ax = f.add_axes([0, 0, 1, 1]); ax.axis("off"); y = 0.95
            ax.text(0.07, y, f"{r['titulo']}", fontsize=11, weight="bold", color="#8a5a00"); y -= 0.022
            datos = r["datos"]
            filas = datos if isinstance(datos, list) else [datos]
            if isinstance(datos, list) and datos:
                cols = list(datos[0].keys())
                ancho = 0.86 / len(cols)
                for j, c in enumerate(cols):
                    ax.text(0.07 + j * ancho, y, textwrap.fill(c, 16), fontsize=7, weight="bold", va="top")
                y -= 0.03
                for fila in filas:
                    for j, c in enumerate(cols):
                        ax.text(0.07 + j * ancho, y, _fmt(fila.get(c)), fontsize=7.5, va="top")
                    y -= 0.017
            else:
                for k, v in datos.items():
                    ax.text(0.09, y, k, fontsize=8.5); ax.text(0.55, y, _fmt(v), fontsize=8.5); y -= 0.017
            if r.get("nota"):
                ax.text(0.09, y, textwrap.fill(r["nota"], 110), fontsize=7.5, color="#555", va="top")
                y -= 0.015 * (1 + len(r["nota"]) // 110)
            y -= 0.018
        pdf.savefig(f)
        for t, fig in figuras:
            fig.suptitle(t, fontsize=11)
            pdf.savefig(fig)


def exportar_csv(ruta, resultados):
    with open(ruta, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        for r in resultados:
            w.writerow([r["titulo"]])
            datos = r["datos"]
            if isinstance(datos, list) and datos:
                cols = list(datos[0].keys())
                w.writerow(cols)
                for fila in datos:
                    w.writerow([_fmt(fila.get(c)) for c in cols])
            else:
                for k, v in datos.items():
                    w.writerow([k, _fmt(v)])
            w.writerow([])
