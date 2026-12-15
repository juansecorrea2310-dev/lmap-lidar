// Mapa en planta (OpenLayers) en el sistema de coordenadas de la obra.
/* global ol, proj4 */

const COL_SECTOR = { 0: 'rgba(51,217,115,.80)', 1: 'rgba(242,140,26,.85)', 2: 'rgba(255,40,40,.85)', 3: 'rgba(115,120,128,.75)' };
const COL_RES = { volumen: '#ff8a2a', area: '#25b7e6', distancia: '#25b7e6', perfil: '#d65cff', polilinea3d: '#39d98a', etiqueta: '#e8b018' };

function hash(s) { let h = 0; for (const c of s) h = (h * 31 + c.charCodeAt(0)) | 0; return (h >>> 0).toString(36); }

export class Mapa {
  constructor(el, cb) {
    this.el = el; this.cb = cb; this.proj = null; this.herr = null;
    this.capaFondo = new ol.layer.Tile({ zIndex: 0 });
    this.capaOrto = new ol.layer.Tile({ zIndex: 1 });
    this.capaModelo = new ol.layer.Image({ zIndex: 2, opacity: 0.85 });
    this.srcRes = new ol.source.Vector(); this.srcGruas = new ol.source.Vector(); this.srcMastiles = new ol.source.Vector();
    this.srcFotos = new ol.source.Vector(); this.srcDibujo = new ol.source.Vector();
    this.capaRes = new ol.layer.Vector({ source: this.srcRes, zIndex: 5, style: (f) => this._estiloRes(f) });
    this.capaGruas = new ol.layer.Vector({ source: this.srcGruas, zIndex: 6, style: (f) => this._estiloGrua(f) });
    this.capaMastiles = new ol.layer.Vector({ source: this.srcMastiles, zIndex: 8, style: (f) => this._estiloMastil(f) });
    this.capaFotos = new ol.layer.Vector({ source: this.srcFotos, zIndex: 7, style: new ol.style.Style({ image: new ol.style.Circle({ radius: 3.5, fill: new ol.style.Fill({ color: '#00e5ff' }), stroke: new ol.style.Stroke({ color: '#003844', width: 1 }) }) }) });
    this.capaDibujo = new ol.layer.Vector({ source: this.srcDibujo, zIndex: 9 });
    // trabajos en curso (cuadros del video, fotos, zona leída de una nube) y mi ubicación
    this.srcVivo = new ol.source.Vector(); this.srcYo = new ol.source.Vector();
    const COL_VIVO = ['#8a94a6', '#ffd24d', '#2fd07a', '#ff4d6d'];
    const estVivo = COL_VIVO.map(c => new ol.style.Style({ image: new ol.style.Circle({ radius: 3, fill: new ol.style.Fill({ color: c }), stroke: new ol.style.Stroke({ color: '#0b0f16', width: 1 }) }) }));
    this.capaVivo = new ol.layer.Vector({ source: this.srcVivo, zIndex: 10, style: (f) => estVivo[f.get('e')] || estVivo[0] });
    this.capaYo = new ol.layer.Vector({ source: this.srcYo, zIndex: 11, style: (f) => f.get('prec')
      ? new ol.style.Style({ fill: new ol.style.Fill({ color: 'rgba(66,133,244,0.15)' }), stroke: new ol.style.Stroke({ color: 'rgba(66,133,244,0.6)', width: 1 }) })
      : [new ol.style.Style({ image: new ol.style.Circle({ radius: 11, fill: new ol.style.Fill({ color: 'rgba(66,133,244,0.25)' }) }) }),
         new ol.style.Style({ image: new ol.style.Circle({ radius: 6.5, fill: new ol.style.Fill({ color: '#4285f4' }), stroke: new ol.style.Stroke({ color: '#fff', width: 2.5 }) }) })] });
    this.mapa = new ol.Map({
      target: el, layers: [this.capaFondo, this.capaOrto, this.capaModelo, this.capaRes, this.capaGruas, this.capaFotos, this.capaMastiles, this.capaDibujo, this.capaVivo, this.capaYo],
      controls: ol.control.defaults.defaults({ attributionOptions: { collapsible: true } }).extend([new ol.control.ScaleLine({ units: 'metric' })]),
      view: new ol.View({ center: [0, 0], zoom: 2 }),
    });
    this.mapa.on('pointermove', (e) => { if (!e.dragging) this.cb.alMover?.(e.coordinate); });
    this.mapa.on('singleclick', (e) => { if (this.herr === 'info') this.cb.alInfo?.(e.coordinate); else if (this.herr === 'etiqueta') this.cb.alEtiqueta?.(e.coordinate); });
    // mover grúas arrastrando el mástil
    this.trasladar = new ol.interaction.Translate({ layers: [this.capaMastiles] });
    this.trasladar.on('translateend', (e) => e.features.forEach(f => { const [x, y] = f.getGeometry().getCoordinates(); this.cb.alMoverGrua?.(f.get('id'), x, y); }));
    this.mapa.addInteraction(this.trasladar);
    this.tip = document.createElement('div'); this.tip.className = 'ol-tooltip';
    this.overlay = new ol.Overlay({ element: this.tip, offset: [14, 0], positioning: 'center-left' });
    this.mapa.addOverlay(this.overlay);
    this.fondoTipo = 'sat';
    this.dobleClic = this.mapa.getInteractions().getArray().find(i => i instanceof ol.interaction.DoubleClickZoom);
  }

