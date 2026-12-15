"""Gestor de trabajos en segundo plano con progreso, registro y cancelación."""
from __future__ import annotations

import inspect
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor


class Trabajo:
    def __init__(self, titulo, tipo):
        self.id = uuid.uuid4().hex[:10]
        self.titulo = titulo
        self.tipo = tipo
        self.estado = "en cola"        # en cola | corriendo | listo | error | cancelado
        self.progreso = 0.0
        self.mensaje = ""
        self.log: list[str] = []
        self.error = ""
        self.resultado = None
        self.creado = time.time()
        self.inicio = None
        self.fin = None
        self.cancelar = False
        self._al_cancelar = None
        self.mapa = None               # puntos para ver en el mapa mientras corre: [[x, y, estado], ...]

    def a_dict(self, con_log=False):
        d = {"id": self.id, "titulo": self.titulo, "tipo": self.tipo, "estado": self.estado,
             "progreso": round(self.progreso, 4), "mensaje": self.mensaje, "error": self.error,
             "creado": self.creado, "inicio": self.inicio, "fin": self.fin,
             "resultado": self.resultado if isinstance(self.resultado, (dict, list, str, int, float, type(None))) else None}
        if self.estado == "corriendo" and self.inicio:
            ya = time.time() - self.inicio
            d["transcurrido"] = round(ya)
            if self.progreso >= 0.08 and ya > 20:
                d["falta"] = round(ya * (1 - self.progreso) / self.progreso)
        if self.mapa is not None and self.estado in ("en cola", "corriendo"):
            d["mapa"] = self.mapa
        if con_log:
            d["log"] = self.log[-400:]
        return d


class Gestor:
    def __init__(self):
        self.trabajos: dict[str, Trabajo] = {}
        self._lock = threading.Lock()
        self._cpu = ThreadPoolExecutor(max_workers=1, thread_name_prefix="calculo")
        self._largo = ThreadPoolExecutor(max_workers=2, thread_name_prefix="odm")

    def lanzar(self, titulo, fn, tipo="calculo", al_terminar=None, largo=False, al_cancelar=None):
        """fn puede declarar progreso(f, msg), cancelar() y log(texto)."""
        t = Trabajo(titulo, tipo)
        t._al_cancelar = al_cancelar
        with self._lock:
            self.trabajos[t.id] = t
            # conservar solo los últimos 60
            if len(self.trabajos) > 60:
                for k in sorted(self.trabajos, key=lambda k: self.trabajos[k].creado)[:-60]:
                    if self.trabajos[k].estado not in ("en cola", "corriendo"):
                        self.trabajos.pop(k)

        def correr():
            if t.cancelar:
                t.estado = "cancelado"; return
            t.estado = "corriendo"; t.inicio = time.time()
            params = inspect.signature(fn).parameters
            kw = {}
            if "progreso" in params:
                def progreso(f, m=""):
                    t.progreso = float(f)
                    if m:
                        t.mensaje = str(m)
                kw["progreso"] = progreso
            if "cancelar" in params:
                kw["cancelar"] = lambda: t.cancelar
            if "mapa" in params:
                def mapa(puntos):
                    t.mapa = puntos
                kw["mapa"] = mapa
            if "log" in params:
                def log(x):
                    t.log.append(str(x))
                    if len(t.log) > 3000:
                        del t.log[:1000]
                kw["log"] = log
            try:
                r = fn(**kw)
                if al_terminar:
                    r = al_terminar(r) if r is not None else al_terminar(None)
                t.resultado = r
                t.estado = "cancelado" if t.cancelar else "listo"
                t.progreso = 1.0
            except Exception as e:  # noqa: BLE001
                nombre = e.__class__.__name__
                if t.cancelar or nombre in ("Cancelado", "CanceladoODM"):
                    t.estado = "cancelado"
                else:
                    t.estado = "error"
                    t.error = str(e) or nombre
                    t.log.append(traceback.format_exc())
                    print(traceback.format_exc())
            finally:
                t.fin = time.time()
        (self._largo if largo else self._cpu).submit(correr)
        return t

    def cancelar(self, id_):
        t = self.trabajos.get(id_)
        if t:
            t.cancelar = True
            if t._al_cancelar:
                try:
                    t._al_cancelar()
                except Exception:
                    pass
        return t

    def lista(self):
        return [t.a_dict() for t in sorted(self.trabajos.values(), key=lambda t: -t.creado)]
