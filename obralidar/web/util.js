// Utilidades: API, avisos, modales, explorador de archivos, iconos y formato.

export async function api(ruta, opciones = {}) {
  const o = { headers: {}, ...opciones };
  if (o.json !== undefined) { o.body = JSON.stringify(o.json); o.headers['Content-Type'] = 'application/json'; delete o.json; }
  const r = await fetch(ruta, o);
  if (!r.ok) {
    let m = r.statusText;
    try { const j = await r.json(); m = j.detail || m; } catch (e) { }
    throw new Error(typeof m === 'string' ? m : JSON.stringify(m));
  }
  const t = r.headers.get('content-type') || '';
  return t.includes('json') ? r.json() : r;
}
export const get = (r) => api(r);
export const post = (r, json) => api(r, { method: 'POST', json: json ?? {} });
export const put = (r, json) => api(r, { method: 'PUT', json });
export const patch = (r, json) => api(r, { method: 'PATCH', json });
export const del = (r) => api(r, { method: 'DELETE' });

export const $ = (s, el = document) => el.querySelector(s);
export const $$ = (s, el = document) => [...el.querySelectorAll(s)];
export function h(html) { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; }
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

export function num(v, d = 2) {
  if (v === null || v === undefined || (typeof v === 'number' && !isFinite(v))) return '—';
  if (typeof v !== 'number') return esc(v);
  return v.toLocaleString('es-CO', { minimumFractionDigits: d, maximumFractionDigits: d });
}
export function bytes(n) { const u = ['B', 'KB', 'MB', 'GB']; let i = 0; while (n >= 1024 && i < 3) { n /= 1024; i++; } return `${n.toFixed(i ? 1 : 0)} ${u[i]}`; }

export const guardarPref = (k, v) => { try { localStorage.setItem('obralidar.' + k, JSON.stringify(v)); } catch (e) { } };
export const leerPref = (k, def) => { try { const v = localStorage.getItem('obralidar.' + k); return v === null ? def : JSON.parse(v); } catch (e) { return def; } };

export function aviso(texto, tipo = '', ms = 4500) {
  const el = h(`<div class="aviso ${tipo}">${texto}</div>`);
  $('#avisos').appendChild(el);
  setTimeout(() => el.remove(), ms);
}
export const fallo = (e) => aviso(esc(e.message || e), 'error', 8000);

export function modal({ titulo, cuerpo, botones = [], ancho }) {
  return new Promise((resolver) => {
    const f = h(`<div class="modal-fondo"><div class="modal"${ancho ? ` style="width:${ancho}px"` : ''}>
      <div class="cab"><h3>${titulo}</h3><button class="btn icono chico" data-x>✕</button></div>
      <div class="cuerpo"></div><div class="pie"></div></div></div>`);
    const c = $('.cuerpo', f);
    if (typeof cuerpo === 'string') c.innerHTML = cuerpo; else if (cuerpo) c.appendChild(cuerpo);
    const cerrar = (v) => { f.remove(); resolver(v); };
    $('[data-x]', f).onclick = () => cerrar(null);
    f.addEventListener('mousedown', (e) => { if (e.target === f) cerrar(null); });
    for (const b of botones) {
      const el = h(`<button class="btn ${b.clase || ''}">${b.texto}</button>`);
      el.onclick = () => { const v = b.valor ? b.valor(c) : b.texto; if (v !== false) cerrar(v); };
      $('.pie', f).appendChild(el);
    }
    if (!botones.length) $('.pie', f).remove();
    $('#modales').appendChild(f);
    const pri = $('input,select', c); if (pri) setTimeout(() => pri.focus(), 30);
  });
}

export async function preguntar(titulo, texto, valor = '') {
  return modal({
    titulo, ancho: 440, cuerpo: `<div class="ayuda" style="margin-bottom:8px">${texto}</div><input type="text" style="width:100%" value="${esc(valor)}">`,
    botones: [{ texto: 'Cancelar' }, { texto: 'Aceptar', clase: 'prim', valor: (c) => $('input', c).value }],
  }).then(v => v === 'Cancelar' ? null : v);
}
export async function confirmar(titulo, texto) {
  const v = await modal({ titulo, ancho: 440, cuerpo: `<div class="ayuda">${texto}</div>`, botones: [{ texto: 'Cancelar' }, { texto: 'Sí', clase: 'prim', valor: () => true }] });
  return v === true;
}

