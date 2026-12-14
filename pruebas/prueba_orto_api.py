import os, sys, time, tempfile
sys.path.insert(0, "/home/claude/LMap LiDAR")
os.environ["OBRALIDAR_PROYECTOS"] = tempfile.mkdtemp()
from fastapi.testclient import TestClient
from obralidar.servidor.api import app
c = TestClient(app)
def ok(r):
    assert r.status_code < 300, (r.status_code, r.text[:800]); return r.json() if "json" in r.headers.get("content-type","") else r
p = ok(c.post("/api/proyectos", json={"nombre": "T3D", "obra": "x", "epsg": "9377"}))
t = ok(c.post("/api/odm/procesar", json={"carpeta": "/tmp/fot20", "nombre": "prueba", "motor": "lmap", "calidad": sys.argv[1]}))
while True:
    j = ok(c.get(f"/api/trabajos/{t['id']}"))
    if j["estado"] in ("listo", "error", "cancelado"): break
    time.sleep(2)
print(j["estado"], j.get("resultado"), j.get("error"))
print("\n".join((j.get("log") or [])[-8:]) if isinstance(j.get("log"), list) else str(j.get("log"))[-800:])
if j["estado"] == "listo":
    oid = j["resultado"]["orto"]
    for f in ("tif","jpg"):
        r = ok(c.get(f"/api/exportar/orto/{oid}", params={"formato": f})); print(f, len(r.content))
    import zipfile, io
    z = zipfile.ZipFile(io.BytesIO(r.content)); print(z.namelist()); print(z.read([n for n in z.namelist() if n.endswith('.prj')][0])[:120])
    e = ok(c.get("/api/proyecto")); print([v["nombre"] for v in e["vuelos"]], [o["motor"] for o in e["ortos"]])
