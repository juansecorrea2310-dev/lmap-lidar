"""Prueba de punta a punta del motor (API) con los datos de ensayo.
Uso: python pruebas/prueba_api.py carpeta_demo"""
import os, sys, time, tempfile, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
demo = Path(sys.argv[1])
os.environ["OBRALIDAR_PROYECTOS"] = tempfile.mkdtemp()
from fastapi.testclient import TestClient
from obralidar.servidor.api import app
c = TestClient(app)
X0, Y0 = 4.8e6, 2.1e6

def ok(r):
    assert r.status_code < 300, (r.status_code, r.text[:500]); return r.json() if "json" in r.headers.get("content-type","") else r

def esperar(t):
    while True:
        j = ok(c.get(f"/api/trabajos/{t['id']}"))
        if j["estado"] in ("listo", "error", "cancelado"):
            assert j["estado"] == "listo", j
            return j
        time.sleep(0.1)

p = ok(c.post("/api/proyectos", json={"nombre": "Puente prueba", "obra": "Prueba", "epsg": "9377"}))
print("obra:", p["meta"]["nombre"], p["crs"]["nombre"])
v1 = esperar(ok(c.post("/api/vuelos/importar", json={"ruta": str(demo/"vuelo1_demo.laz"), "fecha": "2026-09-26"})))["resultado"]["vuelo"]
v2 = esperar(ok(c.post("/api/vuelos/importar", json={"ruta": str(demo/"vuelo2_demo.laz"), "fecha": "2026-11-20"})))["resultado"]["vuelo"]
o1 = esperar(ok(c.post("/api/ortos/importar", json={"ruta": str(demo/"ortofoto_demo.tif")})))["resultado"]["orto"]
e = ok(c.get("/api/proyecto")); print("vuelos", [(v["nombre"], v["tiene_dtm"]) for v in e["vuelos"]], "ortos", len(e["ortos"]))
for modo in ["cota_dsm", "cota_dtm", "objetos", "pendiente"]:
    m = ok(c.get("/api/capa", params={"modo": modo, "vuelo": v1})); png = ok(c.get(m["url"]))
    print("capa", modo, len(png.content), m["leyenda"]["titulo"])
t = e["ortos"][0]["teselas"]; print("teselas niveles", len(t["resoluciones"]))
r = c.get(f"/api/orto/{o1}/tesela/4/2/1.webp"); print("tesela", r.status_code, len(r.content))
nm = ok(c.get(f"/api/vuelo/{v1}/nube.json", params={"maximo": 500000})); nb = ok(c.get(f"/api/vuelo/{v1}/nube.bin", params={"maximo": 500000}))
assert len(nb.content) == nm["n"] * 21, (len(nb.content), nm["n"]); print("nube 3D", nm["n"], "puntos", len(nb.content)//1e6, "MB")
ms = ok(c.get(f"/api/vuelo/{v1}/malla.json")); print("malla", ms["filas"], ms["cols"])
print(ok(c.get("/api/consulta", params={"x": X0+150, "y": Y0+100})))
print(ok(c.post("/api/medir", json={"tipo": "distancia", "coords": [[X0+20, Y0+100], [X0+280, Y0+100]], "vuelo": v1}))["titulo"])
import numpy as np
pol = [[X0+60+22*np.cos(a), Y0+40+22*np.sin(a)] for a in np.linspace(0, 6.28, 30, endpoint=False)]
print(ok(c.post("/api/volumen", json={"coords": pol, "vuelo": v1}))["titulo"])
print(ok(c.post("/api/volumen", json={"coords": pol, "vuelo": v2, "base": "superficie", "base_vuelo": v1}))["titulo"])
pf = ok(c.post("/api/perfil", json={"coords": [[X0+150, Y0+10], [X0+150, Y0+190]], "vuelo": v1})); print("perfil", len(pf["d"]), len(pf["puntos"]["d"]))
ok(c.get(f"/api/resultados/{pf['resultado']['id']}/perfil"))
cm = esperar(ok(c.post("/api/comparar", json={"antes_vuelo": v1, "despues_vuelo": v2})))
m = ok(c.get("/api/capa", params={"modo": "diferencia", "dif": cm["resultado"]["diferencia"]})); print("dif", m["leyenda"])
ok(c.put("/api/gruas", json=[{"nombre": "Grúa P2", "x": X0+100, "y": Y0+85, "altura_pluma": 40, "az_desde": 270, "az_hasta": 90},
                               {"nombre": "Grúa P4", "x": X0+180, "y": Y0+85, "altura_pluma": 15}]))
esperar(ok(c.post("/api/gruas/analizar", json={"vuelo": v1})))
e = ok(c.get("/api/proyecto")); g = [r for r in e["resultados"] if r["tipo"] == "gruas"][-1]; print("gruas", g["datos"])
pdf = ok(c.get("/api/exportar/informe", params={"vuelo": v1, "orto": o1})); print("pdf", len(pdf.content))
open("/tmp/informe_api.pdf", "wb").write(pdf.content)
dxf = ok(c.get("/api/exportar/curvas", params={"vuelo": v1, "equidistancia": 1})); print("dxf", len(dxf.content))
tif = ok(c.get("/api/exportar/raster", params={"vuelo": v1, "tipo": "ndsm"})); print("ndsm", len(tif.content))
las = esperar(ok(c.post("/api/exportar/las", json={"vuelo": v1}))); print("las", las["resultado"])
ok(c.get(las["resultado"]["descarga"]))
csvr = ok(c.get("/api/exportar/csv")); print("csv", len(csvr.content))
print("explorar", len(ok(c.get("/api/explorar", params={"ruta": str(demo), "tipo": "nube"}))["archivos"]))
# reabrir la obra desde disco (sin releer LAZ)
carpeta = e["carpeta"]; ok(c.post("/api/proyectos/cerrar"))
t0 = time.time(); ok(c.post("/api/proyectos/abrir", json={"carpeta": carpeta}))
nm = ok(c.get(f"/api/vuelo/{v1}/nube.json")); print(f"reabierta en {time.time()-t0:.2f}s, nube", nm["n"])
pf = ok(c.post("/api/perfil", json={"coords": [[X0+150, Y0+10], [X0+150, Y0+190]], "vuelo": v1, "guardar": False}))
print("lista de obras:", [x["nombre"] for x in ok(c.get("/api/proyectos"))["proyectos"]])
print("TODO OK")
