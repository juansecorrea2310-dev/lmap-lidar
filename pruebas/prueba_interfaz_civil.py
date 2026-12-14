import asyncio, json
from playwright.async_api import async_playwright
J = "(u,b)=>fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}).then(r=>r.json())"
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width":1500,"height":900})
        pg.on("pageerror", lambda e: print("PAGEERROR", e))
        await pg.goto("http://127.0.0.1:8799/"); await pg.wait_for_timeout(1500)
        await pg.evaluate(f"({J})('/api/proyectos',{{nombre:'Prueba',obra:'x',epsg:'9377'}})")
        t = await pg.evaluate(f"({J})('/api/vuelos/importar',{{rutas:['/tmp/partes/parte1.laz','/tmp/partes/parte2.laz','/tmp/partes/parte3.laz'],res:0.5}})")
        for _ in range(90):
            await pg.wait_for_timeout(2000)
            j = await pg.evaluate(f"fetch('/api/trabajos/{t['id']}').then(r=>r.json())")
            if j['estado'] not in ('en cola','corriendo'): break
        print("import", j['estado'], j.get('error'))
        await pg.reload(); await pg.wait_for_timeout(3000)
        await pg.evaluate("document.querySelector('[data-h=encuadrar]').click()"); await pg.wait_for_timeout(1500)
        await pg.keyboard.press("l"); await pg.wait_for_timeout(300)
        box = await pg.evaluate("(()=>{const r=document.querySelector('#mapa').getBoundingClientRect();return [r.x,r.y,r.width,r.height]})()")
        x,y,w,h = box
        pts = [(x+w*0.35,y+h*0.5),(x+w*0.5,y+h*0.45),(x+w*0.62,y+h*0.55)]
        for i,(px,py) in enumerate(pts):
            await pg.mouse.move(px,py); await pg.wait_for_timeout(150)
            if i < len(pts)-1: await pg.mouse.click(px,py); await pg.wait_for_timeout(250)
        await pg.mouse.dblclick(*pts[-1]); await pg.wait_for_timeout(1000)
        await pg.screenshot(path="/tmp/ui_p3d_modal.png")
        await pg.select_option("[data-c=modo]", "alto")
        await pg.click(".modal .pie .btn.prim"); await pg.wait_for_timeout(2000)
        e = await pg.evaluate("fetch('/api/proyecto').then(r=>r.json())")
        r = [r for r in e['resultados'] if r['tipo']=='polilinea3d']
        print("poli:", [(q['titulo'], q['datos']['Vértices'], round(q['datos']['Cota mín. (m)'],2), round(q['datos']['Cota máx. (m)'],2)) for q in r])
        vid = e['vuelos'][0]['id']
        await pg.evaluate("document.querySelector('[data-p=terreno]').click()"); await pg.wait_for_timeout(1200)
        await pg.screenshot(path="/tmp/ui_civil.png")
        for f in ("dxf","csv","landxml"):
            st = await pg.evaluate(f"fetch('/api/exportar/civil?vuelo={vid}&formato={f}&paso=2').then(async r=>[r.status,(await r.text()).slice(0,300)])")
            print(f, st[0], st[1].replace('\n',' | ')[:220])
        await b.close()
asyncio.run(main())
