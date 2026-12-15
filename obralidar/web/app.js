// LMap LiDAR — interfaz web. Habla con el motor Python por /api.
import { api, get, post, put, patch, del, $, $$, h, esc, num, bytes, aviso, fallo, modal, preguntar, confirmar, explorar, descargar, icono, tablaDatos, guardarPref, leerPref } from './util.js';
import { Mapa } from './mapa.js';

const E = {
  estado: null, vueloId: leerPref('vuelo', null), ortoId: null, modelo: '', difId: null, vista: 'mapa', panel: 'datos',
  trabajos: [], cbTrab: {}, vistos: {}, fotos: null, perfil: null, tres: null, clave3d: null, info: {},
};
let mapa = null;

// =========================================================================== arranque
async function iniciar() {
  try { E.info = await get('/api/info'); } catch (e) { }
  const l = await get('/api/proyectos');
  if (l.abierto) { await abrirEstado(await get('/api/proyecto')); }
  else pintarInicio(l);
  sondearTrabajos();
  setTimeout(revisarActualizacion, 1500);
}

// =========================================================================== actualizaciones
async function revisarActualizacion(silencioso = true) {
  try {
    const r = await get('/api/actualizacion');
    E.actualizacion = r;
    if (r.hay_nueva) {
      const b = $('#btAct'); if (b) { b.hidden = false; b.textContent = `⬆ Versión ${r.disponible.version} disponible`; }
      if (silencioso && r.config.buscar_al_abrir) aviso(`Hay una versión nueva de LMap LiDAR: <b>${esc(r.disponible.version)}</b>. <a href="#" onclick="window.__ajustes();return false">Ver e instalar</a>`, 'ok', 15000);
    }
    return r;
  } catch (e) { if (!silencioso) fallo(e); }
}
window.__ajustes = () => abrirAjustes();

