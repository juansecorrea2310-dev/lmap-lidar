// Vista 3D con three.js: nube de puntos, terreno con ortofoto y grúas.
import * as THREE from 'three';
import { OrbitControls } from './vendor/OrbitControls.js';

const COL_SECTOR = [0x33d973, 0xf28c1a, 0xff2020, 0x737880];
const COL_CLASE = { 0: [180, 180, 180], 1: [205, 205, 205], 2: [170, 115, 60], 3: [120, 200, 90], 4: [60, 170, 60], 5: [25, 125, 25], 6: [225, 85, 65], 7: [255, 0, 255], 9: [60, 120, 220], 17: [240, 200, 60] };

function rampa(t, paradas) { // paradas: [[t,[r,g,b]],...]
  t = Math.min(1, Math.max(0, t));
  for (let i = 1; i < paradas.length; i++) {
    if (t <= paradas[i][0]) {
      const [t0, c0] = paradas[i - 1], [t1, c1] = paradas[i], k = (t - t0) / (t1 - t0 || 1);
      return [c0[0] + (c1[0] - c0[0]) * k, c0[1] + (c1[1] - c0[1]) * k, c0[2] + (c1[2] - c0[2]) * k];
    }
  }
  return paradas[paradas.length - 1][1];
}
const TERRENO = [[0, [40, 90, 170]], [0.15, [60, 160, 110]], [0.45, [215, 205, 120]], [0.75, [160, 110, 70]], [1, [245, 245, 245]]];
const TURBO = [[0, [48, 18, 59]], [0.15, [70, 117, 237]], [0.35, [27, 229, 181]], [0.55, [164, 252, 60]], [0.7, [251, 185, 56]], [0.85, [232, 75, 13]], [1, [122, 4, 3]]];

export class Vista3D {
  constructor(el, cb) {
    this.el = el; this.cb = cb;
    this.escena = new THREE.Scene();
    this.escena.background = new THREE.Color(0x10141b);
    this.cam = new THREE.PerspectiveCamera(50, 1, 0.5, 50000);
    this.cam.up.set(0, 0, 1);
    this.rend = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    this.rend.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    el.appendChild(this.rend.domElement);
    this.ctrl = new OrbitControls(this.cam, this.rend.domElement);
    this.ctrl.enableDamping = true; this.ctrl.dampingFactor = 0.12; this.ctrl.screenSpacePanning = true;
    this.escena.add(new THREE.HemisphereLight(0xffffff, 0x444444, 2.2));
    const sol = new THREE.DirectionalLight(0xffffff, 1.4); sol.position.set(-1, -1, 2); this.escena.add(sol);
    this.grupoExa = new THREE.Group(); this.escena.add(this.grupoExa);
    this.nube = null; this.datos = null; this.sup = null; this.gruasG = null;
    this.ray = new THREE.Raycaster(); this.ray.params.Points.threshold = 0.4;
    this.rend.domElement.addEventListener('dblclick', (e) => { if (!this.selModo && !this.herr3d) this._elegir(e); });
    this._prepararSeleccion();
    this._prepararHerr3d();
    new ResizeObserver(() => this._tam()).observe(el);
    this._tam();
    const bucle = () => { requestAnimationFrame(bucle); if (this.el.offsetParent !== null) { this.ctrl.update(); this.rend.render(this.escena, this.cam); } };
    bucle();
  }

  _tam() {
    const w = this.el.clientWidth || 800, h = this.el.clientHeight || 600;
    this.rend.setSize(w, h); this.cam.aspect = w / h; this.cam.updateProjectionMatrix();
  }

  exagerar(k) { this.grupoExa.scale.set(1, 1, k); }

  limpiar() {
    for (const o of [this.nube, this.sup, this.gruasG, this.bordesG]) if (o) { this.grupoExa.remove(o); o.traverse?.(x => { x.geometry?.dispose(); x.material?.map?.dispose(); x.material?.dispose?.(); }); }
    this.nube = this.sup = this.gruasG = this.bordesG = null; this.datos = null; this._encuadrado = false;
  }