  configurar(estado) {
    const c = estado.crs;
    let code;
    if (c && c.proj4 && !c.geografico) {
      code = 'OBRA:' + hash(c.proj4);
      if (!ol.proj.get(code)) { proj4.defs(code, c.proj4); ol.proj.proj4.register(proj4); }
    } else {
      code = 'LOCAL';
      if (!ol.proj.get(code)) ol.proj.addProjection(new ol.proj.Projection({ code, units: 'm' }));
    }
    const nueva = !this.proj || this.proj.getCode() !== code;
    this.proj = ol.proj.get(code);
    this.local = code === 'LOCAL';
    if (nueva) {
      this.mapa.setView(new ol.View({ projection: this.proj, center: [0, 0], zoom: 2, maxZoom: 28, constrainResolution: false }));
      this._extInicial = null;
    }
    this.fondo(this.fondoTipo);
    // encuadrar la obra la primera vez
    const ext = this.extensionObra(estado);
    if (ext && !this._extInicial) { this._extInicial = ext; this.encuadrar(ext); }
  }

  extensionObra(estado) {
    let e = null;
    const unir = (x) => { if (!x) return; e = e ? [Math.min(e[0], x[0]), Math.min(e[1], x[2]), Math.max(e[2], x[1]), Math.max(e[3], x[3])] : [x[0], x[2], x[1], x[3]]; };
    estado.vuelos.forEach(v => unir(v.extent)); estado.ortos.forEach(o => unir(o.extent));
    return e;
  }

  encuadrar(e, relleno = 40) { if (e) this.mapa.getView().fit(e, { padding: [relleno, relleno, relleno, relleno], duration: 250 }); }

  fondo(tipo) {
    this.fondoTipo = tipo;
    if (this.local || tipo === 'no') { this.capaFondo.setSource(null); return; }
    const src = tipo === 'osm' ? new ol.source.OSM({ crossOrigin: 'anonymous' }) : new ol.source.XYZ({
      url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', maxZoom: 19,
      attributions: 'Imágenes © Esri, Maxar, Earthstar Geographics', crossOrigin: 'anonymous',
    });
    this.capaFondo.setSource(src);
  }

  ortofoto(o) {
    if (!o) { this.capaOrto.setSource(null); return; }
    const t = o.teselas;
    this.capaOrto.setSource(new ol.source.TileImage({
      projection: this.proj, transition: 150,
      tileGrid: new ol.tilegrid.TileGrid({ origin: t.origen, resolutions: t.resoluciones, tileSize: t.tam, extent: [t.extent[0], t.extent[2], t.extent[1], t.extent[3]] }),
      tileUrlFunction: (c) => `/api/orto/${o.id}/tesela/${c[0]}/${c[1]}/${c[2]}.webp`,
    }));
  }

  modelo(m, opacidad) {
    if (opacidad !== undefined) this.capaModelo.setOpacity(opacidad);
    if (!m) { this.capaModelo.setSource(null); return; }
    const e = m.extent;
    this.capaModelo.setSource(new ol.source.ImageStatic({ url: m.url, imageExtent: [e[0], e[2], e[1], e[3]], projection: this.proj, interpolate: false }));
  }