async function abrirAjustes() {
  const cu = h(`<div>
    <div class="seccion"><h3>Versión</h3><div class="fila esp"><div>LMap LiDAR <b data-ver>${esc(E.info.version || '')}</b></div><button class="btn chico" data-buscar>Buscar actualizaciones</button></div>
      <div data-estado class="ayuda" style="margin-top:8px"></div></div>
    <div class="seccion"><h3>Origen de las actualizaciones</h3>
      <div class="fila"><input type="text" data-origen class="crece" placeholder="carpeta (red, OneDrive) o https://…"><button class="btn" data-carp>Carpeta…</button></div>
      <label class="ck" style="margin-top:8px"><input type="checkbox" data-auto>Buscar al abrir la app</label>
      <div class="ayuda" style="margin-top:8px">Pon aquí una <b>carpeta compartida</b> de la oficina (o de OneDrive/Drive sincronizado) o una dirección web.
      Cuando se publica una versión nueva ahí (<span class="mono">version.json</span> + zip), cada PC la ve y la instala con un clic.
      Las obras y la carpeta <span class="mono">.venv</span> nunca se tocan, y la versión anterior queda respaldada.</div>
      <div class="fila" style="margin-top:8px;justify-content:flex-end"><button class="btn" data-guardar>Guardar</button></div></div>
    ${E.info.red ? `<div class="seccion"><h3>Red</h3><div class="mono">http://${esc(E.info.ip)}:${E.info.puerto}</div></div>` : ''}
  </div>`);
  const pintar = (r) => {
    $('[data-origen]', cu).value = r.config.origen || '';
    $('[data-auto]', cu).checked = !!r.config.buscar_al_abrir;
    const st = $('[data-estado]', cu);
    if (r.error) st.innerHTML = `<span style="color:var(--acento2)">${esc(r.error)}</span>`;
    else if (r.hay_nueva) {
      st.innerHTML = `<b style="color:var(--ok)">Versión ${esc(r.disponible.version)} disponible</b> (${esc(r.disponible.fecha || '')})<br>${esc(r.disponible.notas || '').replace(/\n/g, '<br>')}
        <div style="margin-top:10px"><button class="btn prim" data-inst>Instalar y reiniciar</button></div>`;
      $('[data-inst]', st).onclick = () => instalarActualizacion(st);
    } else st.innerHTML = `<span style="color:var(--ok)">✔ Tienes la última versión.</span>`;
  };
  $('[data-buscar]', cu).onclick = async () => { $('[data-estado]', cu).textContent = 'Buscando…'; const r = await revisarActualizacion(false); if (r) pintar(r); };
  $('[data-carp]', cu).onclick = async () => { const c = await explorar({ titulo: 'Carpeta de actualizaciones', tipo: 'carpeta', clave: 'act' }); if (c) $('[data-origen]', cu).value = c; };
  $('[data-guardar]', cu).onclick = async () => {
    try { const r = await put('/api/actualizacion/config', { origen: $('[data-origen]', cu).value, buscar_al_abrir: $('[data-auto]', cu).checked }); E.actualizacion = r; pintar(r); aviso('Ajustes guardados', 'ok'); } catch (e) { fallo(e); }
  };
  modal({ titulo: 'Ajustes y actualizaciones', cuerpo: cu, ancho: 620 });
  const r = E.actualizacion || await revisarActualizacion(false);
  if (r) pintar(r);
}

async function instalarActualizacion(st) {
  st.innerHTML = '<div class="giro" style="display:inline-block;vertical-align:middle"></div> Instalando actualización…';
  lanzar(post('/api/actualizacion/instalar'), async (res) => {
    if (!res || !res.instalada) { st.textContent = res?.mensaje || 'Nada que instalar'; return; }
    st.innerHTML = `<b style="color:var(--ok)">Versión ${esc(res.version)} instalada.</b> Reiniciando…`;
    await post('/api/reiniciar').catch(() => { });
    reiniciando(res.version);
  });
}

function reiniciando(version) {
  document.body.appendChild(h(`<div class="modal-fondo" style="z-index:300"><div class="caja" style="text-align:center;min-width:320px">
    <div class="giro" style="margin:0 auto 12px;width:28px;height:28px"></div><b>Reiniciando LMap LiDAR ${esc(version)}…</b>
    <div class="ayuda" style="margin-top:6px">Si la ventana se cierra, ábrela de nuevo desde el acceso directo.</div></div></div>`));
  const t0 = Date.now();
  const probar = async () => {
    try { const i = await get('/api/info'); if (i.version === version) { location.reload(); return; } } catch (e) { }
    if (Date.now() - t0 < 90000) setTimeout(probar, 1500);
  };
  setTimeout(probar, 3000);
}

// =========================================================================== inicio (obras)
function pintarInicio(l) {
  $('#app').hidden = true; $('#inicio').hidden = false;
  const cont = $('#listaObras'); cont.innerHTML = '';
  if (!l.proyectos.length) cont.appendChild(h(`<div class="vacio" style="grid-column:1/-1">Todavía no hay obras. Crea la primera a la derecha →</div>`));
  for (const p of l.proyectos) {
    const el = h(`<div class="tarj-obra"><h3>${esc(p.nombre)}</h3><div class="tenue">${esc(p.obra || '')}</div>
      <div class="pie"><span class="badge lidar">${p.vuelos} vuelos</span><span class="badge foto">${p.ortos} ortofotos</span>
      <span class="badge">${p.modificado.replace('T', ' ')}</span></div></div>`);
    el.onclick = async () => { try { await abrirEstado(await post('/api/proyectos/abrir', { carpeta: p.carpeta })); } catch (e) { fallo(e); } };
    el.title = p.carpeta;
    cont.appendChild(el);
  }
  $('#verIni').textContent = E.info.version ? `Versión ${E.info.version}` : '';
  $('#infoRed').innerHTML = E.info.red ? `Modo red activo: desde otros PCs entra a <b>http://${esc(E.info.ip)}:${E.info.puerto}</b>`
    : 'Para usarla desde otros PCs, abre LMap LiDAR con <b>«ABRIR en red»</b>.';
}

$('#btCrear').onclick = async () => {
  let epsg = $('#nEpsg').value;
  if (epsg === 'otro') { epsg = await preguntar('Sistema de coordenadas', 'Código EPSG (p. ej. 9377, 32618) o definición WKT/PROJ:'); if (!epsg) return; }
  try {
    const e = await post('/api/proyectos', { nombre: $('#nNombre').value || 'Obra', obra: $('#nObra').value, epsg });
    await abrirEstado(e); aviso('Obra creada. Empieza importando una nube LAS/LAZ o una ortofoto.', 'ok');
  } catch (e) { fallo(e); }
};
$('#btAbrirCarpeta').onclick = async () => {
  const c = await explorar({ titulo: 'Carpeta de la obra (contiene proyecto.json)', tipo: 'carpeta', clave: 'obra' });
  if (c) try { await abrirEstado(await post('/api/proyectos/abrir', { carpeta: c })); } catch (e) { fallo(e); }
};
$('#btInicio').onclick = async () => { await post('/api/proyectos/cerrar'); E.estado = null; pintarInicio(await get('/api/proyectos')); };

// =========================================================================== app
async function abrirEstado(estado) {
  $('#inicio').hidden = true; $('#app').hidden = false;
  E.estado = estado;
  if (!mapa) crearMapa();
  if (!estado.vuelos.find(v => v.id === E.vueloId)) E.vueloId = ultimo(estado.vuelos)?.id || null;
  E.ortoId = ultimo(estado.ortos)?.id || null;
  E.modelo = estado.ortos.length ? '' : (estado.vuelos.length ? 'cota_dsm' : '');
  E.clave3d = null; E.tres?.limpiar();
  pintarRail();
  sincronizar(true);
  verPanel(E.panel);
}

const ultimo = (l) => l.length ? l[l.length - 1] : null;
const vuelo = () => E.estado?.vuelos.find(v => v.id === E.vueloId);
const orto = () => E.estado?.ortos.find(o => o.id === E.ortoId);

// ---------------- etiquetas de coordenadas: listar, renombrar, borrar y guardar
function seccionEtiquetas(c) {
  const et = E.estado.resultados.filter(r => r.tipo === 'etiqueta');
  const s = h(`<div class="seccion"><h3>Etiquetas (${et.length})</h3>
    ${et.length ? `<div class="chico" style="max-height:220px;overflow:auto">${et.map(r => `<div class="fila esp" style="gap:6px;padding:3px 0;border-bottom:1px solid var(--borde)">
      <span class="mono" style="font-size:11.5px"><b>${esc(r.descripcion || `P${r.numero || ''}`)}</b> N ${num(r.xyz?.[1], 3)} · E ${num(r.xyz?.[0], 3)}${r.xyz?.[2] != null ? ` · Z ${num(r.xyz[2], 3)}` : ''}</span>
      <span style="white-space:nowrap"><button class="btn chico" data-ren="${r.id}" title="Nombre / descripción">✎</button><button class="btn chico" data-ir="${r.id}" title="Ver en el mapa">◎</button><button class="btn chico peligro" data-del="${r.id}" title="Borrar">✕</button></span></div>`).join('')}</div>
      <div class="fila" style="gap:6px;margin-top:8px;flex-wrap:wrap"><button class="btn chico" data-g="csv">Guardar CSV (PNEZD)</button><button class="btn chico" data-g="txt">Guardar TXT</button><button class="btn chico" data-g="dxf">Guardar DXF</button><button class="btn chico peligro" data-todas>Borrar todas</button></div>`
      : '<div class="ayuda">Con la herramienta <b>Etiqueta (E)</b>, en la planta o en el 3D, marcas Norte, Este y cota donde hagas clic.</div>'}</div>`);
  $$('[data-del]', s).forEach(b => b.onclick = () => del(`/api/resultados/${b.dataset.del}`).then(refrescar).catch(fallo));
  $$('[data-ren]', s).forEach(b => b.onclick = async () => { const r = et.find(x => x.id === b.dataset.ren); const n = await preguntar('Nombre de la etiqueta', 'Nombre o descripción (sale en el CSV y el DXF):', r.descripcion || `P${r.numero || ''}`); if (n) patch(`/api/resultados/${r.id}`, { descripcion: n }).then(refrescar).catch(fallo); });
  $$('[data-ir]', s).forEach(b => b.onclick = () => { const r = et.find(x => x.id === b.dataset.ir); if (E.vista !== 'mapa') cambiarVista('mapa'); mapa.irA([r.geometria[0]]); });
  $$('[data-g]', s).forEach(b => b.onclick = () => descargar(`/api/exportar/etiquetas?formato=${b.dataset.g}`));
  $('[data-todas]', s)?.addEventListener('click', async () => { if (await confirmar('Borrar todas las etiquetas', `Se borran las <b>${et.length}</b> etiquetas.`)) del('/api/etiquetas').then(refrescar).catch(fallo); });
  c.appendChild(s);
}

// ---------------- ajustar la nube a un punto conocido (coordenadas y/o cota)
async function ajustarVuelo(v) {
  const et = E.estado.resultados.filter(r => r.tipo === 'etiqueta' && r.vuelo === v.id && r.xyz && r.xyz[2] != null);
  const a = v.ajuste || [0, 0, 0];
  const cu = h(`<div>
    <div class="ayuda" style="margin-bottom:8px">Pon una <b>etiqueta</b> (E) sobre un punto que conozcas (mojón, BM, esquina de placa), elígela aquí y escribe sus coordenadas reales. Toda la nube, el terreno, las medidas y las etiquetas de este vuelo se mueven lo mismo.</div>
    <div class="rejilla2"><label>Punto medido</label><select data-et>${et.length ? et.map(r => `<option value="${r.id}">${esc(r.descripcion || `P${r.numero || ''}`)} · N ${num(r.xyz[1], 3)} · E ${num(r.xyz[0], 3)} · Z ${num(r.xyz[2], 3)}</option>`).join('') : '<option value="">(sin etiquetas: escribe el desplazamiento abajo)</option>'}</select>
      <label>Norte real</label><input type="number" step="0.001" data-k="n" placeholder="vacío = no mover en Norte">
      <label>Este real</label><input type="number" step="0.001" data-k="e" placeholder="vacío = no mover en Este">
      <label>Cota real</label><input type="number" step="0.001" data-k="z" placeholder="vacío = no mover en cota"></div>
    <div class="tenue chico" style="margin:10px 0 4px">… o el desplazamiento directo (m):</div>
    <div class="fila" style="gap:6px"><span>ΔE</span><input type="number" step="0.001" data-d="dx" value="0" style="width:80px"><span>ΔN</span><input type="number" step="0.001" data-d="dy" value="0" style="width:80px"><span>ΔZ</span><input type="number" step="0.001" data-d="dz" value="0" style="width:80px"></div>
    <div class="chico" data-res style="margin-top:10px"></div>
    ${a.some(x => x) ? `<div class="chico tenue" style="margin-top:6px">Ajuste ya aplicado a este vuelo: ΔE ${num(a[0], 3)} · ΔN ${num(a[1], 3)} · ΔZ ${num(a[2], 3)} m</div>` : ''}</div>`);
  const calc = () => {
    const r = E.estado.resultados.find(x => x.id === $('[data-et]', cu).value);
    const k = (n) => $(`[data-k=${n}]`, cu).value.trim();
    let d = ['dx', 'dy', 'dz'].map(n => Number($(`[data-d=${n}]`, cu).value) || 0);
    if (r && (k('n') || k('e') || k('z'))) d = [k('e') ? Number(k('e')) - r.xyz[0] : 0, k('n') ? Number(k('n')) - r.xyz[1] : 0, k('z') ? Number(k('z')) - r.xyz[2] : 0];
    $('[data-res]', cu).innerHTML = `Se moverá: <b>ΔE ${num(d[0], 3)} · ΔN ${num(d[1], 3)} · ΔZ ${num(d[2], 3)} m</b>`;
    return d;
  };
  $$('input,select', cu).forEach(i => i.oninput = calc); calc();
  if (a.some(x => x)) { const b = h('<button class="btn chico" style="margin-top:6px">Quitar el ajuste (volver a las coordenadas originales)</button>'); cu.appendChild(b);
    b.onclick = () => { $('[data-d=dx]', cu).value = -a[0]; $('[data-d=dy]', cu).value = -a[1]; $('[data-d=dz]', cu).value = -a[2]; ['n', 'e', 'z'].forEach(n => $(`[data-k=${n}]`, cu).value = ''); calc(); }; }
  const ok = await modal({ titulo: `Ajustar ${v.nombre} a un punto conocido`, ancho: 520, cuerpo: cu, botones: [{ texto: 'Cancelar' }, { texto: 'Ajustar', clase: 'prim', valor: () => calc() }] });
  if (!ok || ok === 'Cancelar') return;
  if (!ok.some(x => Math.abs(x) > 1e-6)) return aviso('No hay nada que mover');
  try {
    const r = await post(`/api/vuelos/${v.id}/ajustar`, { dx: ok[0], dy: ok[1], dz: ok[2] });
    E.clave3d = null; await refrescar(); actualizarModelo(); if (E.vista === '3d') cargar3D(true);
    aviso(`Nube ajustada · ΔE ${num(ok[0], 3)} · ΔN ${num(ok[1], 3)} · ΔZ ${num(ok[2], 3)} m`, 'ok', 8000);
  } catch (e) { fallo(e); }
}

function extras3d() {
  if (!E.tres || !E.estado) return;
  E.tres.extras(E.estado.resultados.filter(r => ['etiqueta', 'polilinea3d', 'distancia'].includes(r.tipo) && (!r.vuelo || r.vuelo === E.vueloId)), E.estado.meta.origen);
}
async function zonaDesde3d(c) {
  const v = vuelo(); if (!v?.tiene_dtm) return aviso('Primero calcula el terreno (DTM) de este vuelo', 'error');
  const o = leerPref('editarDtm', { accion: 'rellenar', nivel: 2, cota: '', delta: 0.5, transicion: 0 });
  const r = await modal({ titulo: 'Editar el terreno en esta zona', ancho: 440, cuerpo: `<div class="rejilla2">
      <label>Herramienta</label><select data-c="accion">${sel(ACC_ED, o.accion)}</select>
      <label>Cota (aplanar)</label><input type="number" data-c="cota" value="${esc(o.cota)}" step="0.01" placeholder="promedio de la zona">
      <label>Subir/bajar (m)</label><input type="number" data-c="delta" value="${o.delta}" step="0.1">
      <label>Suavizar (1–6)</label><input type="number" data-c="nivel" value="${o.nivel}" min="1" max="6" step="1">
      <label>Transición (m)</label><input type="number" data-c="transicion" value="${o.transicion}" min="0" step="0.5"></div>
      <div class="ayuda" style="margin-top:8px">Solo se usa el dato de la herramienta elegida. Puedes deshacer en Terreno → Editar terreno.</div>`,
    botones: [{ texto: 'Cancelar' }, { texto: 'Aplicar', clase: 'prim', valor: (cu) => { const q = {}; $$('[data-c]', cu).forEach(i => q[i.dataset.c] = i.type === 'number' && i.dataset.c !== 'cota' ? Number(i.value) : i.value); return q; } }] });
  if (!r || r === 'Cancelar') return;
  guardarPref('editarDtm', r);
  await aplicarEdicion(r, c.map(q => [q[0], q[1]]), v.id);
}

async function refrescar() {
  if (!E.estado) return;
  E.estado = await get('/api/proyecto');
  extras3d();
  if (!vuelo()) E.vueloId = ultimo(E.estado.vuelos)?.id || null;
  if (E.ortoId && !orto()) E.ortoId = ultimo(E.estado.ortos)?.id || null;
  sincronizar();
  verPanel(E.panel, true);
}

function sincronizar(primera = false) {
  const st = E.estado;
  $('#obraNom').textContent = st.meta.nombre + (st.meta.obra ? ` · ${st.meta.obra}` : '');
  document.title = `${st.meta.nombre} · LMap LiDAR`;
  const sv = $('#selVuelo');
  sv.innerHTML = st.vuelos.length ? st.vuelos.map(v => `<option value="${v.id}">${esc(v.fecha || '')} · ${esc(v.nombre)}</option>`).join('') : '<option value="">(sin vuelos)</option>';
  sv.value = E.vueloId || '';
  const so = $('#selOrto');
  so.innerHTML = '<option value="">— ninguna —</option>' + st.ortos.map(o => `<option value="${o.id}">${esc(o.fecha || '')} · ${esc(o.nombre)}</option>`).join('');
  so.value = E.ortoId || '';
  $('#selModelo').value = E.modelo;
  mapa.configurar(st);
  if (primera) mapa.ortofoto(orto());
  actualizarModelo();
  pintarVectores();
  if (E.vista === '3d') cargar3D();
}

function pintarVectores() {
  if (!E.estado) return;
  mapa.resultados(E.estado.resultados, E.vueloId);
  mapa.gruas(E.estado.gruas, detalleGruas());
  mapa.fotos(E.fotos);
  mapa.visibles({ res: $('#ckRes').checked, gruas: $('#ckGruas').checked, fotos: $('#ckFotos').checked });
}

function detalleGruas() {
  const r = [...E.estado.resultados].reverse().find(r => r.tipo === 'gruas' && r.vuelo === E.vueloId);
  return r ? r.detalle : null;
}

async function actualizarModelo() {
  const m = E.modelo, v = vuelo();
  const ley = $('#leyenda');
  if (!m || (m !== 'diferencia' && !v)) { mapa.modelo(null); ley.hidden = true; return; }
  if (m === 'diferencia' && !E.difId) E.difId = ultimo(E.estado.diferencias)?.id;
  if (m === 'diferencia' && !E.difId) { aviso('Aún no hay comparaciones: usa la sección Comparar.'); mapa.modelo(null); ley.hidden = true; return; }
  if (['cota_dtm', 'objetos', 'pendiente'].includes(m) && !v.tiene_dtm) { aviso('Este vuelo no tiene terreno (DTM) todavía.'); mapa.modelo(null); ley.hidden = true; return; }
  if (['cota_dsm', 'objetos'].includes(m) && !v.tiene_dsm) { aviso('Este vuelo no tiene DSM.'); mapa.modelo(null); ley.hidden = true; return; }
  try {
    const c = await get(`/api/capa?modo=${m}&vuelo=${E.vueloId || ''}&dif=${E.difId || ''}`);
    mapa.modelo(c, Number($('#opModelo').value));
    const L = c.leyenda;
    ley.innerHTML = `<div class="chico" style="font-weight:600">${esc(L.titulo)}${m === 'diferencia' ? ` <span class="tenue">· ${esc(E.estado.diferencias.find(d => d.id === E.difId)?.nombre || '')}</span>` : ''}</div>
      <div class="barra" style="background:linear-gradient(90deg,${L.colores.join(',')})"></div>
      <div class="fila esp chico tenue"><span>${num(L.vmin, 1)} ${L.unidad}</span><span>${num(L.vmax, 1)} ${L.unidad}</span></div>`;
    ley.hidden = false;
  } catch (e) { fallo(e); }
}

// =========================================================================== mapa y herramientas
function crearMapa() {
  let tConsulta = null, ultimoPt = null;
  let yoW = null, yoPrimero = true;
  setTimeout(() => $('#btYo').onclick = () => {
    if (yoW != null) { navigator.geolocation.clearWatch(yoW); yoW = null; mapa.yo(null); $('#btYo').classList.remove('prim'); return; }
    if (!navigator.geolocation) return aviso('Este equipo no permite saber la ubicación', 'error');
    $('#btYo').classList.add('prim'); yoPrimero = true; aviso('Buscando tu ubicación…', '', 3000);
    yoW = navigator.geolocation.watchPosition(
      p => { mapa.yo(p.coords.longitude, p.coords.latitude, p.coords.accuracy, yoPrimero); if (yoPrimero) aviso(`Estás aquí · precisión ±${Math.round(p.coords.accuracy)} m`, 'ok', 5000); yoPrimero = false; },
      e => { aviso(e.code === 1 ? 'Permiso de ubicación negado: actívalo en Windows (Configuración → Privacidad → Ubicación)' : 'No se pudo obtener la ubicación (sin GPS ni red)', 'error', 8000); navigator.geolocation.clearWatch(yoW); yoW = null; $('#btYo').classList.remove('prim'); },
      { enableHighAccuracy: true, maximumAge: 5000, timeout: 30000 });
  }, 0);
  mapa = new Mapa($('#mapa'), {
    alMover: (c) => {
      ultimoPt = c;
      $('#coords').textContent = `X ${num(c[0], 2)}   Y ${num(c[1], 2)}`;
      clearTimeout(tConsulta);
      if (!E.vueloId) return;
      tConsulta = setTimeout(async () => {
        try {
          const q = await get(`/api/consulta?x=${c[0]}&y=${c[1]}&vuelo=${E.vueloId}`);
          if (ultimoPt !== c) return;
          let t = `X ${num(c[0], 2)}   Y ${num(c[1], 2)}`;
          if (q.dsm !== undefined) t += `   DSM ${num(q.dsm, 2)}`;
          if (q.dtm !== undefined) t += `   DTM ${num(q.dtm, 2)}`;
          if (q.altura !== undefined) t += `   h ${num(q.altura, 2)} m`;
          $('#coords').textContent = t;
        } catch (e) { }
      }, 120);
    },
    alInfo: async (c) => {
      try {
        const q = await get(`/api/consulta?x=${c[0]}&y=${c[1]}&vuelo=${E.vueloId || ''}`);
        aviso(`<b>X</b> ${num(c[0], 3)} &nbsp; <b>Y</b> ${num(c[1], 3)}<br>${q.dsm !== undefined ? `Superficie ${num(q.dsm, 3)} m<br>` : ''}${q.dtm !== undefined ? `Terreno ${num(q.dtm, 3)} m<br>` : ''}${q.altura !== undefined ? `Altura objeto ${num(q.altura, 2)} m` : ''}`, '', 9000);
      } catch (e) { fallo(e); }
    },
    alEtiqueta: async (c) => {
      try {
        const r = await post('/api/etiqueta', { x: c[0], y: c[1], vuelo: E.vueloId || '' });
        await refrescar(); aviso(`<b>${esc(r.titulo)}</b>`, 'ok', 6000);
      } catch (e) { fallo(e); }
    },
    alDibujar: dibujado,
    alMoverGrua: async (id, x, y) => {
      const g = E.estado.gruas.find(g => g.id === id); if (!g) return;
      g.x = x; g.y = y; await guardarGruas(); aviso(`${esc(g.nombre)} movida. Vuelve a analizar para actualizar el giro.`);
    },
  });
  // paleta de herramientas
  const herr = [['mano', 'Navegar (Esc)'], ['info', 'Consultar cota (I)'], ['etiqueta', 'Etiqueta de coordenadas y cota (E)'], null, ['distancia', 'Distancia (D)'], ['area', 'Área (A)'], ['perfil', 'Perfil / corte (P)'], ['polilinea3d', 'Polilínea 3D para Civil 3D (L)'],
    ['poligono', 'Volumen (V)'], null, ['encuadrar', 'Ver toda la obra'], ['camara', 'Guardar imagen de la vista (PNG georreferenciado)'], ['exportar', 'Exportar ortofoto (GeoTIFF, JPG, KMZ)']];
  const ph = $('#herr');
  for (const x of herr) {
    if (!x) { ph.appendChild(h('<div class="linea"></div>')); continue; }
    const b = h(`<button title="${x[1]}" data-h="${x[0]}">${icono(x[0])}</button>`);
    b.onclick = () => herramienta(x[0]);
    ph.appendChild(b);
  }
  $('[data-h=mano]').classList.add('on');
  $('#selFondo').value = leerPref('fondo', 'sat');
  mapa.fondo($('#selFondo').value);
  $('#selFondo').onchange = (e) => { mapa.fondo(e.target.value); guardarPref('fondo', e.target.value); };
  $('#selOrto').onchange = (e) => { E.ortoId = e.target.value || null; mapa.ortofoto(orto()); if (E.vista === '3d' && $('#sup3d').value === 'orto') cargar3D(true); };
  $('#selModelo').onchange = (e) => { E.modelo = e.target.value; actualizarModelo(); };
  $('#opModelo').oninput = (e) => mapa.modelo(undefined, Number(e.target.value)) ;
  ['#ckRes', '#ckGruas', '#ckFotos'].forEach(s => $(s).onchange = pintarVectores);
  $('#selVuelo').onchange = (e) => { E.vueloId = e.target.value; guardarPref('vuelo', E.vueloId); actualizarModelo(); pintarVectores(); verPanel(E.panel, true); if (E.vista === '3d') cargar3D(); };
  $$('#segVista button').forEach(b => b.onclick = () => cambiarVista(b.dataset.v));
  document.addEventListener('keydown', (e) => {
    if (e.target.matches('input,select,textarea') || $('#app').hidden) return;
    const k = e.key.toLowerCase();
    if (E.vista === '3d' && E.tres) {
      if (k === 'escape') { if (E.tres.tmpPts?.length) E.tres.herramienta3d(E.tres.herr3d); else E.herr3d?.('mano'); }
      else if (k === 'backspace') { E.tres.quitarUltimo(); e.preventDefault(); }
      else if (k === 'enter') E.tres.terminarTmp();
      else if ({ m: 'medir', e: 'etiqueta', l: 'poli', z: 'zona' }[k]) E.herr3d?.({ m: 'medir', e: 'etiqueta', l: 'poli', z: 'zona' }[k]);
      return;
    }
    if (k === 'escape') herramienta('mano');
    else if (k === 'backspace') { mapa.deshacerPunto(); e.preventDefault(); }
    else if (k === 'enter') mapa.terminar();
    else if (E.vista === 'mapa' && { d: 'distancia', a: 'area', p: 'perfil', v: 'poligono', i: 'info', l: 'polilinea3d', e: 'etiqueta' }[k]) herramienta({ d: 'distancia', a: 'area', p: 'perfil', v: 'poligono', i: 'info', l: 'polilinea3d', e: 'etiqueta' }[k]);
  });
}

const AYUDA = {
  distancia: 'Clic para agregar puntos · doble clic termina · Retroceso borra el último · Esc cancela',
  area: 'Dibuja el contorno · doble clic cierra · Esc cancela', perfil: 'Dibuja la línea del corte · doble clic termina',
  poligono: 'Dibuja el polígono del volumen · doble clic cierra (ajusta la base en la sección Volúmenes)',
  etiqueta: 'Clic donde quieras la etiqueta con Norte, Este y cota · quedan guardadas y salen en el DXF y el PNEZD · Esc termina',
  polilinea3d: 'Clic en cada vértice (borde de vía, pie o corona de talud…) · doble clic termina · Retroceso borra el último · Esc cancela',
  editar: 'Dibuja la zona del terreno a editar · doble clic cierra · Esc cancela',
  grua: 'Haz clic donde va cada mástil · Esc para terminar · luego arrástralas para moverlas', info: 'Clic en el mapa para ver cotas',
};

function herramienta(t) {
  if (t === 'encuadrar') { mapa.encuadrar(mapa.extensionObra(E.estado)); return; }
  if (t === 'camara') { guardarVistaMapa(); return; }
  if (t === 'exportar') { const o = orto() || E.estado?.ortos?.[0]; if (!o) { aviso('No hay ortofotos en la obra todavía.'); return; } exportarOrto(o); return; }
  if (E.vista !== 'mapa') cambiarVista('mapa');
  if (['distancia', 'perfil', 'poligono', 'grua', 'polilinea3d', 'editar'].includes(t) && !E.vueloId && t !== 'distancia') { aviso('Primero importa un vuelo.'); return; }
  $$('#herr button').forEach(b => b.classList.toggle('on', b.dataset.h === t));
  mapa.herramienta(t === 'mano' ? null : t);
  const a = $('#ayudaHerr'); a.hidden = !AYUDA[t]; a.textContent = AYUDA[t] || '';
}

// ---------------- edición del terreno (DTM)
const ACC_ED = [['rellenar', 'Quitar montículo / rellenar hueco'], ['aplanar', 'Aplanar (explanación)'], ['desplazar', 'Subir / bajar zona'], ['suavizar', 'Suavizar']];
function seccionEditarTerreno(c, v) {
  const o = leerPref('editarDtm', { accion: 'rellenar', nivel: 2, cota: '', delta: 0.5, transicion: 0 });
  const ed = v.ediciones_dtm || [];
  const s = h(`<div class="seccion"><h3>Editar terreno</h3>
    <div class="rejilla2"><label>Herramienta</label><select data-e="accion">${sel(ACC_ED, o.accion)}</select>
      <label data-solo="suavizar">Intensidad</label><div class="fila" data-solo="suavizar"><input type="range" data-e="nivel" min="1" max="6" step="1" value="${o.nivel}" class="crece"><span data-nv class="chico">${o.nivel}</span></div>
      <label data-solo="aplanar">Cota</label><div class="fila" data-solo="aplanar"><input type="number" data-e="cota" value="${esc(o.cota)}" step="0.01" placeholder="promedio de la zona" class="crece"><span class="tenue">m</span></div>
      <label data-solo="desplazar">Subir (+) / bajar (−)</label><div class="fila" data-solo="desplazar"><input type="number" data-e="delta" value="${o.delta}" step="0.1" class="crece"><span class="tenue">m</span></div>
      <label data-solo="aplanar desplazar suavizar">Transición en el borde</label><div class="fila" data-solo="aplanar desplazar suavizar"><input type="number" data-e="transicion" value="${o.transicion}" step="0.5" min="0" class="crece"><span class="tenue">m</span></div></div>
    <div class="ayuda" data-ay style="margin:8px 0"></div>
    <div class="fila" style="gap:8px"><button class="btn prim crece" data-zona>${icono('poligono')} Dibujar zona en el mapa</button><button class="btn" data-todo data-solo="suavizar">Todo el terreno</button></div>
    ${ed.length ? `<div style="margin-top:10px"><div class="tenue chico" style="margin-bottom:4px">Cambios hechos (${ed.length})</div>
      <div class="chico" style="max-height:140px;overflow:auto">${ed.map((e, i) => `<div>${i + 1}. ${esc(e.texto)} · ${num(e.area_m2, 0)} m²${e.corte_m3 || e.relleno_m3 ? ` · corte ${num(e.corte_m3, 1)} / relleno ${num(e.relleno_m3, 1)} m³` : ''}${e.cota != null ? ` · cota ${num(e.cota, 2)}` : ''}</div>`).join('')}</div>
      <div class="fila" style="gap:8px;margin-top:8px;flex-wrap:wrap"><button class="btn crece" data-deshacer>↶ Deshacer el último</button><button class="btn crece" data-original>Volver al terreno original</button></div></div>` : ''}
    <div class="ayuda" style="margin-top:8px">Los cambios quedan en el terreno de la obra: volúmenes, perfiles, curvas y exportaciones a Civil 3D usan el terreno editado. El original se guarda y puedes volver a él cuando quieras.</div></div>`);
  const AY = {
    rellenar: 'Dibuja alrededor del montículo, objeto o hueco: el interior se reemplaza por un terreno que sigue las cotas del borde. Sirve para quitar vegetación o maquinaria que quedó como terreno.',
    aplanar: 'La zona queda plana a la cota que escribas (vacío = promedio de la zona). Con transición, el borde baja o sube suave hasta el terreno vecino.',
    desplazar: 'Sube o baja toda la zona la cantidad indicada (por ejemplo, para simular un relleno o una excavación).',
    suavizar: 'Quita la rugosidad (ruido, pasto, piedras sueltas) en la zona o en todo el terreno, sin mover las formas grandes.',
  };
  const val = () => { const r = {}; $$('[data-e]', s).forEach(i => r[i.dataset.e] = i.type === 'range' || (i.type === 'number' && i.dataset.e !== 'cota') ? Number(i.value) : i.value); return r; };
  const ver = () => { const a = $('[data-e=accion]', s).value; $$('[data-solo]', s).forEach(e => e.hidden = !e.dataset.solo.split(' ').includes(a)); $('[data-ay]', s).textContent = AY[a]; $('[data-nv]', s).textContent = $('[data-e=nivel]', s).value; guardarPref('editarDtm', val()); };
  $$('[data-e]', s).forEach(i => i.oninput = ver); ver();
  $('[data-zona]', s).onclick = () => { E.editarDtm = { vuelo: v.id, ...val() }; herramienta('editar'); };
  $('[data-todo]', s).onclick = () => aplicarEdicion({ ...val(), accion: 'suavizar' }, null, v.id);
  if (ed.length) {
    $('[data-deshacer]', s).onclick = () => aplicarEdicion({ accion: 'deshacer' }, null, v.id);
    $('[data-original]', s).onclick = async () => { if (await confirmar('Volver al terreno original', `Se descartan los <b>${ed.length}</b> cambios hechos al terreno de este vuelo.`)) aplicarEdicion({ accion: 'original' }, null, v.id); };
  }
  c.appendChild(s);
}
async function aplicarEdicion(cfg, coords, vid) {
  try {
    aviso('Editando el terreno…', '', 2000);
    const r = await post(`/api/vuelos/${vid}/editar_terreno`, { ...cfg, coords });
    E.clave3d = null; await refrescar(); actualizarModelo(); if (E.vista === '3d') cargar3D(true);
    const x = r.resumen;
    aviso(x ? `<b>Terreno editado</b> · ${num(x.area_m2, 0)} m² · corte ${num(x.corte_m3, 1)} m³ · relleno ${num(x.relleno_m3, 1)} m³${x.cota != null ? ` · cota ${num(x.cota, 2)}` : ''}` : (cfg.accion === 'original' ? 'Terreno original restaurado' : 'Cambio deshecho'), 'ok', 7000);
  } catch (e) { fallo(e); }
}

async function dibujado(tipo, c) {
  herramientaVisual(tipo);
  if (tipo === 'editar') { const e = E.editarDtm || {}; return aplicarEdicion(e, c, e.vuelo || E.vueloId); }
  try {
    if (tipo === 'distancia' || tipo === 'area') {
      const r = await post('/api/medir', { tipo, coords: c, vuelo: E.vueloId || '' });
      aviso(`<b>${esc(r.titulo)}</b>${r.datos['Distancia inclinada (m)'] ? `<br>Inclinada ${num(r.datos['Distancia inclinada (m)'])} m · Δz ${num(r.datos['Desnivel entre extremos (m)'])} m` : ''}${r.datos['Perímetro (m)'] ? `<br>Perímetro ${num(r.datos['Perímetro (m)'])} m` : ''}`, 'ok', 7000);
      await refrescar();
    } else if (tipo === 'polilinea3d') {
      const es3d = c[0] && c[0].length === 3;
      const o = leerPref('poli3d', { capa: 'BORDE_VIA', modo: 'dtm', densificar: 1, radio: 0.5 });
      if (es3d) o.modo = leerPref('poli3dModo3d', 'clic');
      const capas = ['BORDE_VIA', 'EJE_VIA', 'PIE_TALUD', 'CORONA_TALUD', 'CUNETA', 'BORDE_TABLERO', 'MURO', 'ESTRUCTURA', 'QUIEBRE'];
      const r0 = await modal({ titulo: 'Polilínea 3D', ancho: 470, cuerpo: `<div class="rejilla2">
          <label>Capa</label><input type="text" data-c="capa" list="capas3d" value="${esc(o.capa)}"><datalist id="capas3d">${capas.map(x => `<option value="${x}">`).join('')}</datalist>
          <label>Cota desde</label><select data-c="modo">${sel([...(es3d ? [['clic', 'Los puntos que tocaste en el 3D']] : []), ['dtm', 'Terreno (DTM)'], ['dsm', 'Superficie (DSM: losas, tablero, techos)'], ['alto', 'Punto más alto cercano (corona, borde)'], ['bajo', 'Punto más bajo cercano (pie, cuneta)']], o.modo)}</select>
          <label>Radio de búsqueda</label><div class="fila"><input type="number" data-c="radio" value="${o.radio}" step="0.1" min="0.1" style="width:80px"><span class="tenue">m (solo alto/bajo)</span></div>
          <label>Vértice cada</label><div class="fila"><input type="number" data-c="densificar" value="${o.densificar}" step="0.5" min="0" style="width:80px"><span class="tenue">m (0 = solo tus clics)</span></div>
          <label></label><label class="ck"><input type="checkbox" data-c="cerrada">Cerrada</label></div>
          <div class="ayuda" style="margin-top:8px">Con «vértice cada» la línea sigue el relieve entre tus clics, como una línea de quiebre real.</div>`,
        botones: [{ texto: 'Cancelar' }, { texto: 'Crear', clase: 'prim', valor: (cu) => { const r = {}; $$('[data-c]', cu).forEach(i => r[i.dataset.c] = i.type === 'checkbox' ? i.checked : i.type === 'number' ? Number(i.value) : i.value); return r; } }] });
      if (!r0 || r0 === 'Cancelar') return;
      if (es3d) guardarPref('poli3dModo3d', r0.modo);
      guardarPref('poli3d', { capa: r0.capa, modo: r0.modo === 'clic' ? (o.modo === 'clic' ? 'dtm' : o.modo) : r0.modo, densificar: r0.densificar, radio: r0.radio });
      const r = await post('/api/polilinea3d', { coords: c, vuelo: E.vueloId, ...r0 });
      aviso(`<b>${esc(r.titulo)}</b><br>${r.datos['Vértices']} vértices · cotas ${num(r.datos['Cota mín. (m)'])}–${num(r.datos['Cota máx. (m)'])} m · 3D ${num(r.datos['Longitud 3D (m)'])} m`, 'ok', 7000);
      await refrescar();
    } else if (tipo === 'perfil') {
      const p = await post('/api/perfil', { coords: c, vuelo: E.vueloId, ancho: Number(leerPref('anchoPerfil', 1)) });
      mostrarPerfil(p, vuelo().nombre); await refrescar();
    } else if (tipo === 'poligono') {
      const o = leerPref('vol', {});
      const r = await post('/api/volumen', {
        coords: c, vuelo: E.vueloId, superficie: o.sup || 'dsm', base: o.base || 'plano_borde', cota: o.cota ?? null,
        base_vuelo: o.baseVuelo || '', base_superficie: o.baseSup || 'dsm',
      });
      E.ultimoVol = r; E.panel = 'volumen'; await refrescar();
      aviso(`<b>${esc(r.titulo)}</b>`, 'ok');
    } else if (tipo === 'grua') {
      const d = leerPref('gruaDef', { altura_pluma: 40, radio: 50, contrapluma: 15, margen: 2 });
      E.estado.gruas.push({ id: '', nombre: `Grúa ${E.estado.gruas.length + 1}`, x: c[0][0], y: c[0][1], cota_base: null, az_desde: null, az_hasta: null, ...d });
      await guardarGruas(); E.panel = 'gruas'; verPanel('gruas', true);
    }
  } catch (e) { fallo(e); }
}
function herramientaVisual(tipo) { if (tipo !== 'grua') { $$('#herr button').forEach(b => b.classList.toggle('on', b.dataset.h === 'mano')); $('#ayudaHerr').hidden = true; } }

// =========================================================================== vistas
function cambiarVista(v) {
  E.vista = v;
  $$('#segVista button').forEach(b => b.classList.toggle('on', b.dataset.v === v));
  const m = v === 'mapa';
  ['#mapa', '#herr', '#capas', '#coords'].forEach(s => $(s).hidden = !m);
  $('#leyenda').hidden = !m || !E.modelo || !mapa.capaModelo.getSource();
  $('#ayudaHerr').hidden = true;
  $('#vista3d').hidden = $('#hud3d').hidden = v !== '3d';
  $('#info3d').hidden = true;
  $('#vistaPerfil').hidden = v !== 'perfil';
  if (m) mapa.mapa.updateSize();
  if (v === '3d') cargar3D();
  if (v === 'perfil' && !E.perfil) $('#perfSub').textContent = 'Traza un perfil en el mapa con la herramienta Perfil (P).';
}

function infoClsMan(extra) {
  const v = vuelo(); const l = v?.clasif_manual || [];
  const pend = l.filter(s => !s.aplicada).length;
  $('#btReclas3d').disabled = !l.length && !pend;
  $('#btReclas3d').textContent = pend ? `Aplicar y recalcular terreno (${pend})` : 'Aplicar y recalcular terreno';
  if (extra !== undefined) $('#clsInfo3d').textContent = `${extra} · ${pend} sin aplicar${l.length - pend ? `, ${l.length - pend} ya aplicadas` : ''}. Café = terreno, verde = no es terreno, ocultos = ruido.`;
}
function repintarPendientes() {
  if (!E.tres) return;
  E.tres.manual = null; E.tres.colorear($('#col3d').value);
  for (const s of (vuelo()?.clasif_manual || []).filter(s => !s.aplicada)) E.tres.marcarSeleccion(s);
  infoClsMan();
}
async function refrescarEstado() { E.estado = await get('/api/proyecto'); infoClsMan(); }

async function cargar3D(forzar = false) {
  if (!E.tres) {
    const { Vista3D } = await import('./tres.js');
    E.tres = new Vista3D($('#vista3d'), {
      alSeleccionar: async (sel) => {
        const v = vuelo(); if (!v) return;
        try { const r = await post(`/api/vuelo/${v.id}/seleccion`, sel); await refrescarEstado(); infoClsMan(`≈ ${num(r.puntos_aprox, 0)} puntos marcados`); }
        catch (e) { fallo(e); }
      },
      alClic3d: async (h, p, pts) => {
        const o = E.estado.meta.origen, R = (q) => [q.x + o[0], q.y + o[1], q.z + o[2]];
        const info = (t) => { $('#info3d').hidden = false; $('#info3d').innerHTML = t; };
        try {
          if (h === 'medir' && pts.length === 2) {
            const r = await post('/api/medir3d', { a: R(pts[0]), b: R(pts[1]), vuelo: E.vueloId || '' });
            E.tres.herramienta3d('medir'); await refrescar();
            const d = r.datos; info(`<b>${num(d['Distancia inclinada (m)'], 3)} m</b> inclinada · ${num(d['Distancia horizontal (m)'], 3)} m horizontal · Δz ${num(d['Desnivel (m)'], 3)} m · pendiente ${num(d['Pendiente (%)'], 1)} %`);
          } else if (h === 'medir') info('Ahora el segundo punto…');
          else if (h === 'etiqueta') {
            const q = R(p); const r = await post('/api/etiqueta', { x: q[0], y: q[1], z: q[2], vuelo: E.vueloId || '' });
            E.tres.herramienta3d('etiqueta'); await refrescar(); info(`<b>${esc(r.titulo)}</b>`);
          } else info(`${pts.length} vértices · doble clic o Enter termina · Retroceso borra el último`);
        } catch (e) { fallo(e); }
      },
      alTerminar3d: async (h, pts) => {
        const o = E.estado.meta.origen, R = (q) => [q.x + o[0], q.y + o[1], q.z + o[2]];
        if (h === 'poli') { if (pts.length < 2) return aviso('Hacen falta al menos 2 vértices'); await dibujado('polilinea3d', pts.map(R)); }
        else if (h === 'zona') { if (pts.length < 3) return aviso('Hacen falta al menos 3 vértices'); await zonaDesde3d(pts.map(R)); }
        $('#info3d').hidden = true;
      },
      alElegir: (p, i) => {
        const o = E.estado.meta.origen; const d = E.tres.datos;
        $('#info3d').hidden = false;
        $('#info3d').textContent = `X ${num(p.x + o[0], 2)}   Y ${num(p.y + o[1], 2)}   Z ${num(p.z + o[2], 2)}` + (d && i !== undefined && d.meta.hag ? `   h ${num(d.hag[i], 2)} m` : '');
      },
    });
    $('#col3d').onchange = (e) => E.tres.colorear(e.target.value);
    $('#tam3d').oninput = (e) => E.tres.tamPunto(Number(e.target.value));
    $('#exa3d').oninput = (e) => E.tres.exagerar(Number(e.target.value));
    $('#ckNube3d').onchange = (e) => E.tres.verNube(e.target.checked);
    $('#max3d').onchange = () => cargar3D(true);
    $('#sup3d').value = leerPref('sup3d', ''); $('#ckBordes3d').checked = leerPref('bordes3d', false);
    $('#sup3d').onchange = () => { guardarPref('sup3d', $('#sup3d').value); cargar3D(true); };
    $('#ckBordes3d').onchange = () => { guardarPref('bordes3d', $('#ckBordes3d').checked); cargar3D(true); };
    $('#suave3d').value = leerPref('suave3d', 0); $('#suave3dv').textContent = $('#suave3d').value;
    $('#suave3d').oninput = () => { $('#suave3dv').textContent = $('#suave3d').value; };
    $('#suave3d').onchange = () => { guardarPref('suave3d', Number($('#suave3d').value)); cargar3D(true); };
    $('#ckGruas3d').onchange = () => E.tres.gruas(detalleGruas(), E.estado.meta.origen, $('#ckGruas3d').checked);
    const modoSel = (m) => {
      const ya = E.tres.selModo === m;
      if (!ya && E.tres.herr3d) { E.tres.herramienta3d(null); $$('#hud3d [data-h3]').forEach(b => b.classList.toggle('on', b.dataset.h3 === 'mano')); $('#ayuda3d').hidden = true; }
      E.tres.modoSeleccion(ya ? null : m, $('#clsAcc3d').value);
      $('#btLazo3d').classList.toggle('prim', !ya && m === 'lazo'); $('#btRect3d').classList.toggle('prim', !ya && m === 'rect');
    };
    $('#btLazo3d').onclick = () => modoSel('lazo'); $('#btRect3d').onclick = () => modoSel('rect');
    $('#clsAcc3d').onchange = () => { if (E.tres.selModo) E.tres.modoSeleccion(E.tres.selModo, $('#clsAcc3d').value); };
    // herramientas 3D
    const AY3 = { mano: '', medir: 'Clic en dos puntos de la nube o la superficie.', etiqueta: 'Clic donde quieras la etiqueta (N, E, cota).',
      poli: 'Clic en cada vértice · doble clic o Enter termina · Retroceso borra el último.', zona: 'Clic alrededor de la zona · doble clic o Enter termina.' };
    E.herr3d = (h) => {
      if (E.tres.selModo) modoSel(E.tres.selModo);
      E.tres.herramienta3d(h === 'mano' ? null : h);
      $$('#hud3d [data-h3]').forEach(b => b.classList.toggle('on', b.dataset.h3 === h));
      $('#ayuda3d').textContent = AY3[h] || ''; $('#ayuda3d').hidden = !AY3[h];
    };
    $$('#hud3d [data-h3]').forEach(b => b.onclick = () => E.herr3d(b.dataset.h3));
    $('#ayuda3d').hidden = true;
    const plegar = (v) => { $('#hud3dCuerpo').hidden = v; $('#hud3d').classList.toggle('plegado', v); $('#btHud3d').textContent = v ? '▸ Menú' : '▾'; guardarPref('hud3dPlegado', v); };
    $('#btHud3d').onclick = () => plegar(!$('#hud3dCuerpo').hidden); plegar(leerPref('hud3dPlegado', false));
    $('#btSelUndo3d').onclick = async () => {
      const v = vuelo(); if (!v) return;
      try { const r = await post(`/api/vuelo/${v.id}/seleccion/quitar`, { todas: false }); await refrescarEstado(); repintarPendientes();
        infoClsMan(r.hay_que_recalcular ? 'Quitada. Esa selección ya estaba aplicada: pulsa «Aplicar y recalcular» para rehacer el terreno.' : 'Última selección quitada'); }
      catch (e) { fallo(e); }
    };
    $('#btReclas3d').onclick = () => {
      const v = vuelo(); if (!v) return;
      if (E.tres.selModo) modoSel(E.tres.selModo);
      lanzar(post(`/api/vuelo/${v.id}/reclasificar`, {}), async () => { await refrescarEstado(); E.clave3d = null; actualizarModelo(); await cargar3D(true); infoClsMan('Clasificación aplicada'); aviso('Terreno recalculado con tu clasificación a mano', 'ok', 6000); });
    };
  }
  const v = vuelo();
  if (!v) { E.tres.limpiar(); return; }
  const clave = `${v.id}|${$('#max3d').value}|${$('#sup3d').value}|${$('#ckBordes3d').checked}|${$('#suave3d').value}|${E.ortoId}|${v.tiene_dtm}`;
  if (clave !== E.clave3d || forzar) {
    E.clave3d = clave;
    const origen = E.estado.meta.origen;
    const cambioVuelo = E.tres._vid !== v.id; E.tres._vid = v.id;
    if (cambioVuelo) E.tres.limpiar();
    try {
      if (v.n_muestra > 0) {
        aviso('Cargando nube 3D…', '', 2500);
        const max = $('#max3d').value;
        const [meta, buf] = await Promise.all([get(`/api/vuelo/${v.id}/nube.json?maximo=${max}`), fetch(`/api/vuelo/${v.id}/nube.bin?maximo=${max}`).then(r => r.arrayBuffer())]);
        E.tres.cargarNube(buf, meta);
        if (!meta.rgb && $('#col3d').value === 'rgb') $('#col3d').value = 'cota';
        E.tres.colorear($('#col3d').value); E.tres.tamPunto(Number($('#tam3d').value)); E.tres.verNube($('#ckNube3d').checked);
        repintarPendientes(); extras3d();
      }
      let modo = $('#sup3d').value;
      if (!modo && v.n_muestra === 0) modo = 'orto';
      if (modo === 'orto' && !orto()) modo = 'homogenea';
      await E.tres.cargarSuperficie(modo ? await get(`/api/vuelo/${v.id}/malla.json?tipo=dtm&lado=${modo === 'homogenea' ? 900 : 500}&suave=${$('#suave3d').value}`) : null, modo === 'orto' ? orto() : null, origen, modo);
      if ($('#ckBordes3d').checked) { aviso('Buscando bordes del terreno…', '', 2500); E.tres.bordes(await get(`/api/vuelo/${v.id}/quiebres.json?suave=${$('#suave3d').value}`)); }
      else E.tres.bordes(null);
      E.tres.exagerar(Number($('#exa3d').value));
    } catch (e) { fallo(e); }
  }
  E.tres.gruas(detalleGruas(), E.estado.meta.origen, $('#ckGruas3d').checked);
}

// ---------------------------------------------------------------- perfil
let grafPerfil = null;
function mostrarPerfil(p, nombre) {
  E.perfil = p;
  cambiarVista('perfil');
  const L = p.d[p.d.length - 1];
  $('#perfTit').textContent = `Perfil · ${nombre}`;
  $('#perfSub').textContent = `longitud ${num(L, 1)} m · corredor de puntos ${leerPref('anchoPerfil', 1)} m`;
  const ds = [];
  if (p.puntos) ds.push({ type: 'scatter', label: 'Puntos', data: p.puntos.d.map((d, i) => ({ x: d, y: p.puntos.z[i] })), pointRadius: 1.3, pointBackgroundColor: p.puntos.color, borderWidth: 0, order: 3 });
  if (p.DSM) ds.push({ type: 'line', label: 'Superficie (DSM)', data: p.d.map((d, i) => ({ x: d, y: p.DSM[i] })), borderColor: '#ff5d5d', borderWidth: 1.3, pointRadius: 0, spanGaps: false, order: 2 });
  if (p.DTM) ds.push({ type: 'line', label: 'Terreno (DTM)', data: p.d.map((d, i) => ({ x: d, y: p.DTM[i] })), borderColor: '#c08a4a', borderWidth: 2.6, pointRadius: 0, order: 1, fill: { target: 'start', above: 'rgba(192,138,74,.12)' } });
  grafPerfil?.destroy();
  grafPerfil = new Chart($('#cvPerfil'), {
    data: { datasets: ds },
    options: {
      animation: false, maintainAspectRatio: false, parsing: true, normalized: true,
      interaction: { mode: 'nearest', intersect: false, axis: 'x' },
      scales: { x: { type: 'linear', title: { display: true, text: 'Distancia (m)', color: '#98a2b3' }, grid: { color: '#222a36' }, ticks: { color: '#98a2b3' }, max: L },
        y: { title: { display: true, text: 'Cota (m)', color: '#98a2b3' }, grid: { color: '#222a36' }, ticks: { color: '#98a2b3' } } },
      plugins: { legend: { labels: { color: '#e7eaf0', usePointStyle: true } },
        tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${num(c.parsed.y, 2)} m @ ${num(c.parsed.x, 1)} m` } } },
    },
  });
}
$('#btPerfCsv').onclick = () => {
  const p = E.perfil; if (!p) return;
  const k = ['DTM', 'DSM'].filter(x => p[x]);
  const filas = ['distancia;' + k.join(';'), ...p.d.map((d, i) => [d, ...k.map(x => p[x][i] ?? '')].join(';'))];
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([filas.join('\n').replace(/\./g, ',')], { type: 'text/csv' }));
  a.download = 'perfil.csv'; a.click();
};
$('#btPerfPng').onclick = () => { if (!grafPerfil) return; const a = document.createElement('a'); a.href = grafPerfil.toBase64Image('image/png', 1); a.download = 'perfil.png'; a.click(); };

// =========================================================================== trabajos
async function lanzar(promesa, alTerminar) {
  try {
    const t = await promesa;
    if (alTerminar) E.cbTrab[t.id] = alTerminar;
    E.vistos[t.id] = t.estado;
    aviso(`${esc(t.titulo)}…`);
    sondearTrabajos(true);
    return t;
  } catch (e) { fallo(e); }
}

let tSondeo = null;
async function sondearTrabajos(ya = false) {
  clearTimeout(tSondeo);
  try {
    const l = await get('/api/trabajos');
    E.trabajos = l;
    let cambio = false;
    for (const t of l) {
      const antes = E.vistos[t.id];
      if (antes !== undefined && antes !== t.estado && ['listo', 'error', 'cancelado'].includes(t.estado)) {
        cambio = true;
        if (t.estado === 'listo') aviso(`✔ ${esc(t.titulo)}`, 'ok');
        else if (t.estado === 'error') aviso(`✖ ${esc(t.titulo)}: ${esc(t.error)}`, 'error', 12000);
        else aviso(`${esc(t.titulo)}: cancelado`);
        const cb = E.cbTrab[t.id]; delete E.cbTrab[t.id];
        if (cb && t.estado === 'listo') setTimeout(() => cb(t.resultado), 50);
      }
      E.vistos[t.id] = t.estado;
    }
    pintarTrabajos();
    if (cambio && E.estado) await refrescar();
    const activos = l.some(t => ['en cola', 'corriendo'].includes(t.estado));
    tSondeo = setTimeout(sondearTrabajos, activos ? 800 : 4000);
  } catch (e) { tSondeo = setTimeout(sondearTrabajos, 5000); }
}

const durac = s => s == null ? '' : s < 60 ? `${s} s` : s < 3600 ? `${Math.round(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
const tiempoTrab = t => t.transcurrido == null ? '' : `${durac(t.transcurrido)}${t.falta != null ? ` · faltan ≈ ${durac(t.falta)}` : ''}`;
const vistoVivo = new Set();
function pintarVivo(act) {
  if (typeof mapa === 'undefined' || !mapa) return;
  const conMapa = act.filter(t => t.mapa && t.mapa.length);
  mapa.vivo(conMapa.flatMap(t => t.mapa));
  for (const t of conMapa) if (!vistoVivo.has(t.id)) { vistoVivo.add(t.id); if (E.vista === 'mapa') mapa.irA(t.mapa.map(p => [p[0], p[1]])); }
  const l = $('#leyVivo');
  if (conMapa.length) {
    const n = [0, 0, 0, 0]; conMapa.forEach(t => t.mapa.forEach(p => n[p[2]]++));
    l.hidden = false;
    l.innerHTML = `<b>${esc(conMapa[0].titulo)}</b> · ${Math.round(conMapa[0].progreso * 100)}%<div class="chico" style="margin-top:4px">`
      + [['#8a94a6', 'pendiente', 0], ['#ffd24d', 'en proceso', 1], ['#2fd07a', 'listo', 2], ['#ff4d6d', 'no se pudo ubicar', 3]]
        .filter(x => n[x[2]]).map(([c, tx, i]) => `<span style="color:${c}">●</span> ${tx} ${n[i]}`).join(' &nbsp; ') + '</div>';
  } else l.hidden = true;
}

function pintarTrabajos() {
  const act = E.trabajos.filter(t => ['en cola', 'corriendo'].includes(t.estado));
  pintarVivo(act);
  const ind = $('#indTrab');
  if (act.length) {
    const t = act.find(t => t.estado === 'corriendo') || act[0];
    ind.innerHTML = `<div class="giro"></div><div style="max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"><b>${esc(t.titulo)}</b> <span class="tenue">${Math.round(t.progreso * 100)}% ${esc(t.mensaje || '')}${t.falta != null ? ` · faltan ≈ ${durac(t.falta)}` : ''}</span></div>${act.length > 1 ? `<span class="badge">+${act.length - 1}</span>` : ''}`;
  } else ind.innerHTML = `<span class="tenue">${E.trabajos.length ? 'Trabajos ✓' : 'Sin trabajos'}</span>`;
  const caj = $('#cajonTrab');
  if (!caj.hidden) {
    caj.innerHTML = '<div class="fila esp" style="margin-bottom:6px"><b>Trabajos</b><button class="btn chico" data-c>Cerrar</button></div>' +
      (E.trabajos.length ? '' : '<div class="tenue">Nada por aquí.</div>') +
      E.trabajos.slice(0, 25).map(t => `<div class="trab ${t.estado}"><div class="fila esp"><span class="tit">${esc(t.titulo)}</span><span class="badge ${t.estado === 'listo' ? 'ok' : ''}">${t.estado}</span></div>
        ${['en cola', 'corriendo'].includes(t.estado) ? `<div class="prog"><div style="width:${t.progreso * 100}%"></div></div><div class="fila esp chico tenue"><span><b>${Math.round(t.progreso * 100)}%</b> ${esc(t.mensaje || '')}${t.transcurrido != null ? `<br>⏱ ${tiempoTrab(t)}` : ''}</span><span>
        <button class="btn chico" data-log="${t.id}">Registro</button> <button class="btn chico peligro" data-x="${t.id}">Detener</button></span></div>`
        : `<div class="fila esp chico tenue"><span>${t.error ? esc(t.error) : ''}</span><button class="btn chico" data-log="${t.id}">Registro</button></div>`}</div>`).join('');
    $('[data-c]', caj).onclick = () => caj.hidden = true;
    $$('[data-x]', caj).forEach(b => b.onclick = () => post(`/api/trabajos/${b.dataset.x}/cancelar`).then(() => sondearTrabajos(true)));
    $$('[data-log]', caj).forEach(b => b.onclick = () => verLog(b.dataset.log));
  }
}
$('#indTrab').onclick = () => { $('#cajonTrab').hidden = !$('#cajonTrab').hidden; pintarTrabajos(); };

async function verLog(id) {
  const cu = h('<div><div class="log">cargando…</div></div>');
  let vivo = true;
  const act = async () => {
    if (!vivo) return;
    try { const t = await get(`/api/trabajos/${id}`); const l = $('.log', cu); const abajo = l.scrollTop + l.clientHeight >= l.scrollHeight - 10; l.textContent = (t.log || []).join('\n') || '(sin mensajes)'; if (abajo) l.scrollTop = l.scrollHeight; if (['en cola', 'corriendo'].includes(t.estado)) setTimeout(act, 1500); } catch (e) { }
  };
  act();
  await modal({ titulo: 'Registro del trabajo', cuerpo: cu, ancho: 900 });
  vivo = false;
}

// =========================================================================== panel lateral
const SECCIONES = [
  ['datos', 'Datos', 'datos'], ['terreno', 'Terreno', 'terreno'], ['medir', 'Medir', 'medir'], ['volumen', 'Volumen', 'volumen'],
  ['comparar', 'Avance', 'comparar'], ['orto', 'Ortofoto', 'orto'], ['informe', 'Informe', 'informe'],
];
function pintarRail() {
  const r = $('#rail'); r.innerHTML = '';
  for (const [id, nom, ic] of SECCIONES) {
    const b = h(`<button data-p="${id}" title="${nom}">${icono(ic)}<span>${nom}</span></button>`);
    b.onclick = () => { if (E.panel === id && !$('#panel').classList.contains('cerrado')) { $('#panel').classList.add('cerrado'); b.classList.remove('on'); setTimeout(() => mapa.mapa.updateSize(), 220); } else verPanel(id); };
    r.appendChild(b);
  }
  const aj = h(`<button class="abajo" title="Ajustes y actualizaciones">${icono('ajustes')}<span>Ajustes</span></button>`);
  aj.onclick = () => abrirAjustes();
  r.appendChild(aj);
}
$('#btCerrarPanel').onclick = () => { $('#panel').classList.add('cerrado'); $$('#rail button').forEach(b => b.classList.remove('on')); setTimeout(() => mapa.mapa.updateSize(), 220); };

function verPanel(id, silencioso = false) {
  if (silencioso && $('#panel').classList.contains('cerrado')) return;
  E.panel = id;
  const pan = $('#panel'); const estabaCerrado = pan.classList.contains('cerrado'); pan.classList.remove('cerrado');
  if (estabaCerrado) setTimeout(() => mapa.mapa.updateSize(), 220);
  $$('#rail button').forEach(b => b.classList.toggle('on', b.dataset.p === id));
  const s = SECCIONES.find(s => s[0] === id);
  $('#panTit').textContent = { datos: 'Datos de la obra', terreno: 'Terreno y exportaciones', medir: 'Medir', volumen: 'Volúmenes', comparar: 'Avance entre vuelos', gruas: 'Grúas', orto: 'Generar ortofoto', informe: 'Resultados e informe' }[id] || s[1];
  const c = $('#panCuerpo'); const scroll = pan.scrollTop; c.innerHTML = '';
  PANELES[id](c);
  if (silencioso) pan.scrollTop = scroll;
}

const sel = (opts, v) => opts.map(([k, t]) => `<option value="${k}"${k === v ? ' selected' : ''}>${esc(t)}</option>`).join('');
const opcionesSup = (vid) => {
  const out = [];
  for (const v of E.estado.vuelos) { if (v.tiene_dsm) out.push([`${v.id}|dsm`, `${v.fecha} · ${v.nombre} · DSM`]); if (v.tiene_dtm) out.push([`${v.id}|dtm`, `${v.fecha} · ${v.nombre} · DTM`]); }
  return out;
};

const PANELES = {
  // ------------------------------------------------------------ DATOS
  datos(c) {
    const st = E.estado;
    const op = leerPref('importar', { res: 0.5, max: 4000000, terreno: true, epsg: '' });
    c.appendChild(h(`<div class="seccion"><h3>Importar</h3>
      <div class="lista"><button class="btn prim" data-i="nube">＋ Nube LiDAR / fotogrametría (LAS, LAZ)</button>
      <button class="btn" data-i="orto">＋ Ortofoto (GeoTIFF)</button>
      <button class="btn" data-i="raster">＋ Modelo DSM / DTM (GeoTIFF)</button></div>
      <details style="margin-top:10px"><summary class="tenue chico" style="cursor:pointer">Opciones de importación</summary>
      <div class="rejilla2" style="margin-top:8px">
        <label>Celda DSM/DTM</label><select data-o="res">${sel([[0.1, '0,10 m (muy fino)'], [0.25, '0,25 m (detalle)'], [0.5, '0,50 m (recomendado)'], [1, '1,0 m (zonas grandes)'], [2, '2,0 m']].map(([a, b]) => [String(a), b]), String(op.res))}</select>
        <label>Puntos en memoria</label><select data-o="max">${sel([['2000000', '2 M'], ['4000000', '4 M (recomendado)'], ['8000000', '8 M'], ['15000000', '15 M (mucha RAM)']], String(op.max))}</select>
        <label>EPSG si falta</label><input type="text" data-o="epsg" value="${esc(op.epsg)}" placeholder="se usa el de la obra">
        <label></label><label class="ck"><input type="checkbox" data-o="terreno" ${op.terreno ? 'checked' : ''}>Calcular terreno al importar</label>
      </div><div class="chico tenue" style="margin-top:6px">Los modelos y volúmenes usan <b>todos</b> los puntos; "en memoria" es solo para 3D y perfiles.</div></details></div>`));
    $$('[data-o]', c).forEach(el => el.onchange = () => {
      const o = { res: Number($('[data-o=res]', c).value), max: Number($('[data-o=max]', c).value), epsg: $('[data-o=epsg]', c).value.trim(), terreno: $('[data-o=terreno]', c).checked };
      guardarPref('importar', o);
    });
    $('[data-i=nube]', c).onclick = async () => {
      const r = await explorar({ titulo: 'Nube de puntos LAS / LAZ (puedes marcar varios)', tipo: 'nube', multiple: true }); if (!r || !r.length) return;
      const o = leerPref('importar', op);
      const listo = (res) => { E.vueloId = res.vuelo; if (!E.modelo && !E.ortoId) E.modelo = 'cota_dsm'; refrescar().then(() => mapa.encuadrar(mapa.extensionObra(E.estado))); };
      const base = { res: o.res, max_puntos: o.max, terreno: o.terreno, epsg: o.epsg };
      if (r.length === 1) { lanzar(post('/api/vuelos/importar', { ruta: r[0], ...base }), listo); return; }
      const cuerpo = h(`<div><div class="ayuda" data-lst></div>
          <p style="margin-top:10px">¿Son partes del <b>mismo levantamiento</b> (un vuelo entregado en varios archivos) o <b>vuelos de fechas distintas</b>?</p></div>`);
      const pintarL = () => {
        $('[data-lst]', cuerpo).innerHTML = r.map((x, i) => `<div><button type="button" data-lq="${i}" title="Quitar este archivo" style="border:0;background:none;color:#e5484d;cursor:pointer;font-size:14px;padding:0 6px 0 0">✕</button>${esc(x.split(/[\\/]/).pop())}</div>`).join('');
        const t = cuerpo.closest('.modal')?.querySelector('.cab h3'); if (t) t.textContent = `${r.length} archivos seleccionados`;
        $$('[data-lq]', cuerpo).forEach(b => b.onclick = () => { r.splice(+b.dataset.lq, 1); if (!r.length) cuerpo.closest('.modal-fondo')?.querySelector('[data-x]')?.click(); else pintarL(); });
      };
      pintarL();
      const modo = await modal({ titulo: `${r.length} archivos seleccionados`, ancho: 520, cuerpo,
        botones: [{ texto: 'Cancelar' }, { texto: 'Vuelos separados', valor: () => 'sep' }, { texto: 'Unir en un solo vuelo', clase: 'prim', valor: () => 'unir' }] });
      if (modo === 'unir' && r.length === 1) lanzar(post('/api/vuelos/importar', { ruta: r[0], ...base }), listo);
      else if (modo === 'unir') lanzar(post('/api/vuelos/importar', { rutas: r, ...base }), listo);
      else if (modo === 'sep') for (const x of r) await lanzar(post('/api/vuelos/importar', { ruta: x, ...base }), listo);
    };
    $('[data-i=orto]', c).onclick = async () => {
      const r = await explorar({ titulo: 'Ortofoto GeoTIFF', tipo: 'raster', clave: 'orto' }); if (!r) return;
      lanzar(post('/api/ortos/importar', { ruta: r }), (res) => { E.ortoId = res.orto; refrescar().then(() => { mapa.ortofoto(orto()); mapa.encuadrar(mapa.extensionObra(E.estado)); }); });
    };
    $('[data-i=raster]', c).onclick = async () => {
      const r = await explorar({ titulo: 'Modelo de elevación GeoTIFF', tipo: 'raster' }); if (!r) return;
      const t = await modal({ titulo: '¿Qué tipo de modelo es?', ancho: 460, cuerpo: `<div class="rejilla2"><label>Tipo</label><select data-t><option value="dsm">DSM · superficie (con objetos)</option><option value="dtm">DTM · terreno desnudo</option></select>
        <label>Agregar a</label><select data-v><option value="">Vuelo nuevo</option>${E.estado.vuelos.map(v => `<option value="${v.id}">${esc(v.nombre)}</option>`).join('')}</select></div>`,
        botones: [{ texto: 'Cancelar' }, { texto: 'Importar', clase: 'prim', valor: (cu) => ({ tipo: $('[data-t]', cu).value, vuelo: $('[data-v]', cu).value }) }] });
      if (!t || t === 'Cancelar') return;
      lanzar(post('/api/rasters/importar', { ruta: r, ...t }), (res) => { E.vueloId = res.vuelo; if (!E.modelo) E.modelo = t.tipo === 'dtm' ? 'cota_dtm' : 'cota_dsm'; refrescar(); });
    };
    // vuelos
    const sv = h(`<div class="seccion"><h3>Vuelos (${st.vuelos.length})</h3><div class="lista"></div></div>`);
    if (!st.vuelos.length) $('.lista', sv).appendChild(h('<div class="tenue chico">Aún no hay vuelos. Importa un LAS/LAZ de DJI Terra.</div>'));
    for (const v of st.vuelos) {
      const tipo = { lidar: ['lidar', 'LiDAR'], fotogrametria: ['foto', 'Fotogrametría'], raster: ['raster', 'Raster'] }[v.tipo] || ['', v.tipo];
      const el = h(`<div class="item ${v.id === E.vueloId ? 'on' : ''}"><div class="tit"><span class="crece">${esc(v.nombre)}</span><span class="badge ${tipo[0]}">${tipo[1]}</span></div>
        <div class="fila chico tenue" style="margin-top:4px;flex-wrap:wrap;gap:6px"><input type="date" value="${esc(v.fecha || '')}" data-f style="padding:2px 6px">
        ${v.n_total ? `<span>${num(v.n_total / 1e6, 1)} M pts</span>` : ''}<span>celda ${num(v.res, 2)} m</span>
        ${v.tiene_dtm ? '<span class="badge ok">DTM</span>' : '<span class="badge">sin DTM</span>'}${v.tiene_rgb ? '<span class="badge">RGB</span>' : ''}</div>
        <div class="acc"><button class="btn chico" data-a="act">Usar</button><button class="btn chico" data-a="ver">Encuadrar</button><button class="btn chico" data-a="ren">Renombrar</button><button class="btn chico" data-a="aju" title="Mover toda la nube a coordenadas o cota conocidas">Ajustar</button>${v.n_total && st.ortos.length ? '<button class="btn chico" data-a="col">Colorear</button>' : ''}<button class="btn chico peligro" data-a="del">Quitar</button></div>
        ${v.coloreado_con ? `<div class="chico tenue" style="margin-top:4px">Color tomado de: ${esc(v.coloreado_con)}</div>` : ''}</div>`);
      $('[data-a=col]', el)?.addEventListener('click', () => colorearVuelo(v));
      $('[data-f]', el).onchange = (e) => patch(`/api/vuelos/${v.id}`, { fecha: e.target.value }).then(refrescar).catch(fallo);
      $('[data-a=act]', el).onclick = () => { E.vueloId = v.id; guardarPref('vuelo', v.id); sincronizar(); verPanel('datos', true); };
      $('[data-a=ver]', el).onclick = () => mapa.encuadrar([v.extent[0], v.extent[2], v.extent[1], v.extent[3]]);
      $('[data-a=ren]', el).onclick = async () => { const n = await preguntar('Renombrar vuelo', 'Nuevo nombre:', v.nombre); if (n) patch(`/api/vuelos/${v.id}`, { nombre: n }).then(refrescar).catch(fallo); };
      $('[data-a=aju]', el).onclick = () => ajustarVuelo(v);
      $('[data-a=del]', el).onclick = async () => { if (await confirmar('Quitar vuelo', `¿Quitar <b>${esc(v.nombre)}</b> de la obra? El archivo original no se borra.`)) del(`/api/vuelos/${v.id}`).then(refrescar).catch(fallo); };
      $('.lista', sv).appendChild(el);
    }
    c.appendChild(sv);
    const so = h(`<div class="seccion"><h3>Ortofotos (${st.ortos.length})</h3><div class="lista"></div></div>`);
    if (!st.ortos.length) $('.lista', so).appendChild(h('<div class="tenue chico">Sin ortofotos. Importa un GeoTIFF o genera una en la sección Ortofoto.</div>'));
    for (const o of st.ortos) {
      const el = h(`<div class="item ${o.id === E.ortoId ? 'on' : ''}"><div class="tit"><span class="crece">${esc(o.nombre)}</span><span class="badge">${num(o.res_original * 100, 1)} cm/px</span></div>
        <div class="fila chico tenue" style="margin-top:4px;gap:6px"><input type="date" value="${esc(o.fecha || '')}" data-f style="padding:2px 6px"><span>${o.ancho}×${o.alto} px</span>${o.motor ? `<span class="badge">${esc(o.motor)}</span>` : ''}</div>
        ${o.error_gps_m ? `<div class="chico tenue" style="margin-top:3px">${o.unidas}/${o.fotos} fotos · ajuste GPS ${num(o.error_gps_m, 2)} m</div>` : ''}
        <div class="acc"><button class="btn chico" data-a="act">Mostrar</button><button class="btn chico" data-a="ver">Encuadrar</button><button class="btn chico" data-a="exp">Exportar</button><button class="btn chico" data-a="ren">Renombrar</button><button class="btn chico peligro" data-a="del">Quitar</button></div></div>`);
      $('[data-f]', el).onchange = (e) => patch(`/api/ortos/${o.id}`, { fecha: e.target.value }).then(refrescar).catch(fallo);
      $('[data-a=act]', el).onclick = () => { E.ortoId = o.id; $('#selOrto').value = o.id; mapa.ortofoto(o); verPanel('datos', true); };
      $('[data-a=exp]', el).onclick = () => exportarOrto(o);
      $('[data-a=ver]', el).onclick = () => mapa.encuadrar([o.extent[0], o.extent[2], o.extent[1], o.extent[3]]);
      $('[data-a=ren]', el).onclick = async () => { const n = await preguntar('Renombrar ortofoto', 'Nuevo nombre:', o.nombre); if (n) patch(`/api/ortos/${o.id}`, { nombre: n }).then(refrescar).catch(fallo); };
      $('[data-a=del]', el).onclick = async () => { if (await confirmar('Quitar ortofoto', `¿Quitar <b>${esc(o.nombre)}</b>?`)) del(`/api/ortos/${o.id}`).then(() => { if (E.ortoId === o.id) { E.ortoId = null; mapa.ortofoto(null); } refrescar(); }).catch(fallo); };
      $('.lista', so).appendChild(el);
    }
    c.appendChild(so);
    c.appendChild(h(`<div class="seccion"><h3>Obra</h3><div class="rejilla2 chico">
      <label>Coordenadas</label><div>${st.crs ? esc(st.crs.nombre) + (st.crs.epsg ? ` (EPSG:${st.crs.epsg})` : '') : '<span class="tenue">se tomará del primer archivo</span>'} <button class="btn chico" data-epsg>Cambiar</button></div>
      <label>Carpeta</label><div class="mono" style="word-break:break-all">${esc(st.carpeta)}</div>
      ${E.info.red ? `<label>En la red</label><div class="mono">http://${esc(E.info.ip)}:${E.info.puerto}</div>` : ''}</div></div>`));
    $('[data-epsg]', c).onclick = async () => { const v = await preguntar('Sistema de coordenadas de la obra', 'Código EPSG (9377 = MAGNA-SIRGAS Origen Nacional). Afecta a los datos que importes después.', st.crs?.epsg || ''); if (v) patch('/api/proyecto', { epsg: v }).then(e => { E.estado = e; sincronizar(); verPanel('datos', true); }).catch(fallo); };
  },

  // ------------------------------------------------------------ TERRENO
  terreno(c) {
    const v = vuelo();
    if (!v) { c.appendChild(h('<div class="vacio">Importa un vuelo primero.</div>')); return; }
    const p = Object.assign({ ventana_max_m: 20, pendiente: 0.3, dh0: 0.3, usar_clase_las: true }, v.params?.terreno || {});
    c.appendChild(h(`<div class="seccion"><h3>Separar terreno de objetos · ${esc(v.nombre)}</h3>
      ${v.n_total ? '' : '<div class="ayuda">Este vuelo viene de un raster: su terreno se importa como DTM GeoTIFF.</div>'}
      <div class="rejilla2"><label>Objeto más grande</label><input type="number" data-p="ventana_max_m" value="${p.ventana_max_m}" step="5" min="2">
      <label>Pendiente terreno</label><input type="number" data-p="pendiente" value="${p.pendiente}" step="0.05" min="0.02">
      <label>Tolerancia</label><input type="number" data-p="dh0" value="${p.dh0}" step="0.05" min="0.05">
      <label></label><label class="ck"><input type="checkbox" data-p="usar_clase_las" ${p.usar_clase_las ? 'checked' : ''}>Usar el suelo clasificado del LAS ${v.trae_suelo ? '<span class="badge ok">lo trae</span>' : '<span class="badge">no trae</span>'}</label></div>
      <div class="ayuda" style="margin:8px 0">"Objeto más grande" debe superar la losa o el edificio más ancho (m). Sube la pendiente en laderas fuertes.</div>
      <div class="fila" style="gap:8px;flex-wrap:wrap"><button class="btn prim crece" data-calc ${v.n_total ? '' : 'disabled'}>Calcular terreno (DTM)</button>
      ${(v.terrenos_prev || []).length ? `<button class="btn crece" data-rev title="Deshace el último cálculo de terreno">↶ Volver al anterior</button>` : ''}</div>
      ${(v.terrenos_prev || []).length ? `<div class="chico tenue" style="margin-top:6px">Puedes volver atrás ${v.terrenos_prev.length} ${v.terrenos_prev.length === 1 ? 'vez' : 'veces'}. Último cálculo: ${esc(v.terrenos_prev.at(-1).fecha)}${v.terrenos_prev.at(-1).archivo ? '' : ' (antes no había terreno)'}.</div>` : ''}</div>`));
    $('[data-rev]', c)?.addEventListener('click', async () => {
      try { const r = await post(`/api/vuelos/${v.id}/terreno/revertir`, {}); E.clave3d = null; await refrescar(); actualizarModelo(); if (E.vista === '3d') cargar3D(true);
        aviso(r.tiene_dtm ? 'Volviste al terreno anterior' : 'Terreno quitado: el vuelo queda como antes de calcularlo', 'ok', 6000); }
      catch (e) { fallo(e); }
    });
    $('[data-calc]', c).onclick = () => {
      const q = {}; $$('[data-p]', c).forEach(i => q[i.dataset.p] = i.type === 'checkbox' ? i.checked : Number(i.value));
      lanzar(post(`/api/vuelos/${v.id}/terreno`, q), () => {
        E.clave3d = null; if (!E.modelo) E.modelo = 'cota_dtm'; actualizarModelo();
        // mostrar la superficie del terreno en el 3D (como en Cyclone 3DR), sin la nube encima
        if (!$('#sup3d').value) { $('#sup3d').value = 'homogenea'; guardarPref('sup3d', 'homogenea'); }
        $('#ckNube3d').checked = false; cambiarVista('3d'); cargar3D(true);
        aviso('Terreno listo: lo ves en 3D. Activa «Nube» para ver los puntos encima.', 'ok', 7000);
      });
    };
    if (v.tiene_dtm) seccionEditarTerreno(c, v);
    c.appendChild(h(`<div class="seccion"><h3>Exportar</h3><div class="lista">
      <button class="btn" data-x="dsm" ${v.tiene_dsm ? '' : 'disabled'}>DSM · superficie (GeoTIFF)</button>
      <button class="btn" data-x="dtm" ${v.tiene_dtm ? '' : 'disabled'}>DTM · terreno (GeoTIFF)</button>
      <button class="btn" data-x="ndsm" ${v.tiene_dtm && v.tiene_dsm ? '' : 'disabled'}>Altura de objetos · nDSM (GeoTIFF)</button>
      <div class="fila"><button class="btn crece" data-curvas ${v.tiene_dtm ? '' : 'disabled'}>Curvas de nivel (DXF)</button><span class="tenue">cada</span><input type="number" data-eq value="${leerPref('eq', 1)}" step="0.5" min="0.1" style="width:70px"><span class="tenue">m</span></div>
      <button class="btn" data-las ${v.tiene_dtm && v.n_total ? '' : 'disabled'}>Nube clasificada LAZ (suelo + altura sobre terreno)</button>
      <button class="btn" data-lasc ${v.n_total && E.estado.ortos.length ? '' : 'disabled'}>Nube coloreada con ortofoto (LAZ completo)</button></div>
      <div class="ayuda" style="margin-top:8px">Las curvas salen como polilíneas 3D en capas CURVAS y CURVAS_MAESTRAS (cada 5) para AutoCAD / Civil 3D.</div></div>`));
    const n3 = E.estado.resultados.filter(r => r.tipo === 'polilinea3d' && r.vuelo === v.id).length;
    c.appendChild(h(`<div class="seccion"><h3>Para Civil 3D</h3>
      <button class="btn prim" style="width:100%;justify-content:center" data-p3d>${icono('polilinea3d')} Dibujar polilínea 3D (L)</button>
      <div class="lista" style="margin-top:8px">
      <button class="btn" data-civ="dxf" ${n3 ? '' : 'disabled'}>Polilíneas 3D (DXF por capas) · ${n3}</button>
      <button class="btn" data-civ="csv" ${n3 ? '' : 'disabled'}>Puntos PNEZD (CSV) de las polilíneas</button>
      <div class="fila"><button class="btn crece" data-civ="landxml" ${v.tiene_dtm ? '' : 'disabled'}>Superficie del terreno (LandXML)</button><span class="tenue">malla</span><select data-paso>${sel([['0.5', '0,5 m'], ['1', '1 m'], ['2', '2 m'], ['5', '5 m']], String(leerPref('pasoXml', 1)))}</select></div></div>
      <div class="ayuda" style="margin-top:8px">Dibuja bordes de vía, pie y corona de taludes, cunetas o bordes de estructura: cada vértice toma la cota del levantamiento.
      En Civil 3D: la <b>superficie</b> se crea con <i>Crear superficie a partir de LandXML</i> (lleva tus polilíneas como líneas de quiebre);
      el DXF trae las polilíneas 3D por capa; los puntos se importan con el formato <i>PNEZD (separado por comas)</i>.</div></div>`));
    $('[data-p3d]', c).onclick = () => herramienta('polilinea3d');
    $$('[data-civ]', c).forEach(b => b.onclick = () => { const paso = $('[data-paso]', c).value; guardarPref('pasoXml', Number(paso)); descargar(`/api/exportar/civil?vuelo=${v.id}&formato=${b.dataset.civ}&paso=${paso}`); });
    listaResultados(c, ['polilinea3d'], 'Polilíneas 3D');
    $$('[data-x]', c).forEach(b => b.onclick = () => descargar(`/api/exportar/raster?vuelo=${v.id}&tipo=${b.dataset.x}`));
    $('[data-curvas]', c).onclick = () => { const eq = Number($('[data-eq]', c).value); guardarPref('eq', eq); descargar(`/api/exportar/curvas?vuelo=${v.id}&equidistancia=${eq}`); };
    $('[data-las]', c).onclick = () => lanzar(post('/api/exportar/las', { vuelo: v.id }), (r) => descargar(r.descarga));
    $('[data-lasc]', c).onclick = async () => { const o = await elegirOrto('Nube coloreada', 'Se escribe una copia completa del LAS/LAZ con el color RGB de la ortofoto (todos los puntos, no solo la muestra).'); if (o) lanzar(post('/api/exportar/las_coloreada', { vuelo: v.id, orto: o }), (r) => descargar(r.descarga)); };
  },

  // ------------------------------------------------------------ MEDIR
  medir(c) {
    c.appendChild(h(`<div class="seccion"><h3>Herramientas</h3><div class="lista">
      <button class="btn" data-h="distancia">${icono('distancia')} Distancia (horizontal, inclinada y desnivel)</button>
      <button class="btn" data-h="area">${icono('area')} Área y perímetro</button>
      <button class="btn" data-h="perfil">${icono('perfil')} Perfil / corte del terreno</button>
      <button class="btn" data-h="info">${icono('info')} Consultar cota de un punto</button>
      <button class="btn" data-h="etiqueta">${icono('etiqueta')} Etiqueta de coordenadas y cota (E)</button></div>
      <div class="rejilla2" style="margin-top:10px"><label>Corredor del perfil</label><select data-ancho>${sel([['0.5', '0,5 m'], ['1', '1 m'], ['2', '2 m'], ['5', '5 m']], String(leerPref('anchoPerfil', 1)))}</select></div>
      <div class="ayuda" style="margin-top:8px">Atajos en el mapa: <b>D</b> distancia · <b>A</b> área · <b>P</b> perfil · <b>V</b> volumen · <b>E</b> etiqueta · <b>I</b> cota · <b>Esc</b> cancelar · <b>Retroceso</b> borra el último punto.</div></div>`));
    $$('[data-h]', c).forEach(b => b.onclick = () => herramienta(b.dataset.h));
    $('[data-ancho]', c).onchange = (e) => guardarPref('anchoPerfil', Number(e.target.value));
    seccionEtiquetas(c);
    listaResultados(c, ['distancia', 'area', 'perfil'], 'Medidas');
  },

  // ------------------------------------------------------------ VOLUMEN
  volumen(c) {
    const v = vuelo();
    if (!v) { c.appendChild(h('<div class="vacio">Importa un vuelo primero.</div>')); return; }
    const o = Object.assign({ sup: 'dsm', base: 'plano_borde', cota: null, baseVuelo: '', baseSup: 'dsm' }, leerPref('vol', {}));
    const otras = opcionesSup().filter(([k]) => !k.startsWith(v.id + '|' + o.sup));
    c.appendChild(h(`<div class="seccion"><h3>Configurar · ${esc(v.nombre)}</h3><div class="rejilla2">
      <label>Medir sobre</label><select data-v="sup">${sel([['dsm', 'Superficie (DSM)'], ['dtm', 'Terreno (DTM)']], o.sup)}</select>
      <label>Base</label><select data-v="base">${sel([['plano_borde', 'Plano ajustado al borde (acopios)'], ['minimo_borde', 'Plano a la cota mínima del borde'], ['plano_cota', 'Plano horizontal a una cota'], ['superficie', 'Otra superficie (vuelo anterior)']], o.base)}</select>
      <label data-fila="cota">Cota</label><input data-fila="cota" type="number" step="0.1" data-v="cota" value="${o.cota ?? ''}" placeholder="m">
      <label data-fila="sup2">Superficie base</label><select data-fila="sup2" data-v="baseSel">${sel(otras, `${o.baseVuelo}|${o.baseSup}`)}</select></div>
      <button class="btn prim" style="margin-top:10px;width:100%;justify-content:center" data-dib>${icono('poligono')} Dibujar polígono en el mapa</button>
      <div class="ayuda" style="margin-top:8px"><b class="corte">Corte</b> = material por encima de la base (acopio / a retirar). <b class="relleno">Relleno</b> = hueco por debajo (a llenar).</div></div>`));
    const filas = () => { const b = $('[data-v=base]', c).value; $$('[data-fila=cota]', c).forEach(e => e.hidden = b !== 'plano_cota'); $$('[data-fila=sup2]', c).forEach(e => e.hidden = b !== 'superficie'); };
    filas();
    const guardar = () => {
      const [bv, bs] = ($('[data-v=baseSel]', c).value || '|').split('|');
      const cota = $('[data-v=cota]', c).value;
      guardarPref('vol', { sup: $('[data-v=sup]', c).value, base: $('[data-v=base]', c).value, cota: cota === '' ? null : Number(cota), baseVuelo: bv, baseSup: bs });
      filas();
    };
    $$('[data-v]', c).forEach(e => e.onchange = guardar); guardar();
    $('[data-dib]', c).onclick = () => herramienta('poligono');
    if (E.ultimoVol) {
      const d = E.ultimoVol.datos;
      c.appendChild(h(`<div class="seccion"><h3>Último cálculo</h3><div class="kpi">
        <div><div class="v corte">${num(d['Corte (m³)'], 1)}</div><div class="l">m³ corte</div></div><div><div class="v relleno">${num(d['Relleno (m³)'], 1)}</div><div class="l">m³ relleno</div></div>
        <div><div class="v">${num(d['Neto (m³)'], 1)}</div><div class="l">m³ neto</div></div><div><div class="v">${num(d['Área (m²)'], 1)}</div><div class="l">m² de área</div></div></div>
        <div class="chico tenue" style="margin-top:8px">${esc(d['Base'])}${d['Área sin datos (m²)'] > 0 ? ` · <span style="color:var(--acento2)">${num(d['Área sin datos (m²)'], 1)} m² sin datos</span>` : ''}</div></div>`));
    }
    listaResultados(c, ['volumen'], 'Volúmenes calculados');
  },

  // ------------------------------------------------------------ COMPARAR
  comparar(c) {
    const ops = opcionesSup();
    if (ops.length < 2) { c.appendChild(h('<div class="vacio">Importa al menos dos vuelos (por ejemplo, de dos fechas) para ver el avance.</div>')); listaResultados(c, ['comparacion'], 'Comparaciones'); return; }
    const dsm = ops.filter(o => o[0].endsWith('dsm'));
    const pa = leerPref('cmpA', (dsm[0] || ops[0])[0]), pb = leerPref('cmpB', (dsm[dsm.length - 1] || ops[ops.length - 1])[0]);
    c.appendChild(h(`<div class="seccion"><h3>Comparar dos superficies</h3><div class="rejilla2">
      <label>Antes</label><select data-a>${sel(ops, pa)}</select><label>Después</label><select data-b>${sel(ops, pb)}</select>
      <label>Ignorar &lt;</label><div class="fila"><input type="number" data-u value="${leerPref('cmpU', 0.1)}" step="0.05" min="0" style="width:80px"><span class="tenue">m (ruido)</span></div></div>
      <button class="btn prim" style="margin-top:10px;width:100%;justify-content:center" data-go>Calcular cambio</button>
      <div class="ayuda" style="margin-top:8px">En el mapa: <b class="relleno">azul</b> = bajó (excavación), <b class="corte">rojo</b> = subió (relleno / obra nueva). Para el volumen de una zona concreta usa Volúmenes → "Otra superficie".</div></div>`));
    $('[data-go]', c).onclick = () => {
      const [av, as] = $('[data-a]', c).value.split('|'), [bv, bs] = $('[data-b]', c).value.split('|'), u = Number($('[data-u]', c).value);
      if (av === bv && as === bs) return aviso('Elige dos superficies distintas', 'error');
      guardarPref('cmpA', $('[data-a]', c).value); guardarPref('cmpB', $('[data-b]', c).value); guardarPref('cmpU', u);
      lanzar(post('/api/comparar', { antes_vuelo: av, antes_sup: as, despues_vuelo: bv, despues_sup: bs, umbral: u }), (r) => { E.difId = r.diferencia; E.modelo = 'diferencia'; $('#selModelo').value = 'diferencia'; actualizarModelo(); });
    };
    if (E.estado.diferencias.length) {
      const s = h(`<div class="seccion"><h3>Mapas de diferencia</h3><div class="lista"></div></div>`);
      for (const d of [...E.estado.diferencias].reverse()) {
        const el = h(`<div class="item ${d.id === E.difId && E.modelo === 'diferencia' ? 'on' : ''}"><div class="tit">${esc(d.nombre)}</div><div class="acc"><button class="btn chico" data-ver>Ver en mapa</button><button class="btn chico" data-tif>GeoTIFF</button></div></div>`);
        $('[data-ver]', el).onclick = () => { E.difId = d.id; E.modelo = 'diferencia'; $('#selModelo').value = 'diferencia'; actualizarModelo(); cambiarVista('mapa'); verPanel('comparar', true); };
        $('[data-tif]', el).onclick = () => descargar(`/api/exportar/diferencia/${d.id}`);
        $('.lista', s).appendChild(el);
      }
      c.appendChild(s);
    }
    listaResultados(c, ['comparacion'], 'Resultados');
  },

  // ------------------------------------------------------------ GRÚAS
  gruas(c) {
    const d = leerPref('gruaDef', { altura_pluma: 40, radio: 50, contrapluma: 15, margen: 2 });
    c.appendChild(h(`<div class="seccion"><h3>Valores para grúas nuevas</h3><div class="rejilla2">
      <label>Altura inferior pluma</label><input type="number" data-d="altura_pluma" value="${d.altura_pluma}" step="1">
      <label>Radio de pluma</label><input type="number" data-d="radio" value="${d.radio}" step="1">
      <label>Contrapluma</label><input type="number" data-d="contrapluma" value="${d.contrapluma}" step="1">
      <label>Margen vertical</label><input type="number" data-d="margen" value="${d.margen}" step="0.5"></div>
      <div class="fila" style="margin-top:10px"><button class="btn prim crece" data-col>${icono('grua')} Colocar en el mapa</button>
      <button class="btn" data-imp title="Importar CSV">Importar</button><button class="btn" data-exp title="Exportar CSV">Exportar</button></div></div>`));
    $$('[data-d]', c).forEach(i => i.onchange = () => { const o = {}; $$('[data-d]', c).forEach(x => o[x.dataset.d] = Number(x.value)); guardarPref('gruaDef', o); });
    $('[data-col]', c).onclick = () => herramienta('grua');
    $('[data-exp]', c).onclick = () => {
      const cols = ['nombre', 'x', 'y', 'cota_base', 'altura_pluma', 'radio', 'contrapluma', 'margen', 'az_desde', 'az_hasta'];
      const txt = [cols.join(';'), ...E.estado.gruas.map(g => cols.map(k => g[k] ?? '').join(';'))].join('\n');
      const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([txt], { type: 'text/csv' })); a.download = 'gruas.csv'; a.click();
    };
    $('[data-imp]', c).onclick = () => {
      const i = document.createElement('input'); i.type = 'file'; i.accept = '.csv,text/csv';
      i.onchange = async () => {
        const t = await i.files[0].text(); const ln = t.trim().split(/\r?\n/); const sep = ln[0].includes(';') ? ';' : ',';
        const cab = ln[0].split(sep).map(s => s.trim().toLowerCase());
        for (const l of ln.slice(1)) { const v = l.split(sep); const g = { id: '' }; cab.forEach((k, j) => g[k] = v[j] === undefined || v[j] === '' ? null : (k === 'nombre' ? v[j] : Number(String(v[j]).replace(',', '.')))); if (g.x && g.y) E.estado.gruas.push({ ...d, ...g }); }
        await guardarGruas(); verPanel('gruas', true);
      };
      i.click();
    };
    const lista = h(`<div class="seccion"><h3>Grúas (${E.estado.gruas.length})</h3><div class="lista"></div></div>`);
    if (!E.estado.gruas.length) $('.lista', lista).appendChild(h('<div class="tenue chico">Coloca las grúas en el mapa (G). Después puedes arrastrarlas.</div>'));
    const det = Object.fromEntries((detalleGruas() || []).map(x => [x.id, x]));
    E.estado.gruas.forEach((g, idx) => {
      const r = det[g.id]?.fila;
      const el = h(`<div class="item"><div class="tit"><input type="text" data-k="nombre" value="${esc(g.nombre)}" style="flex:1;font-weight:600">
        <button class="btn chico" data-ir title="Ver">⌖</button><button class="btn chico peligro" data-q title="Quitar">✕</button></div>
        <div class="rejilla2 chico" style="grid-template-columns:1fr 1fr 1fr;margin-top:8px;gap:6px">
        ${[['altura_pluma', 'Alt. pluma'], ['radio', 'Radio'], ['contrapluma', 'Contrapl.'], ['margen', 'Margen'], ['cota_base', 'Cota base'], ['az_desde', 'Giro desde °'], ['az_hasta', 'Giro hasta °'], ['x', 'X'], ['y', 'Y']]
          .map(([k, t]) => `<div><div class="tenue">${t}</div><input type="number" data-k="${k}" value="${g[k] ?? ''}" step="${k === 'x' || k === 'y' ? 0.01 : 0.5}" style="width:100%" placeholder="${k === 'cota_base' ? 'terreno' : k.startsWith('az') ? 'opcional' : ''}"></div>`).join('')}</div>
        ${r ? `<div class="kpi" style="margin-top:8px"><div><div class="v" style="color:${r['Giro libre máx. (°)'] >= 360 ? 'var(--ok)' : 'var(--acento2)'}">${r['Giro libre máx. (°)']}°</div><div class="l">giro libre</div></div>
          <div><div class="v" style="color:${r['Extra p/ 360° (m)'] > 0 ? 'var(--mal)' : 'var(--ok)'}">+${num(r['Extra p/ 360° (m)'], 1)} m</div><div class="l">para 360°</div></div>
          ${r['Extra p/ giro requerido (m)'] !== null ? `<div style="grid-column:1/-1"><div class="v" style="font-size:15px">+${num(r['Extra p/ giro requerido (m)'], 1)} m <span class="tenue chico">(${esc(r['Ruta'])})</span></div><div class="l">para el giro ${g.az_desde}° → ${g.az_hasta}°</div></div>` : ''}</div>
          <div class="chico tenue" style="margin-top:4px">Base ${num(r['Cota base (m)'], 2)} · pluma ${num(r['Cota inferior pluma (m)'], 2)}${r['Mástil obstruido (m)'] > 3 ? ` · <span style="color:var(--mal)">algo de ${num(r['Mástil obstruido (m)'], 1)} m junto al mástil</span>` : ''}</div>` : ''}</div>`);
      $$('[data-k]', el).forEach(i => i.onchange = () => { const k = i.dataset.k; g[k] = k === 'nombre' ? i.value : (i.value === '' ? null : Number(i.value)); guardarGruas(); });
      $('[data-ir]', el).onclick = () => { cambiarVista('mapa'); mapa.irA([[g.x - g.radio, g.y - g.radio], [g.x + g.radio, g.y + g.radio]]); };
      $('[data-q]', el).onclick = () => { E.estado.gruas.splice(idx, 1); guardarGruas().then(() => verPanel('gruas', true)); };
      $('.lista', lista).appendChild(el);
    });
    c.appendChild(lista);
    const v = vuelo();
    c.appendChild(h(`<div class="seccion"><button class="btn prim" style="width:100%;justify-content:center" data-an ${v && v.tiene_dsm && E.estado.gruas.length ? '' : 'disabled'}>▶ Analizar giro sobre «${esc(v?.nombre || '—')}»</button>
      <div class="ayuda" style="margin-top:8px">Barre pluma y contrapluma cada 1° sobre el DSM del vuelo (todos los puntos).<br>
      Anillo: <b style="color:#33d973">■</b> libre <b style="color:#f28c1a">■</b> terreno <b style="color:#ff3030">■</b> objeto (losa, postes, cables, árboles) <b style="color:#888">■</b> sin datos.<br>
      La altura de pluma se mide desde la base del mástil hasta la parte <b>inferior</b> de la pluma. Cota base vacía = terreno en el mástil. Giro desde/hasta: azimut (0° = norte, horario), opcional.</div></div>`));
    $('[data-an]', c).onclick = () => lanzar(post('/api/gruas/analizar', { vuelo: E.vueloId }), () => { pintarVectores(); if (E.tres) E.tres.gruas(detalleGruas(), E.estado.meta.origen, $('#ckGruas3d').checked); });
    const rg = [...E.estado.resultados].reverse().find(r => r.tipo === 'gruas' && r.vuelo === E.vueloId);
    if (rg) c.appendChild(h(`<div class="seccion"><h3>Último análisis · ${esc(rg.fecha.replace('T', ' '))}</h3>${tablaDatos(rg.datos)}</div>`));
  },

  // ------------------------------------------------------------ ORTOFOTO (ODM)
  orto(c) {
    const o = leerPref('orto22', { motor: 'lmap', calidad: '', resolucion: '', odm_dir: '', gpu: false, host: 'localhost', puerto: 3000, cargar_nube: false });
    const s = h(`<div><div class="seccion"><h3>1 · Fotos del dron</h3>
      <div class="fila"><input type="text" data-c="carpeta" class="crece" placeholder="carpeta con las fotos" value="${esc(o.carpeta || '')}"><button class="btn" data-elegir>Elegir…</button></div>
      <div class="chico" data-info style="margin-top:6px"></div>
      <details data-fdet hidden style="margin-top:4px"><summary class="chico" style="cursor:pointer">Ver / quitar fotos</summary>
        <div class="chico" data-flista style="max-height:220px;overflow:auto;margin-top:4px"></div></details>
      <div class="rejilla2" style="margin-top:8px"><label>Puntos de control</label><div class="fila"><input type="text" data-c="gcp" class="crece" placeholder="opcional: gcp_list.txt" value="${esc(o.gcp || '')}"><button class="btn chico" data-gcp>…</button></div></div></div>
      <div class="seccion"><h3>2 · Motor de procesamiento</h3><div class="rejilla2">
        <label>Dónde procesar</label><select data-c="motor">${sel([['lmap', 'LMap (integrado, sin programas)'], ['nativo', 'ODM instalado en este PC'], ['docker', 'ODM en Docker Desktop'], ['nodeodm', 'ODM en otro PC / servidor']], o.motor)}</select>
        <label data-m="lmap"></label><div data-m="lmap" class="ayuda">Motor propio de LMap: reconstruye las fotos en 3D (posición de cada foto, lente y terreno), las georreferencia con el GPS en el sistema de la obra y arma la ortofoto corrigiendo las pendientes. También entrega el modelo de superficie (DSM). No necesita instalar ni licenciar nada.</div>
        <label data-m="nativo">Carpeta ODM</label><div data-m="nativo" class="fila"><input type="text" data-c="odm_dir" class="crece" value="${esc(o.odm_dir)}" placeholder="donde está run.bat"><button class="btn chico" data-odm>…</button></div>
        <label data-m="docker"></label><label data-m="docker" class="ck"><input type="checkbox" data-c="gpu" ${o.gpu ? 'checked' : ''}>Usar GPU NVIDIA</label>
        <label data-m="nodeodm">Servidor</label><input data-m="nodeodm" type="text" data-c="host" value="${esc(o.host)}">
        <label data-m="nodeodm">Puerto</label><input data-m="nodeodm" type="number" data-c="puerto" value="${o.puerto}">
        <label data-m="nodeodm">Token</label><input data-m="nodeodm" type="password" data-c="token" placeholder="si lo pide">
      </div><div class="chico tenue" data-estado style="margin-top:6px"></div></div>
      <div class="seccion"><h3>3 · Calidad</h3><div class="rejilla2">
        <label>Calidad</label><select data-c="calidad"></select>
        <label>Resolución</label><div class="fila"><input type="number" data-c="resolucion" value="${o.resolucion || ''}" step="0.5" min="0.5" placeholder="según calidad" style="width:110px"><span class="tenue">cm/px</span></div>
        <label>Nombre</label><input type="text" data-c="nombre" value="${esc(o.nombre || '')}">
        <label>Fecha del vuelo</label><input type="date" data-c="fecha" value="${new Date().toISOString().slice(0, 10)}">
        <label data-sololodm></label><label class="ck" data-sololodm><input type="checkbox" data-c="cargar_nube" ${o.cargar_nube ? 'checked' : ''}>Cargar también la nube densa (solo ODM)</label></div>
      <button class="btn prim" style="margin-top:12px;width:100%;justify-content:center" data-go>▶ Generar ortofoto</button>
      <div data-prog style="margin-top:10px"></div></div>
      <div class="seccion"><h3>Modelo 3D desde video</h3>
      <div class="fila"><input type="text" data-v="video" class="crece" placeholder="uno o varios videos del dron (MP4, MOV)" value="${esc(leerPref('video3d', {}).video || '')}"><button class="btn" data-elegirv>Elegir…</button></div>
      <div data-vlista class="chico" style="margin-top:6px"></div>
      <div class="rejilla2" style="margin-top:8px"><label>Detalle</label><select data-v="nivel">${sel([['0', 'Rápido'], ['1', 'Normal'], ['2', 'Alto (más lento)']], '1')}</select></div>
      <button class="btn prim" style="margin-top:10px;width:100%;justify-content:center" data-go3d>▶ Generar modelo 3D</button>
      <div class="ayuda" style="margin-top:8px">Saca los cuadros más nítidos del video, los reconstruye en 3D y entrega una nube densa en color que ves en la vista <b>3D</b> (también sirve para volúmenes y perfiles).
      Puedes marcar <b>varios videos</b> de la misma obra: se unen en un solo modelo. Si vuelves a <b>Elegir…</b> se agregan a los que ya están; con la <b>✕</b> quitas uno.
      Para que quede en coordenadas de la obra, deja junto a cada video su archivo <b>.SRT</b> con el mismo nombre (en DJI Fly: Ajustes → Cámara → <i>Subtítulos de video</i>). No hay que elegirlo: la app lo busca sola y abajo del video te dice si lo encontró. Sin él, el modelo sale con escala aproximada.
      Recomendado: vuelo lento, órbita o pasadas alrededor de la estructura, sin cambios bruscos de zoom.</div></div>
      <div class="seccion"><button class="btn envuelve" style="width:100%" data-abrir>Abrir resultados de un procesamiento ODM existente…</button>
      <div class="ayuda" style="margin-top:10px">Vuelo recomendado: fotos cenitales (cámara a −90°), traslape ≥ 70 % frontal y ≥ 60 % lateral, altura constante.
      Con el motor <b>LMap</b> no hace falta instalar nada. ODM es opcional (gratuito) si además quieres DSM/DTM y nube densa desde fotos.
      Al terminar, la ortofoto entra sola a la obra.</div></div></div>`);
    c.appendChild(s);
    const val = () => { const r = {}; $$('[data-c]', s).forEach(i => r[i.dataset.c] = i.type === 'checkbox' ? i.checked : i.value); return r; };
    const guardar = () => { const r = val(); delete r.token; guardarPref('orto22', r); const m = r.motor; $$('[data-m]', s).forEach(e => e.hidden = e.dataset.m !== m); $$('[data-sololodm]', s).forEach(e => e.hidden = m === 'lmap'); };
    $$('[data-c]', s).forEach(i => i.onchange = guardar);
    get('/api/odm/config').then(cfg => {
      $('[data-c=calidad]', s).innerHTML = sel(cfg.calidades.map(q => [q, q]), o.calidad || cfg.calidades[1]);
      if (!$('[data-c=odm_dir]', s).value && cfg.odm_nativo) $('[data-c=odm_dir]', s).value = cfg.odm_nativo;
      $('[data-estado]', s).innerHTML = `${cfg.odm_nativo ? '✔ ODM encontrado en este PC' : 'ODM nativo no detectado'} · ${cfg.docker ? '✔ Docker activo' : 'Docker no disponible'}`;
      guardar();
    }).catch(() => { });
    guardar();
    // fotos quitadas a mano: se guardan por carpeta
    const exclTodas = leerPref('fotos_excl', {});
    let fotosLista = [];
    const excl = () => new Set(exclTodas[$('[data-c=carpeta]', s).value.trim()] || []);
    const pintarFotos = () => {
      const ex = excl(), usadas = fotosLista.filter(f => !ex.has(f.nombre));
      const n = usadas.length, g = usadas.filter(f => f.gps).length;
      $('[data-info]', s).innerHTML = `<b>${n}</b> fotos${ex.size ? ` <span class="tenue">(${ex.size} quitadas)</span>` : ''} · <b>${g}</b> con GPS ${g < n ? '<span style="color:var(--acento2)">⚠ las fotos sin GPS pueden no alinearse</span>' : '✔'}`;
      const det = $('[data-fdet]', s); det.hidden = !fotosLista.length;
      $('summary', det).textContent = `Ver / quitar fotos (${fotosLista.length})`;
      const btn = 'border:0;background:none;cursor:pointer;font-size:14px;line-height:1;padding:0 6px 0 0';
      $('[data-flista]', s).innerHTML = fotosLista.map((f, i) => ex.has(f.nombre)
        ? `<div style="margin:1px 0"><button type="button" data-fq="${i}" title="Volver a usar esta foto" style="${btn};color:var(--acento2)">↺</button><s class="tenue">${esc(f.nombre)}</s></div>`
        : `<div style="margin:1px 0"><button type="button" data-fq="${i}" title="Quitar esta foto" style="${btn};color:#e5484d">✕</button>${esc(f.nombre)}${f.gps ? '' : ' <span class="tenue">· sin GPS</span>'}</div>`).join('')
        + (ex.size ? `<div style="margin-top:4px"><a href="#" data-fq="todas" class="tenue">Volver a usar todas</a></div>` : '');
      $$('[data-fq]', s).forEach(b => b.onclick = ev => {
        ev.preventDefault(); const c = $('[data-c=carpeta]', s).value.trim(); const e2 = excl(); const k = b.dataset.fq;
        if (k === 'todas') e2.clear(); else { const nm = fotosLista[+k].nombre; e2.has(nm) ? e2.delete(nm) : e2.add(nm); }
        if (e2.size) exclTodas[c] = [...e2]; else delete exclTodas[c];
        guardarPref('fotos_excl', exclTodas); pintarFotos();
      });
      E.fotos = usadas.filter(f => f.xy).map(f => f.xy); pintarVectores();
    };
    const infoFotos = async (carp) => {
      $('[data-info]', s).innerHTML = '<span class="tenue">Leyendo GPS de las fotos…</span>';
      try {
        const r = await post('/api/odm/fotos', { carpeta: carp });
        fotosLista = r.lista || [];
        if (!$('[data-c=nombre]', s).value) $('[data-c=nombre]', s).value = r.nombre;
        pintarFotos();
        if (E.fotos.length) { cambiarVista('mapa'); mapa.irA(E.fotos); }
        guardar();
      } catch (e) { $('[data-info]', s).textContent = e.message; }
    };
    $('[data-elegir]', s).onclick = async () => { const r = await explorar({ titulo: 'Carpeta con las fotos del dron', tipo: 'carpeta', clave: 'fotos' }); if (r) { $('[data-c=carpeta]', s).value = r; infoFotos(r); } };
    $('[data-gcp]', s).onclick = async () => { const r = await explorar({ titulo: 'Archivo de puntos de control (formato ODM)', tipo: 'gcp' }); if (r) { $('[data-c=gcp]', s).value = r; guardar(); } };
    $('[data-odm]', s).onclick = async () => { const r = await explorar({ titulo: 'Carpeta de instalación de ODM (contiene run.bat)', tipo: 'carpeta', clave: 'odm' }); if (r) { $('[data-c=odm_dir]', s).value = r; guardar(); } };
    if (o.carpeta && E.fotos === null) infoFotos(o.carpeta);
    $('[data-go]', s).onclick = () => {
      const r = val(); if (!r.carpeta) return aviso('Elige la carpeta de fotos', 'error');
      r.excluir = [...excl()];
      lanzar(post('/api/odm/procesar', r), (res) => {
        E.ortoId = res?.orto || ultimo(E.estado.ortos)?.id; $('#selOrto').value = E.ortoId; mapa.ortofoto(orto());
        if (res?.orto) { const oo = orto(); if (oo) mapa.encuadrar([oo.extent[0], oo.extent[2], oo.extent[1], oo.extent[3]]);
          aviso(`Ortofoto lista (${esc(res.motor || 'LMap')}): ${res.unidas} de ${res.fotos} fotos · ${num(res.gsd_cm, 1)} cm/px${res.error_gps_m ? ` · ajuste GPS ${num(res.error_gps_m, 2)} m` : ''}${res.vuelo ? ' · modelo 3D en color agregado como vuelo (míralo en la vista 3D)' : ''}`, 'ok', 14000); }
      });
    };
    const listaV = () => $('[data-v=video]', s).value.split('|').map(x => x.trim()).filter(Boolean);
    const revisarV = async () => {
      const cont = $('[data-vlista]', s); const vs = listaV(); if (!vs.length) { cont.innerHTML = ''; return; }
      try {
        const r = await post('/api/video3d/revisar', { videos: vs });
        const x = i => `<button type="button" data-quitarv="${i}" title="Quitar este video" style="border:0;background:none;color:#e5484d;cursor:pointer;font-size:15px;line-height:1;padding:0 6px 0 0">✕</button>`;
        cont.innerHTML = r.videos.map((v, i) => `<div style="display:flex;align-items:baseline;gap:2px;margin:2px 0">${x(i)}<span>${v.existe ? (v.srt ? `✅ ${esc(v.nombre)} <span class="tenue">· GPS: ${esc(v.srt)}</span>` : `⚠️ ${esc(v.nombre)} <span class="tenue">· sin .SRT al lado (queda sin coordenadas)</span>`) : `❌ ${esc(v.nombre)} <span class="tenue">· no se encuentra</span>`}</span></div>`).join('')
          + (r.videos.length > 1 ? `<div style="margin-top:4px"><a href="#" data-quitarv="todos" class="tenue">Quitar todos</a></div>` : '');
        cont.querySelectorAll('[data-quitarv]').forEach(b => b.onclick = ev => {
          ev.preventDefault(); const k = b.dataset.quitarv;
          const resto = k === 'todos' ? [] : listaV().filter((_, j) => j !== +k);
          ponerV(resto);
        });
      } catch (e) { cont.innerHTML = ''; }
    };
    const ponerV = lista => { const v = lista.join(' | '); $('[data-v=video]', s).value = v; guardarPref('video3d', { video: v }); revisarV(); };
    revisarV();
    $('[data-v=video]', s).onchange = () => { guardarPref('video3d', { video: $('[data-v=video]', s).value.trim() }); revisarV(); };
    $('[data-elegirv]', s).onclick = async () => {
      const r = await explorar({ titulo: 'Videos del dron (puedes marcar varios)', tipo: 'video', clave: 'video', multiple: true });
      if (r && r.length) { const ya = listaV(); ponerV(ya.concat(r.filter(x => !ya.includes(x)))); }
    };
    $('[data-go3d]', s).onclick = () => {
      const videos = listaV(); if (!videos.length) return aviso('Elige el video', 'error');
      guardarPref('video3d', { video: videos.join(' | ') });
      lanzar(post('/api/video3d/procesar', { videos, nivel: Number($('[data-v=nivel]', s).value) }), (res) => {
        if (!res) return;
        E.vueloId = res.vuelo; guardarPref('vuelo', res.vuelo); sincronizar();
        const geo = res.georreferenciado ? (res.videos > 1 ? ` · georreferenciado (${res.videos_con_srt} de ${res.videos} videos con GPS)` : ' · georreferenciado con el GPS del video') : ' · sin georreferencia (falta el .SRT)';
        aviso(`Modelo 3D listo${res.videos > 1 ? ` (${res.videos} videos)` : ''}: ${num(res.puntos, 0)} puntos · ${res.ubicados} de ${res.cuadros} cuadros${geo}`, 'ok', 14000);
        cambiarVista('3d');
      });
    };
    $('[data-abrir]', s).onclick = async () => {
      const r = await explorar({ titulo: 'Carpeta del procesamiento ODM (contiene odm_orthophoto)', tipo: 'carpeta', clave: 'odmres' });
      if (r) lanzar(post('/api/odm/abrir', { carpeta: r, cargar_nube: $('[data-c=cargar_nube]', s).checked }), () => { E.ortoId = ultimo(E.estado.ortos)?.id; mapa.ortofoto(orto()); });
    };
    const t = E.trabajos.find(t => t.tipo === 'odm' && ['en cola', 'corriendo'].includes(t.estado));
    if (t) {
      $('[data-prog]', s).innerHTML = `<div class="fila esp"><b>${esc(t.titulo)}</b><span>${Math.round(t.progreso * 100)}%${t.transcurrido != null ? ` · ${tiempoTrab(t)}` : ''}</span></div><div class="prog"><div style="width:${t.progreso * 100}%"></div></div>
        <div class="fila esp chico tenue"><span>${esc(t.mensaje)}</span><span><button class="btn chico" data-l>Registro</button> <button class="btn chico peligro" data-x>Detener</button></span></div>`;
      $('[data-l]', s).onclick = () => verLog(t.id);
      $('[data-x]', s).onclick = () => post(`/api/trabajos/${t.id}/cancelar`).then(() => sondearTrabajos(true));
      clearTimeout(E._tOdm); E._tOdm = setTimeout(() => { if (E.panel === 'orto') verPanel('orto', true); }, 2000);
    }
  },

  // ------------------------------------------------------------ INFORME
  informe(c) {
    c.appendChild(h(`<div class="seccion"><h3>Informe</h3><div class="ayuda">El PDF incluye un plano (ortofoto o sombreado del vuelo activo) con medidas, volúmenes y etiquetas, y las tablas de todos los resultados.</div>
      <div class="fila" style="margin-top:10px"><button class="btn prim crece" data-pdf>Informe PDF</button><button class="btn" data-csv>Excel (CSV)</button></div></div>`));
    $('[data-pdf]', c).onclick = () => { aviso('Generando informe…'); descargar(`/api/exportar/informe?vuelo=${E.vueloId || ''}&orto=${E.ortoId || ''}`); };
    $('[data-csv]', c).onclick = () => descargar('/api/exportar/csv');
    listaResultados(c, null, 'Todos los resultados');
  },
};

function listaResultados(c, tipos, titulo) {
  const l = E.estado.resultados.filter(r => !tipos || tipos.includes(r.tipo)).slice().reverse();
  const s = h(`<div class="seccion"><h3>${titulo} (${l.length})</h3><div class="lista"></div></div>`);
  if (!l.length) $('.lista', s).appendChild(h('<div class="tenue chico">Nada todavía.</div>'));
  const nomV = (id) => E.estado.vuelos.find(v => v.id === id)?.nombre;
  for (const r of l.slice(0, 60)) {
    const el = h(`<div class="item"><div class="tit"><span class="crece">${esc(r.titulo)}</span></div>
      <div class="chico tenue">${esc(r.fecha.replace('T', ' '))}${r.vuelo && nomV(r.vuelo) ? ' · ' + esc(nomV(r.vuelo)) : ''}</div>
      <details style="margin-top:6px"><summary class="chico tenue" style="cursor:pointer">Detalle</summary>${tablaDatos(r.datos)}</details>
      <div class="acc">${r.geometria ? '<button class="btn chico" data-z>Ver</button>' : ''}${r.tipo === 'perfil' ? '<button class="btn chico" data-p>Abrir perfil</button>' : ''}
      ${r.tipo === 'comparacion' ? '<button class="btn chico" data-d>Ver mapa</button>' : ''}<button class="btn chico" data-r>Renombrar</button><button class="btn chico peligro" data-x>Borrar</button></div></div>`);
    $('[data-z]', el)?.addEventListener('click', () => { cambiarVista('mapa'); mapa.irA(r.geometria); });
    $('[data-p]', el)?.addEventListener('click', async () => { try { mostrarPerfil(await get(`/api/resultados/${r.id}/perfil`), nomV(r.vuelo) || ''); } catch (e) { fallo(e); } });
    $('[data-d]', el)?.addEventListener('click', () => { E.difId = r.diferencia; E.modelo = 'diferencia'; $('#selModelo').value = 'diferencia'; cambiarVista('mapa'); actualizarModelo(); });
    $('[data-r]', el).onclick = async () => { const n = await preguntar('Renombrar', 'Título:', r.titulo); if (n) patch(`/api/resultados/${r.id}`, { titulo: n }).then(refrescar).catch(fallo); };
    $('[data-x]', el).onclick = () => del(`/api/resultados/${r.id}`).then(refrescar).catch(fallo);
    $('.lista', s).appendChild(el);
  }
  c.appendChild(s);
}

async function elegirOrto(titulo, texto) {
  const st = E.estado;
  const r = await modal({ titulo, ancho: 480, cuerpo: `<div class="ayuda" style="margin-bottom:10px">${texto}</div>
    <select data-o style="width:100%">${st.ortos.map(o => `<option value="${o.id}"${o.id === E.ortoId ? ' selected' : ''}>${esc(o.fecha || '')} · ${esc(o.nombre)}</option>`).join('')}</select>`,
    botones: [{ texto: 'Cancelar' }, { texto: 'Aceptar', clase: 'prim', valor: (c) => $('[data-o]', c).value }] });
  return r && r !== 'Cancelar' ? r : null;
}

async function colorearVuelo(v) {
  const o = await elegirOrto(`Colorear «${v.nombre}»`, 'Cada punto de la nube toma el color de la ortofoto en su posición. Ideal para terreno, losas y techos; las caras verticales (pilas, muros) toman el color de lo que se ve desde arriba. Lo ves en 3D con «Color real».');
  if (!o) return;
  lanzar(post(`/api/vuelos/${v.id}/colorear`, { orto: o }), (r) => { aviso(`Nube coloreada: ${Math.round(r.cubiertos * 100)} % de los puntos dentro de la ortofoto.`, 'ok'); E.clave3d = null; if (E.vista === '3d') { $('#col3d').value = 'rgb'; cargar3D(true); } });
}

let tGruas = null;
async function guardarGruas() {
  try {
    E.estado.gruas = await put('/api/gruas', E.estado.gruas);
    pintarVectores();
  } catch (e) { fallo(e); }
}

iniciar();



async function guardarVistaMapa() {
  if (E.vista !== 'mapa') cambiarVista('mapa');
  aviso('Generando imagen de la vista…');
  const url = await mapa.imagen();
  if (!url) { fallo(new Error('No se pudo capturar el mapa (fondo sin permiso de copia). Cambia el fondo a "Sin fondo" o "Calles" y reintenta.')); return; }
  const fecha = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '');
  const nombre = `LMap_vista_${fecha}`;
  const bajar = (href, n) => { const a = document.createElement('a'); a.href = href; a.download = n; document.body.appendChild(a); a.click(); a.remove(); };
  bajar(url, nombre + '.png');
  // archivo de georreferencia (.pgw) en el sistema de la obra, para abrir la imagen en CaTop/AutoCAD/QGIS
  const v = mapa.mapa.getView(), s = mapa.mapa.getSize(), e = v.calculateExtent(s);
  const im = new Image(); im.src = url; await im.decode();
  const px = (e[2] - e[0]) / im.width, py = (e[3] - e[1]) / im.height;
  const pgw = [px, 0, 0, -py, e[0] + px / 2, e[3] - py / 2].map(x => x.toFixed(6)).join('\r\n') + '\r\n';
  setTimeout(() => bajar(URL.createObjectURL(new Blob([pgw], { type: 'text/plain' })), nombre + '.pgw'), 400);
  aviso('Imagen guardada (PNG + PGW en el sistema de la obra).');
}

async function exportarOrto(o) {
  const st = E.estado;
  const f = await modal({ titulo: `Exportar «${o.nombre}»`, ancho: 480, cuerpo: `<div class="ayuda" style="margin-bottom:10px">Resolución completa, en el sistema de la obra (${esc(st.crs?.nombre || '')}${st.crs?.epsg ? ' · EPSG:' + st.crs.epsg : ''}). Incluye archivo de georreferencia (.tfw/.jgw) y proyección (.prj) para CaTop, AutoCAD, Civil 3D, QGIS o ArcGIS.</div>
    <select data-f style="width:100%"><option value="tif">GeoTIFF + TFW + PRJ (recomendado)</option><option value="jpg">JPG + JGW + PRJ (más liviano)</option><option value="kmz">KMZ (Google Earth, CaTop, celular)</option></select>
    <div class="chico tenue" style="margin-top:8px">El KMZ va en coordenadas geográficas WGS84, como lo exige el formato.</div>`,
    botones: [{ texto: 'Cancelar' }, { texto: 'Exportar', clase: 'prim', valor: (c) => $('[data-f]', c).value }] });
  if (f && f !== 'Cancelar') { aviso('Preparando archivo… (puede tardar en ortofotos grandes)'); descargar(`/api/exportar/orto/${o.id}?formato=${f}`); }
}