  // ------------------------------------------------ nube
  cargarNube(buf, meta) {
    const n = meta.n;
    let o = 0;
    const xyz = new Float32Array(buf, o, n * 3); o += n * 12;
    const rgb = new Uint8Array(buf, o, n * 3); o += n * 3;
    const hag = new Float32Array(buf.slice(o, o + n * 4)); o += n * 4;
    const clase = new Uint8Array(buf, o, n); o += n;
    const inten = new Uint8Array(buf, o, n);
    this.datos = { n, xyz, rgb, hag, clase, inten, meta }; this.manual = null;
    if (this.nube) { this.grupoExa.remove(this.nube); this.nube.geometry.dispose(); }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(xyz, 3));
    g.setAttribute('color', new THREE.BufferAttribute(new Uint8Array(n * 3), 3, true));
    g.computeBoundingSphere(); g.computeBoundingBox();
    this.nube = new THREE.Points(g, new THREE.PointsMaterial({ size: 2, vertexColors: true, sizeAttenuation: false }));
    this.grupoExa.add(this.nube);
    if (!this._encuadrado) this.encuadrar();
  }

  colorear(modo) {
    if (!this.datos) return;
    this._ultimoColor = modo;
    const { n, xyz, rgb, hag, clase, inten, meta } = this.datos;
    const c = this.nube.geometry.getAttribute('color').array;
    const zmin = meta.zmin - meta.origen[2], zmax = meta.zmax - meta.origen[2], dz = Math.max(zmax - zmin, 1e-3);
    for (let i = 0; i < n; i++) {
      let r, gg, b;
      if (modo === 'rgb' && meta.rgb) { r = rgb[3 * i]; gg = rgb[3 * i + 1]; b = rgb[3 * i + 2]; }
      else if (modo === 'hag' && meta.hag) { [r, gg, b] = rampa(hag[i] / 30, TURBO); }
      else if (modo === 'obs' && meta.hag) {
        if (hag[i] > 4) { r = 255; gg = 0; b = 255; } else { const k = meta.rgb ? 0.5 : 0; r = meta.rgb ? rgb[3 * i] * k : 110; gg = meta.rgb ? rgb[3 * i + 1] * k : 110; b = meta.rgb ? rgb[3 * i + 2] * k : 110; }
      } else if (modo === 'clase') {
        let cl = clase[i]; if ((cl === 0 || cl === 1) && meta.hag && Math.abs(hag[i]) < 0.25) cl = 2;
        [r, gg, b] = COL_CLASE[cl] || [200, 200, 200];
      } else if (modo === 'int' && meta.intensidad) { r = gg = b = inten[i]; }
      else { [r, gg, b] = rampa((xyz[3 * i + 2] - zmin) / dz, TERRENO); }
      c[3 * i] = r; c[3 * i + 1] = gg; c[3 * i + 2] = b;
    }
    this.nube.geometry.getAttribute('color').needsUpdate = true;
    this._pintarManual();
  }

  // ------------------------------------------------ clasificación a mano (lazo / rectángulo)
  _prepararSeleccion() {
    const cv = document.createElement('canvas');
    cv.style.cssText = 'position:absolute;inset:0;pointer-events:none;z-index:2';
    if (getComputedStyle(this.el).position === 'static') this.el.style.position = 'relative';
    this.el.appendChild(cv); this.selCanvas = cv;
    const de = this.rend.domElement;
    const xy = (e) => { const r = de.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    let pts = null;
    const dibujar = () => {
      const r = de.getBoundingClientRect(); if (cv.width !== r.width || cv.height !== r.height) { cv.width = r.width; cv.height = r.height; }
      const g = cv.getContext('2d'); g.clearRect(0, 0, cv.width, cv.height);
      if (!pts || pts.length < 2) return;
      const col = { suelo: '#c8823c', objeto: '#3ad17a', ruido: '#ff4d6d' }[this.selAccion] || '#ffd24d';
      g.strokeStyle = col; g.fillStyle = col + '33'; g.lineWidth = 2; g.setLineDash([6, 4]);
      g.beginPath(); pts.forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y)); g.closePath(); g.fill(); g.stroke();
    };
    de.addEventListener('pointerdown', (e) => {
      // en selección: clic izquierdo dibuja; rueda (zoom), clic derecho (mover) y Alt + izquierdo (girar) siguen moviendo la cámara
      if (!this.selModo || e.button !== 0 || e.altKey) return;
      e.preventDefault(); e.stopImmediatePropagation(); de.setPointerCapture(e.pointerId);
      pts = [xy(e)]; dibujar();
    }, true);
    de.addEventListener('pointermove', (e) => {
      if (!this.selModo || !pts) return;
      const p = xy(e);
      if (this.selModo === 'rect') { const [x0, y0] = pts[0]; pts = [[x0, y0], [p[0], y0], p, [x0, p[1]]]; }
      else { const u = pts[pts.length - 1]; if (Math.hypot(p[0] - u[0], p[1] - u[1]) > 4) pts.push(p); }
      dibujar();
    }, true);
    de.addEventListener('pointerup', (e) => {
      if (!this.selModo || !pts) return;
      const r = de.getBoundingClientRect(); const pol = pts; pts = null; dibujar();
      if (pol.length < 3) return;
      const ndc = pol.map(([x, y]) => [x / r.width * 2 - 1, -(y / r.height) * 2 + 1]);
      this.grupoExa.updateMatrixWorld(true); this.cam.updateMatrixWorld(true);
      const m = new THREE.Matrix4().multiplyMatrices(this.cam.projectionMatrix, this.cam.matrixWorldInverse).multiply(this.grupoExa.matrixWorld);
      const sel = { accion: this.selAccion, mvp: Array.from(m.elements), poly: ndc };
      this.marcarSeleccion(sel);
      this.cb.alSeleccionar?.(sel);
    }, true);
  }

  // ------------------------------------------------ herramientas 3D: medir, etiqueta, polilínea, zona
  _prepararHerr3d() {
    const de = this.rend.domElement;
    this.herr3d = null; this.tmpPts = [];
    this.tmpG = new THREE.Group(); this.grupoExa.add(this.tmpG);
    this.extrasG = new THREE.Group(); this.grupoExa.add(this.extrasG);
    let ab = null;
    de.addEventListener('pointerdown', (e) => { if (this.herr3d && e.button === 0) ab = [e.clientX, e.clientY]; });
    de.addEventListener('pointerup', (e) => {
      if (!this.herr3d || !ab || e.button !== 0) return;
      const mov = Math.hypot(e.clientX - ab[0], e.clientY - ab[1]); ab = null;
      if (mov > 5) return;                       // fue un arrastre para girar
      const p = this._tocar(e); if (!p) return;
      this.tmpPts.push(p); this._pintarTmp();
      this.cb.alClic3d?.(this.herr3d, p, this.tmpPts);
    });
    de.addEventListener('dblclick', () => {
      if (!['poli', 'zona'].includes(this.herr3d)) return;
      const P = this.tmpPts;   // el doble clic ya sumó dos veces el mismo punto
      while (P.length > 1 && P[P.length - 1].distanceTo(P[P.length - 2]) < 0.05) P.pop();
      this.terminarTmp();
    });
  }

  herramienta3d(h) { this.herr3d = h; this.tmpPts = []; this._pintarTmp(); this.rend.domElement.style.cursor = h ? 'crosshair' : ''; }
  quitarUltimo() { this.tmpPts.pop(); this._pintarTmp(); }
  terminarTmp() {
    const pts = this.tmpPts.slice(); const h = this.herr3d;
    this.tmpPts = []; this._pintarTmp();
    if (pts.length) this.cb.alTerminar3d?.(h, pts);
  }

  _tocar(e) {
    const r = this.rend.domElement.getBoundingClientRect();
    const p = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    this.ray.setFromCamera(p, this.cam);
    const objs = [this.sup, this.nube].filter(o => o && o.visible);
    const hit = this.ray.intersectObjects(objs, false)[0];
    if (!hit) return null;
    const pt = hit.point.clone(); pt.z /= this.grupoExa.scale.z;
    return pt;
  }

  _linea(pts, color, ancho = 1) {
    const g = new THREE.BufferGeometry().setFromPoints(pts);
    const l = new THREE.Line(g, new THREE.LineBasicMaterial({ color, depthTest: false, linewidth: ancho }));
    l.renderOrder = 9; return l;
  }

  _marcas(pts, color, tam = 9) {
    const g = new THREE.BufferGeometry().setFromPoints(pts);
    const m = new THREE.Points(g, new THREE.PointsMaterial({ color, size: tam, sizeAttenuation: false, depthTest: false }));
    m.renderOrder = 10; return m;
  }

  _vaciar(G) { while (G.children.length) { const o = G.children.pop(); o.geometry?.dispose(); o.material?.map?.dispose(); o.material?.dispose(); } }

  _pintarTmp() {
    this._vaciar(this.tmpG);
    const P = this.tmpPts; if (!P.length) return;
    const col = { medir: 0x25b7e6, etiqueta: 0xffd24d, poli: 0x39d98a, zona: 0xf0c419 }[this.herr3d] || 0xffffff;
    this.tmpG.add(this._marcas(P, col));
    if (P.length > 1) this.tmpG.add(this._linea(this.herr3d === 'zona' && P.length > 2 ? [...P, P[0]] : P, col));
  }

  // resultados guardados (etiquetas, polilíneas 3D, distancias 3D) dibujados en el 3D
  extras(lista, origen) {
    this._vaciar(this.extrasG);
    if (!lista || !origen) return;
    const V = (q) => new THREE.Vector3(q[0] - origen[0], q[1] - origen[1], (q[2] ?? origen[2]) - origen[2]);
    for (const r of lista) {
      if (r.tipo === 'etiqueta' && r.xyz && r.xyz[2] != null) {
        const p = V(r.xyz);
        this.extrasG.add(this._marcas([p], 0xffd24d, 10));
        this.extrasG.add(this._etiqueta(`${r.descripcion || `P${r.numero || ''}`}  N ${r.xyz[1].toFixed(3)}  E ${r.xyz[0].toFixed(3)}  Z ${r.xyz[2].toFixed(3)}`, p.x, p.y, p.z + 1.5));
      } else if (r.tipo === 'polilinea3d' && r.xyz) {
        const P = r.xyz.filter(q => q[2] != null).map(V); if (P.length < 2) continue;
        this.extrasG.add(this._linea(P, 0x39d98a)); this.extrasG.add(this._marcas(P, 0x39d98a, 4));
      } else if (r.tipo === 'distancia' && Array.isArray(r.xyz) && Array.isArray(r.xyz[0])) {
        const P = r.xyz.map(V);
        this.extrasG.add(this._linea(P, 0x25b7e6)); this.extrasG.add(this._marcas(P, 0x25b7e6, 8));
        const m = P[0].clone().add(P[1]).multiplyScalar(0.5);
        this.extrasG.add(this._etiqueta(r.etiqueta || r.titulo, m.x, m.y, m.z + 1.5));
      }
    }
  }

  modoSeleccion(modo, accion) {   // modo: null | 'lazo' | 'rect'
    this.selModo = modo; this.selAccion = accion;
    this.ctrl.enabled = true;
    this.rend.domElement.style.cursor = modo ? 'crosshair' : '';
  }

  _dentro(sel) {
    // índices de la muestra que se ven dentro del polígono (a cualquier profundidad)
    if (!this.datos) return [];
    const { n, xyz } = this.datos, e = sel.mvp, P = sel.poly, out = [];
    let x0 = 9, x1 = -9, y0 = 9, y1 = -9; for (const [a, b] of P) { x0 = Math.min(x0, a); x1 = Math.max(x1, a); y0 = Math.min(y0, b); y1 = Math.max(y1, b); }
    for (let i = 0; i < n; i++) {
      const x = xyz[3 * i], y = xyz[3 * i + 1], z = xyz[3 * i + 2];
      const w = e[3] * x + e[7] * y + e[11] * z + e[15]; if (w <= 1e-9) continue;
      const px = (e[0] * x + e[4] * y + e[8] * z + e[12]) / w, py = (e[1] * x + e[5] * y + e[9] * z + e[13]) / w;
      if (px < x0 || px > x1 || py < y0 || py > y1) continue;
      let ins = false;
      for (let a = 0, b = P.length - 1; a < P.length; b = a++) {
        if ((P[a][1] > py) !== (P[b][1] > py) && px < (P[b][0] - P[a][0]) * (py - P[a][1]) / (P[b][1] - P[a][1]) + P[a][0]) ins = !ins;
      }
      if (ins) out.push(i);
    }
    return out;
  }

  marcarSeleccion(sel) {
    if (!this.datos) return 0;
    if (!this.manual || this.manual.length !== this.datos.n) this.manual = new Int8Array(this.datos.n).fill(-1);
    const cod = { suelo: 2, objeto: 1, ruido: 7 }[sel.accion];
    const idx = this._dentro(sel);
    for (const i of idx) this.manual[i] = cod;
    this._pintarManual();
    return idx.length;
  }

  limpiarManual() { this.manual = null; if (this._ultimoColor) this.colorear(this._ultimoColor); }

  _pintarManual() {
    if (!this.manual || !this.nube) return;
    const c = this.nube.geometry.getAttribute('color').array, m = this.manual;
    for (let i = 0; i < m.length; i++) {
      if (m[i] < 0) continue;
      const k = m[i] === 2 ? [200, 130, 60] : m[i] === 1 ? [58, 209, 122] : [16, 20, 27];
      c[3 * i] = k[0]; c[3 * i + 1] = k[1]; c[3 * i + 2] = k[2];
    }
    this.nube.geometry.getAttribute('color').needsUpdate = true;
  }

  tamPunto(t) { if (this.nube) this.nube.material.size = t; }
  verNube(v) { if (this.nube) this.nube.visible = v; }

  encuadrar() {
    const obj = this.nube || this.sup;
    if (!obj) return;
    const caja = new THREE.Box3().setFromObject(obj);
    const c = caja.getCenter(new THREE.Vector3()), t = caja.getSize(new THREE.Vector3());
    const d = Math.max(t.x, t.y) * 0.9 + 20;
    this.ctrl.target.copy(c);
    this.cam.position.set(c.x - d * 0.55, c.y - d * 0.75, c.z + d * 0.6);
    this.cam.near = Math.max(0.1, d / 5000); this.cam.far = d * 30; this.cam.updateProjectionMatrix();
    this.ray.params.Points.threshold = Math.max(0.15, d / 1500);
    this._encuadrado = true;
  }

  // ------------------------------------------------ superficie
  async cargarSuperficie(m, orto, origen, modo = 'orto') {
    if (modo !== 'orto') orto = null;
    if (this.sup) { this.grupoExa.remove(this.sup); this.sup.geometry.dispose(); this.sup.material.map?.dispose(); this.sup.material.dispose(); this.sup = null; }
    if (!m) return;
    const { filas, cols, x0, y0, paso, z } = m;
    const pos = new Float32Array(filas * cols * 3), uv = new Float32Array(filas * cols * 2);
    const oe = orto ? [orto.extent[0] - origen[0], orto.extent[1] - origen[0], orto.extent[2] - origen[1], orto.extent[3] - origen[1]] : null;
    for (let f = 0; f < filas; f++) for (let c = 0; c < cols; c++) {
      const i = f * cols + c, x = x0 + c * paso, y = y0 - f * paso;
      pos[3 * i] = x; pos[3 * i + 1] = y; pos[3 * i + 2] = z[i] ?? 0;
      if (oe) { uv[2 * i] = (x - oe[0]) / (oe[1] - oe[0]); uv[2 * i + 1] = (y - oe[2]) / (oe[3] - oe[2]); }
    }
    const idx = [];
    for (let f = 0; f < filas - 1; f++) for (let c = 0; c < cols - 1; c++) {
      const a = f * cols + c, b = a + 1, d = a + cols, e = d + 1;
      if (z[a] === null || z[b] === null || z[d] === null || z[e] === null) continue;
      idx.push(a, d, b, b, d, e);
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    g.setAttribute('uv', new THREE.BufferAttribute(uv, 2));
    g.setIndex(idx.length > 65535 ? new THREE.Uint32BufferAttribute(idx, 1) : new THREE.Uint16BufferAttribute(idx, 1));
    g.computeVertexNormals();
    let mat;
    if (orto) {
      const tex = await new THREE.TextureLoader().loadAsync(`/api/orto/${orto.id}/imagen.webp?lado=4096`);
      tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 8;
      mat = new THREE.MeshLambertMaterial({ map: tex, side: THREE.DoubleSide, transparent: true, alphaTest: 0.5 });
    } else if (modo === 'homogenea') {
      // un solo color con buena luz, como en Cyclone 3DR: se lee el relieve por las sombras
      mat = new THREE.MeshStandardMaterial({ color: 0xc9a75a, roughness: 0.78, metalness: 0.08, side: THREE.DoubleSide, flatShading: false });
    } else {
      // color por cota
      const col = new Float32Array(filas * cols * 3);
      let lo = Infinity, hi = -Infinity; for (const v of z) if (v !== null) { if (v < lo) lo = v; if (v > hi) hi = v; }
      for (let i = 0; i < filas * cols; i++) { const [r, gg, b] = rampa(((z[i] ?? lo) - lo) / (hi - lo || 1), TERRENO); col[3 * i] = r / 255; col[3 * i + 1] = gg / 255; col[3 * i + 2] = b / 255; }
      g.setAttribute('color', new THREE.BufferAttribute(col, 3));
      mat = new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide });
    }
    this.sup = new THREE.Mesh(g, mat);
    this.grupoExa.add(this.sup);
    if (!this._encuadrado) this.encuadrar();
  }

  // ------------------------------------------------ bordes (líneas de quiebre)
  bordes(q) {
    if (this.bordesG) { this.grupoExa.remove(this.bordesG); this.bordesG.traverse(x => { x.geometry?.dispose(); x.material?.dispose?.(); }); this.bordesG = null; }
    if (!q) return;
    const G = new THREE.Group();
    const alto = Math.max(0.1, (q.res || 0.5) * 0.4);
    for (const [lista, color] of [[q.cresta, 0xff3030], [q.pie, 0x3050ff]]) {
      if (!lista?.length) continue;
      const a = new Float32Array(lista.length * 3);
      lista.forEach((p, i) => { a[3 * i] = p[0]; a[3 * i + 1] = p[1]; a[3 * i + 2] = p[2] + alto; });
      const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(a, 3));
      G.add(new THREE.Points(g, new THREE.PointsMaterial({ color, size: 3, sizeAttenuation: false })));
    }
    this.bordesG = G; this.grupoExa.add(G);
  }

  // ------------------------------------------------ grúas
  gruas(detalle, origen, visible = true) {
    if (this.gruasG) { this.grupoExa.remove(this.gruasG); this.gruasG.traverse(x => { x.geometry?.dispose(); x.material?.map?.dispose(); x.material?.dispose?.(); }); this.gruasG = null; }
    if (!detalle || !detalle.length || !visible) return;
    const G = new THREE.Group();
    for (const d of detalle) {
      const cx = d.x - origen[0], cy = d.y - origen[1], zb = d.cota_base - origen[2], zp = d.cota_pluma - origen[2];
      const h = zp - zb + 4;
      const mast = new THREE.Mesh(new THREE.CylinderGeometry(0.8, 0.8, h, 12), new THREE.MeshLambertMaterial({ color: 0xffc83d }));
      mast.rotation.x = Math.PI / 2; mast.position.set(cx, cy, zb + h / 2); G.add(mast);
      const n = d.sectores.length, pts = [], cols = [];
      for (let i = 0; i <= n; i++) {
        const a = ((i % n) - 0.5) * d.paso * Math.PI / 180;
        pts.push(cx + Math.sin(a) * d.radio, cy + Math.cos(a) * d.radio, zp);
        const c = new THREE.Color(COL_SECTOR[d.sectores[Math.min(i, n - 1)]]); cols.push(c.r, c.g, c.b);
      }
      const lg = new THREE.BufferGeometry();
      lg.setAttribute('position', new THREE.Float32BufferAttribute(pts, 3)); lg.setAttribute('color', new THREE.Float32BufferAttribute(cols, 3));
      G.add(new THREE.Line(lg, new THREE.LineBasicMaterial({ vertexColors: true })));
      // disco translúcido del barrido de la pluma
      const disco = new THREE.Mesh(new THREE.RingGeometry(1, d.radio, 96), new THREE.MeshBasicMaterial({ color: 0xffd24d, transparent: true, opacity: 0.08, side: THREE.DoubleSide, depthWrite: false }));
      disco.position.set(cx, cy, zp); G.add(disco);
      // pluma apuntando al primer azimut pedido (o al norte)
      const az = ((d.az_desde ?? 0)) * Math.PI / 180;
      const pl = new THREE.Mesh(new THREE.BoxGeometry(1.2, d.radio, 1.2), new THREE.MeshLambertMaterial({ color: 0xffc83d }));
      pl.position.set(cx + Math.sin(az) * d.radio / 2, cy + Math.cos(az) * d.radio / 2, zp + 0.6); pl.rotation.z = -az; G.add(pl);
      G.add(this._etiqueta(d.nombre, cx, cy, zp + 7));
    }
    this.gruasG = G; this.grupoExa.add(G);
  }

  _etiqueta(txt, x, y, z) {
    const cv = document.createElement('canvas'), cx = cv.getContext('2d');
    cx.font = '600 44px Segoe UI, sans-serif'; const w = cx.measureText(txt).width + 36;
    cv.width = w; cv.height = 70; cx.font = '600 44px Segoe UI, sans-serif';
    cx.fillStyle = '#ffd24d'; cx.beginPath(); cx.roundRect(0, 0, w, 70, 14); cx.fill();
    cx.fillStyle = '#1b1406'; cx.fillText(txt, 18, 50);
    const t = new THREE.CanvasTexture(cv); t.colorSpace = THREE.SRGBColorSpace;
    const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, depthTest: false, sizeAttenuation: false }));
    s.scale.set(0.00045 * w, 0.00045 * 70, 1); s.position.set(x, y, z); s.renderOrder = 10;
    return s;
  }

  _elegir(e) {
    const r = this.rend.domElement.getBoundingClientRect();
    const p = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    this.ray.setFromCamera(p, this.cam);
    const objs = [this.nube, this.sup].filter(o => o && o.visible);
    const hit = this.ray.intersectObjects(objs, false)[0];
    if (!hit) return;
    const k = this.grupoExa.scale.z;
    const pt = hit.point.clone(); pt.z /= k;
    this.cb.alElegir?.(pt, hit.index);
  }

  captura() { return this.rend.domElement.toDataURL('image/png'); }
}