// --- explorador de archivos del PC donde corre el motor ---
// tipo: nube | raster | csv | gcp | carpeta
export async function explorar({ titulo, tipo = 'todo', clave = tipo, multiple = false }) {
  let ruta = leerPref('dir.' + clave, '');
  let elegido = null;
  let elegidos = [];
  const cu = h(`<div><div class="exp-ruta"><button class="btn icono" data-sub title="Subir">↑</button><input type="text" data-ruta><button class="btn" data-ir>Ir</button></div>
    <div class="exp-cont"><div class="exp-acc"></div><div class="exp-lista"></div></div>
    <div class="chico tenue" style="margin-top:6px">${tipo === 'carpeta' ? 'Entra a la carpeta y pulsa «Usar esta carpeta».' : multiple ? 'Haz clic en cada archivo para marcarlo (puedes marcar varios) y pulsa «Abrir». <a href="#" data-todos>Marcar todos</a>' : 'Doble clic para abrir.'} Los archivos son del PC donde corre el motor de LMap LiDAR.</div></div>`);
  const lista = $('.exp-lista', cu), acc = $('.exp-acc', cu), inp = $('[data-ruta]', cu);
  let padre = null, terminar;
  async function cargar(r) {
    try {
      const d = await get(`/api/explorar?ruta=${encodeURIComponent(r)}&tipo=${tipo === 'carpeta' ? 'carpeta' : tipo}`);
      ruta = d.ruta; padre = d.padre; inp.value = ruta; elegido = null; elegidos = [];
      acc.innerHTML = '';
      for (const a of d.accesos) { const b = h(`<button>📁 ${esc(a.nombre)}</button>`); b.onclick = () => cargar(a.ruta); acc.appendChild(b); }
      lista.innerHTML = '';
      const sepr = ruta && !ruta.endsWith('\\') && !ruta.endsWith('/') ? (ruta.includes('\\') ? '\\' : '/') : '';
      for (const c of d.carpetas) {
        const el = h(`<div class="exp-el">📁 <span>${esc(c)}</span></div>`);
        el.ondblclick = () => cargar(ruta ? ruta + sepr + c : c); el.onclick = el.ondblclick;
        lista.appendChild(el);
      }
      for (const a of d.archivos) {
        const el = h(`<div class="exp-el">📄 <span>${esc(a.nombre)}</span><span class="t">${bytes(a.tam)} · ${a.fecha.replace('T', ' ')}</span></div>`);
        const completo = ruta + sepr + a.nombre;
        el.dataset.archivo = completo;
        if (multiple) {
          el.onclick = () => { el.classList.toggle('sel'); elegidos = $$('.exp-el.sel', lista).map(x => x.dataset.archivo); };
        } else {
          el.onclick = () => { $$('.exp-el', lista).forEach(x => x.classList.remove('sel')); el.classList.add('sel'); elegido = completo; };
          el.ondblclick = () => { elegido = completo; terminar(); };
        }
        lista.appendChild(el);
      }
      if (!d.carpetas.length && !d.archivos.length) lista.appendChild(h('<div class="exp-el tenue">(vacía)</div>'));
    } catch (e) { fallo(e); }
  }
  const todos = $('[data-todos]', cu);
  if (todos) todos.onclick = (e) => { e.preventDefault(); $$('.exp-el[data-archivo]', lista).forEach(x => x.classList.add('sel')); elegidos = $$('.exp-el.sel', lista).map(x => x.dataset.archivo); };
  $('[data-sub]', cu).onclick = () => { if (padre !== null) cargar(padre); };
  $('[data-ir]', cu).onclick = () => cargar(inp.value);
  inp.onkeydown = (e) => { if (e.key === 'Enter') cargar(inp.value); };
  const p = modal({
    titulo, cuerpo: cu, ancho: 820, botones: [{ texto: 'Cancelar' },
    { texto: tipo === 'carpeta' ? 'Usar esta carpeta' : 'Abrir', clase: 'prim', valor: () => tipo === 'carpeta' ? (ruta || false) : multiple ? (elegidos.length ? elegidos : false) : (elegido || false) }],
  });
  terminar = () => { const b = $$('.modal .pie .btn.prim').pop(); b && b.click(); };
  cargar(ruta);
  const v = await p;
  if (!v || v === 'Cancelar') return null;
  guardarPref('dir.' + clave, tipo === 'carpeta' ? v : ruta);
  return v;
}

export function descargar(url) {
  const a = document.createElement('a'); a.href = url; a.download = ''; document.body.appendChild(a); a.click(); a.remove();
}