  // ---------------- vectores
  resultados(lista, vueloActivo) {
    this.srcRes.clear();
    for (const r of lista) {
      if (!r.geometria || !['volumen', 'area', 'distancia', 'perfil', 'polilinea3d', 'etiqueta'].includes(r.tipo)) continue;
      if (r.vuelo && vueloActivo && r.vuelo !== vueloActivo && r.tipo !== 'distancia' && r.tipo !== 'area') continue;
      const g = r.geometria;
      const geom = r.tipo === 'etiqueta' ? new ol.geom.Point(g[0]) : (r.tipo === 'volumen' || r.tipo === 'area') ? new ol.geom.Polygon([[...g, g[0]]]) : new ol.geom.LineString(g);
      const et = r.tipo === 'etiqueta' && r.xyz ? `${r.descripcion || `P${r.numero || ''}`}\nN ${r.xyz[1].toFixed(3)}\nE ${r.xyz[0].toFixed(3)}${r.xyz[2] != null ? `\nZ ${r.xyz[2].toFixed(3)}` : ''}` : (r.etiqueta || r.titulo);
      this.srcRes.addFeature(new ol.Feature({ geometry: geom, tipo: r.tipo, etiqueta: et, id: r.id }));
    }
  }

  _estiloRes(f) {
    const col = COL_RES[f.get('tipo')] || '#25b7e6';
    if (f.get('tipo') === 'etiqueta') return [new ol.style.Style({
      image: new ol.style.Circle({ radius: 5, fill: new ol.style.Fill({ color: col }), stroke: new ol.style.Stroke({ color: '#111', width: 1.5 }) }),
      text: new ol.style.Text({ text: f.get('etiqueta'), font: '600 11.5px Consolas, monospace', fill: new ol.style.Fill({ color: '#111' }), textAlign: 'left',
        backgroundFill: new ol.style.Fill({ color: 'rgba(255,214,77,0.93)' }), padding: [3, 6, 3, 6], offsetX: 10, offsetY: -30 }) })];
    const pol = f.getGeometry().getType() === 'Polygon';
    return [new ol.style.Style({
      stroke: new ol.style.Stroke({ color: col, width: 2.2, lineDash: f.get('tipo') === 'perfil' ? [8, 5] : undefined }),
      fill: pol ? new ol.style.Fill({ color: col + '33' }) : undefined,
      text: new ol.style.Text({
        text: f.get('etiqueta'), font: '600 12px Segoe UI, sans-serif', fill: new ol.style.Fill({ color: '#fff' }),
        backgroundFill: new ol.style.Fill({ color: col + 'dd' }), padding: [2, 5, 2, 5], overflow: true,
        placement: 'point', offsetY: pol ? 0 : -12,
      }),
      geometry: pol ? undefined : (ft) => ft.getGeometry(),
    }), ...(pol ? [] : [new ol.style.Style({
      image: new ol.style.Circle({ radius: 3.5, fill: new ol.style.Fill({ color: col }) }),
      geometry: (ft) => new ol.geom.MultiPoint(ft.getGeometry().getCoordinates()),
    })])];
  }

  gruas(config, detalle) {
    this.srcGruas.clear(); this.srcMastiles.clear();
    const porId = Object.fromEntries((detalle || []).map(d => [d.id, d]));
    for (const g of config) {
      const d = porId[g.id];
      // anillo de sectores (solo si el análisis corresponde a la posición actual)
      if (d && Math.abs(d.x - g.x) < 0.01 && Math.abs(d.y - g.y) < 0.01) {
        const s = d.sectores, n = s.length, paso = d.paso, R = d.radio, r = R * 0.86;
        let i = 0;
        while (i < n) {
          let j = i; while (j + 1 < n && s[j + 1] === s[i]) j++;
          const a1 = i * paso - paso / 2, a2 = j * paso + paso / 2, pts = [];
          for (let a = a1; a <= a2 + 1e-9; a += Math.min(2, (a2 - a1))) pts.push(a);
          if (pts[pts.length - 1] < a2) pts.push(a2);
          const ring = pts.map(a => [g.x + Math.sin(a * Math.PI / 180) * R, g.y + Math.cos(a * Math.PI / 180) * R])
            .concat(pts.slice().reverse().map(a => [g.x + Math.sin(a * Math.PI / 180) * r, g.y + Math.cos(a * Math.PI / 180) * r]));
          ring.push(ring[0]);
          this.srcGruas.addFeature(new ol.Feature({ geometry: new ol.geom.Polygon([ring]), sector: s[i] }));
          i = j + 1;
        }
        for (const az of [g.az_desde, g.az_hasta]) if (az !== null && az !== undefined) {
          const a = az * Math.PI / 180;
          this.srcGruas.addFeature(new ol.Feature({ geometry: new ol.geom.LineString([[g.x, g.y], [g.x + Math.sin(a) * R, g.y + Math.cos(a) * R]]), linea: true }));
        }
      }
      this.srcGruas.addFeature(new ol.Feature({ geometry: new ol.geom.Circle([g.x, g.y], g.radio), circulo: 'pluma' }));
      if (g.contrapluma > 0) this.srcGruas.addFeature(new ol.Feature({ geometry: new ol.geom.Circle([g.x, g.y], g.contrapluma), circulo: 'contra' }));
      const fila = d && d.fila;
      const extra = fila ? fila['Extra p/ 360° (m)'] : null;
      this.srcMastiles.addFeature(new ol.Feature({ geometry: new ol.geom.Point([g.x, g.y]), id: g.id, nombre: g.nombre, extra, giro: fila ? fila['Giro libre máx. (°)'] : null }));
    }
  }

