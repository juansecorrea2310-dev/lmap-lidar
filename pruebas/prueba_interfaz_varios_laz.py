import asyncio
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width":1500,"height":900})
        pg.on("pageerror", lambda e: print("PAGEERROR", e))
        await pg.goto("http://127.0.0.1:8799/"); await pg.wait_for_timeout(2000)
        await pg.evaluate("fetch('/api/proyectos',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({nombre:'Prueba',obra:'x',epsg:'9377'})})")
        await pg.evaluate("localStorage.setItem('lmap.dir.nube', JSON.stringify('/tmp/partes'))")
        await pg.reload(); await pg.wait_for_timeout(2500)
        await pg.evaluate("document.querySelector('[data-p=datos]')?.click()"); await pg.wait_for_timeout(800)
        await pg.evaluate("document.querySelector('[data-i=nube]').click()"); await pg.wait_for_timeout(800)
        await pg.fill("[data-ruta]", "/tmp/partes"); await pg.click("[data-ir]"); await pg.wait_for_timeout(800)
        await pg.click("[data-todos]"); await pg.wait_for_timeout(300)
        await pg.screenshot(path="/tmp/ui_sel.png")
        await pg.click(".modal .pie .btn.prim"); await pg.wait_for_timeout(800)
        await pg.screenshot(path="/tmp/ui_modo.png")
        await pg.click("text=Unir en un solo vuelo"); 
        for _ in range(90):
            await pg.wait_for_timeout(2000)
            t = await pg.evaluate("fetch('/api/trabajos').then(r=>r.json())")
            t = t if isinstance(t, list) else t.get('trabajos', [])
            if t and all(x['estado'] not in ('en cola','corriendo') for x in t): break
        print([ (x['titulo'], x['estado'], x.get('error')) for x in t])
        e = await pg.evaluate("fetch('/api/proyecto').then(r=>r.json())")
        print([(v['nombre'], v['n_total'], v.get('tiene_dtm')) for v in e['vuelos']])
        vid = e['vuelos'][0]['id']
        r = await pg.evaluate(f"fetch('/api/exportar/las',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{vuelo:'{vid}'}})}}).then(r=>r.json())")
        for _ in range(60):
            await pg.wait_for_timeout(2000)
            j = await pg.evaluate(f"fetch('/api/trabajos/{r['id']}').then(r=>r.json())")
            if j['estado'] not in ('en cola','corriendo'): break
        print("exportar:", j['estado'], j.get('resultado'), j.get('error'))
        await b.close()
asyncio.run(main())