// --- iconos (trazos simples, 24x24) ---
const P = {
  datos: '<path d="M4 7c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z"/><path d="M4 7v5c0 1.7 3.6 3 8 3s8-1.3 8-3V7"/><path d="M4 12v5c0 1.7 3.6 3 8 3s8-1.3 8-3v-5"/>',
  terreno: '<path d="M3 19l6-9 4 6 3-4 5 7z"/><circle cx="17" cy="6" r="2"/>',
  medir: '<path d="M3 17L17 3l4 4L7 21z"/><path d="M7 13l2 2M10 10l2 2M13 7l2 2"/>',
  volumen: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M12 12l8-4.5M12 12v9M12 12L4 7.5"/>',
  comparar: '<path d="M4 17h6V7H4zM14 17h6V4h-6z"/><path d="M3 21h18"/>',
  grua: '<path d="M7 21V4M7 4h13M7 4l-3 3M7 8l4-4M18 4v5M16 9h4v3h-4zM5 21h5"/>',
  orto: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 15l5-5 4 4 3-3 6 6"/><circle cx="16" cy="9" r="1.5"/>',
  informe: '<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5M9 13h7M9 17h7M9 9h3"/>',
  distancia: '<path d="M4 20L20 4"/><circle cx="4" cy="20" r="2"/><circle cx="20" cy="4" r="2"/>',
  area: '<path d="M5 6l12-2 3 10-8 6-8-5z"/>',
  perfil: '<path d="M3 18l4-6 4 3 4-8 6 9"/><path d="M3 21h18"/>',
  poligono: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M8 12h8"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>',
  mano: '<path d="M8 13V5.5a1.5 1.5 0 013 0V12M11 11V4.5a1.5 1.5 0 013 0V12M14 11.5V6a1.5 1.5 0 013 0v8c0 4-2.5 7-6.5 7S5 18 4 15l-1-3a1.5 1.5 0 012.6-1.4L8 13"/>',
  encuadrar: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  etiqueta: '<path d="M12 21s-6-5.6-6-10a6 6 0 0 1 12 0c0 4.4-6 10-6 10z"/><circle cx="12" cy="11" r="2.2"/>',
  regla: '<path d="M3 17L17 3l4 4L7 21z"/><path d="M7 13l2 2M10 10l2 2M13 7l2 2"/>',
  zona: '<path d="M4 7l6-3 9 4-2 10-11 2z" stroke-dasharray="3 2"/>',
  polilinea3d: '<path d="M3 18l5-7 5 4 8-10"/><circle cx="3" cy="18" r="1.6"/><circle cx="8" cy="11" r="1.6"/><circle cx="13" cy="15" r="1.6"/><circle cx="21" cy="5" r="1.6"/>',
  camara: '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
  exportar: '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 19h14"/>',
  ajustes: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 00.3 1.8l.1.1a2 2 0 11-2.8 2.8l-.1-.1a1.7 1.7 0 00-1.8-.3 1.7 1.7 0 00-1 1.5V21a2 2 0 11-4 0v-.1a1.7 1.7 0 00-1.1-1.5 1.7 1.7 0 00-1.8.3l-.1.1a2 2 0 11-2.8-2.8l.1-.1a1.7 1.7 0 00.3-1.8 1.7 1.7 0 00-1.5-1H3a2 2 0 110-4h.1a1.7 1.7 0 001.5-1.1 1.7 1.7 0 00-.3-1.8l-.1-.1a2 2 0 112.8-2.8l.1.1a1.7 1.7 0 001.8.3H9a1.7 1.7 0 001-1.5V3a2 2 0 114 0v.1a1.7 1.7 0 001 1.5 1.7 1.7 0 001.8-.3l.1-.1a2 2 0 112.8 2.8l-.1.1a1.7 1.7 0 00-.3 1.8V9a1.7 1.7 0 001.5 1H21a2 2 0 110 4h-.1a1.7 1.7 0 00-1.5 1z"/>',
  red: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
};
export function icono(n) { return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${P[n] || ''}</svg>`; }

export function tablaDatos(datos) {
  if (Array.isArray(datos)) {
    if (!datos.length) return '';
    const cols = Object.keys(datos[0]);
    return `<div style="overflow:auto"><table class="tabla"><tr>${cols.map(c => `<th>${esc(c)}</th>`).join('')}</tr>${datos.map(f => `<tr>${cols.map(c => `<td class="${typeof f[c] === 'number' ? 'num' : ''}">${typeof f[c] === 'number' ? num(f[c], Number.isInteger(f[c]) ? 0 : 1) : esc(f[c] ?? '')}</td>`).join('')}</tr>`).join('')}</table></div>`;
  }
  return `<table class="tabla">${Object.entries(datos).map(([k, v]) => `<tr><th>${esc(k)}</th><td class="${typeof v === 'number' ? 'num' : ''}">${typeof v === 'number' ? num(v, 2) : esc(v)}</td></tr>`).join('')}</table>`;
}