  _estiloGrua(f) {
    if (f.get('sector') !== undefined) return new ol.style.Style({ fill: new ol.style.Fill({ color: COL_SECTOR[f.get('sector')] }) });
    if (f.get('linea')) return new ol.style.Style({ stroke: new ol.style.Stroke({ color: '#4db5ff', width: 1.5, lineDash: [4, 4] }) });
    return new ol.style.Style({ stroke: new ol.style.Stroke({ color: f.get('circulo') === 'pluma' ? '#ffd24d' : 'rgba(220,220,220,.7)', width: 1.2, lineDash: [6, 5] }) });
  }

  _estiloMastil(f) {
    const ex = f.get('extra'), giro = f.get('giro');
    const sub = giro === null || giro === undefined ? '' : (ex > 0 ? `\n${giro}° libre · +${ex} m p/360°` : '\n360° libre');
    return new ol.style.Style({
      image: new ol.style.RegularShape({ points: 4, radius: 8, angle: Math.PI / 4, fill: new ol.style.Fill({ color: '#ffd24d' }), stroke: new ol.style.Stroke({ color: '#2b2000', width: 1.5 }) }),
      text: new ol.style.Text({
        text: f.get('nombre') + sub, offsetY: -22, font: '600 12px Segoe UI, sans-serif', fill: new ol.style.Fill({ color: '#1b1406' }),
        backgroundFill: new ol.style.Fill({ color: '#ffd24d' }), padding: [2, 6, 2, 6],
      }),
    });
  }

  fotos(pts) {
    this.srcFotos.clear();
    (pts || []).forEach(p => this.srcFotos.addFeature(new ol.Feature(new ol.geom.Point(p))));
  }

  vivo(pts) {
    this.srcVivo.clear();
    if (!pts || !pts.length) return;
    this.srcVivo.addFeatures(pts.map(p => { const f = new ol.Feature(new ol.geom.Point([p[0], p[1]])); f.set('e', p[2]); return f; }));
  }

  // mi ubicación (GPS del equipo): punto azul + círculo de precisión
  yo(lon, lat, precision, centrar) {
    this.srcYo.clear();
    if (lon == null) return;
    const c = ol.proj.fromLonLat([lon, lat], this.proj || 'EPSG:3857');
    this.srcYo.addFeature(new ol.Feature(new ol.geom.Point(c)));
    if (precision) { const f = new ol.Feature(new ol.geom.Circle(c, precision)); f.set('prec', true); this.srcYo.addFeature(f); }
    if (centrar) this.encuadrar(ol.extent.buffer(ol.extent.boundingExtent([c]), Math.max(40, precision || 0)), 60);
  }

  visibles({ res, gruas, fotos }) { this.capaRes.setVisible(res); this.capaGruas.setVisible(gruas); this.capaMastiles.setVisible(gruas); this.capaFotos.setVisible(fotos); }

  // ---------------- herramientas de dibujo
  herramienta(tipo) {
    this.cancelar();
    this.herr = tipo;
    this.dobleClic?.setActive(!tipo || tipo === 'info' || tipo === 'mano' || tipo === 'etiqueta');
    if (!tipo || tipo === 'info' || tipo === 'mano' || tipo === 'etiqueta') { this.el.style.cursor = tipo === 'info' ? 'help' : tipo === 'etiqueta' ? 'crosshair' : ''; return; }
    const tipoGeom = { distancia: 'LineString', perfil: 'LineString', polilinea3d: 'LineString', area: 'Polygon', poligono: 'Polygon', editar: 'Polygon', grua: 'Point' }[tipo];
    const col = tipo === 'editar' ? '#f0c419' : tipo === 'poligono' ? '#ff8a2a' : tipo === 'perfil' ? '#d65cff' : tipo === 'polilinea3d' ? '#39d98a' : '#25b7e6';
    this.dibujo = new ol.interaction.Draw({
      source: this.srcDibujo, type: tipoGeom,
      style: new ol.style.Style({
        stroke: new ol.style.Stroke({ color: col, width: 2, lineDash: [6, 4] }), fill: new ol.style.Fill({ color: col + '22' }),
        image: new ol.style.Circle({ radius: 5, stroke: new ol.style.Stroke({ color: col, width: 2 }), fill: new ol.style.Fill({ color: '#fff' }) }),
      }),
    });
    this.dibujo.on('drawstart', (e) => {
      const g = e.feature.getGeometry();
      this._esc = g.on('change', () => {
        let t = '';
        if (g.getType() === 'LineString') { t = `${g.getLength().toFixed(2)} m`; this.overlay.setPosition(g.getLastCoordinate()); }
        else if (g.getType() === 'Polygon') { t = `${g.getArea().toLocaleString('es-CO', { maximumFractionDigits: 1 })} m²`; this.overlay.setPosition(g.getInteriorPoint().getCoordinates()); }
        this.tip.textContent = t;
      });
    });
    this.dibujo.on('drawend', (e) => {
      const g = e.feature.getGeometry();
      let c = g.getType() === 'Polygon' ? g.getCoordinates()[0].slice(0, -1) : g.getType() === 'Point' ? [g.getCoordinates()] : g.getCoordinates();
      setTimeout(() => { this.srcDibujo.clear(); this.overlay.setPosition(undefined); }, 0);
      if (this._esc) ol.Observable.unByKey(this._esc);
      const t = this.herr;
      if (t !== 'grua') { this.herramienta(null); this.dobleClic?.setActive(false); setTimeout(() => this.dobleClic?.setActive(true), 400); }
      this.cb.alDibujar?.(t, c);
    });
    this.mapa.addInteraction(this.dibujo);
    this.el.style.cursor = 'crosshair';
  }

  cancelar() {
    if (this.dibujo) { this.dibujo.abortDrawing(); this.mapa.removeInteraction(this.dibujo); this.dibujo = null; }
    this.srcDibujo.clear(); this.overlay.setPosition(undefined); this.herr = null; this.el.style.cursor = '';
    this.dobleClic?.setActive(true);
  }

  deshacerPunto() { this.dibujo?.removeLastPoint(); }
  terminar() { this.dibujo?.finishDrawing(); }

  irA(geom) {
    const e = ol.extent.boundingExtent(geom);
    this.encuadrar(ol.extent.buffer(e, Math.max(10, ol.extent.getWidth(e) * 0.3)), 60);
  }

  async imagen() {
    return new Promise((ok) => {
      this.mapa.once('rendercomplete', () => {
        const s = this.mapa.getSize(), cv = document.createElement('canvas'); cv.width = s[0]; cv.height = s[1];
        const cx = cv.getContext('2d'); cx.fillStyle = '#0b0e13'; cx.fillRect(0, 0, s[0], s[1]);
        this.el.querySelectorAll('.ol-layer canvas, canvas.ol-layer').forEach(c => {
          if (c.width > 0) {
            const o = c.parentNode.style.opacity || c.style.opacity; cx.globalAlpha = o === '' ? 1 : Number(o);
            const m = c.style.transform.match(/^matrix\(([^(]*)\)$/);
            if (m) cx.setTransform(...m[1].split(',').map(Number)); else cx.setTransform(1, 0, 0, 1, 0, 0);
            try { cx.drawImage(c, 0, 0); } catch (e) { /* teselas de otro origen */ }
          }
        });
        cx.globalAlpha = 1; cx.setTransform(1, 0, 0, 1, 0, 0);
        try { ok(cv.toDataURL('image/png')); } catch (e) { ok(null); }
      });
      this.mapa.renderSync();
    });
  }
}
