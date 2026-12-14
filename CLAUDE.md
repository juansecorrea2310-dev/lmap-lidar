# LMap LiDAR — instrucciones para continuar el proyecto

Este documento es para el asistente (Claude) que siga trabajando en esta app. Léelo completo antes de tocar el código.

## Qué es

**LMap LiDAR** es una app de escritorio para Windows que procesa los vuelos de dron de obras de construcción: nubes **LiDAR (LAS/LAZ)**, **ortofotos** hechas desde fotos o video del dron (motor propio, sin licencias ni programas externos), modelos de elevación, volúmenes, avance entre vuelos, giro de grúas y entregables para **Civil 3D**.

- **Usuaria:** escribe en español, a veces en mayúsculas. Trabaja en obras de Medellín (Colombia), por ejemplo el **Puente El Chivo**. Responde siempre en español, sin tecnicismos innecesarios.
- **Sistema de coordenadas de trabajo:** **CTM12 = MAGNA-SIRGAS Origen Nacional, EPSG:9377**. Las ortofotos se cargan en la app **CaTop** y los entregables van a **Civil 3D**.
- **Dron:** **DJI Neo 2**, de cámara 4000×3000 y modelo FC9470. Hace fotos cenitales con GPS y video. **No tiene SDK ni misiones por waypoints**, así que se vuela a mano. La calibración real que dio COLMAP es una focal de ≈1907 px a 4000 px de ancho, unos 19 mm equivalentes. La etiqueta EXIF dice 16 mm y no es exacta.
- **Principio del producto:** **nada que dependa de programas externos ni de licencias**. Esa es la razón de ser de la app. ODM y Docker quedaron solo como opción secundaria.

## Arquitectura

```
LMap_LiDAR.py            lanzador: motor FastAPI/uvicorn en un hilo + ventana pywebview (EdgeWebView2);
                         si no hay ventana, abre el navegador. Argumentos: --red --puerto --navegador --sin-ventana
obralidar/
  servidor/api.py        todos los endpoints /api/... (FastAPI). Trabajos largos con gestor.lanzar(...)
  servidor/proyecto.py   obra = carpeta con proyecto.json + caché (vuelos, ortos COG, resultados)
  servidor/trabajos.py   trabajos en segundo plano (progreso, registro, cancelar)
  servidor/render.py     COG, teselas, capas de colores
  nube.py                leer LAS/LAZ por bloques (también VARIAS partes como un vuelo: rutas unidas con "|"),
                         DSM/DTM, filtro de terreno PMF, ruido, LAS clasificada
  raster.py              clase Rejilla (rejillas georreferenciadas)
  analisis.py            volúmenes, perfiles, comparación, grúas
  fotogrametria.py       MOTOR DE ORTOFOTO 3D: pycolmap (SIFT, emparejado espacial, mapeo incremental, ajuste
                         al GPS) → nube densa (densa.py) → DSM → ortomosaico (selección dura: 1 foto por píxel)
  densa.py               nube densa con cv2.StereoSGBM sobre pares rectificados
  fotos_orto.py          motor plano (respaldo si falla el 3D) y lectura de EXIF/XMP de DJI (leer_foto)
  modelo3d.py            VIDEO: cuadros nítidos → reconstrucción → nube densa en color; lee el .SRT de DJI.
                         También cuadros_para_orto() para la ortofoto desde video (ver Pendientes)
  civil.py               polilíneas 3D, DXF R12 por capas, puntos PNEZD, superficie LandXML con líneas de quiebre
  colorear.py            colorear nube con ortofoto
  actualizador.py        actualizaciones: origen = carpeta (local, red, OneDrive) o URL https con version.json + zip
  reporte.py             informe PDF y CSV
  ortofoto_odm.py        ODM opcional (nativo, Docker, NodeODM)
  web/                   interfaz: index.html, app.js (paneles), mapa.js (OpenLayers), tres.js (three.js),
                         util.js (modal, explorador de archivos, íconos), estilos.css, vendor/ (librerías locales)
pruebas/                 scripts de prueba: API e interfaz con Playwright (ver Cómo probar)
```

**Datos del usuario** (no van en el repo): `%USERPROFILE%\LMap_LiDAR\` (obras, `config.json`, `lmap.log`, `respaldos\`).
**Instalación en el PC de la usuaria:** `C:\Users\LUISA\Documents\LP LiDAR\` (la carpeta conserva el nombre viejo), con `.venv` de Python 3.12.10.
**Carpeta de actualizaciones actual:** `C:\Users\LUISA\Documents\LMap LiDAR Actualizaciones\`.
**Versión actual:** ver `obralidar/VERSION`. La 2.5.0 es la última publicada.

## Cómo correr en desarrollo

```bash
pip install -r requirements.txt   # + pywebview en Windows
python LMap_LiDAR.py --sin-ventana --puerto 8799     # y abrir http://127.0.0.1:8799
OBRALIDAR_PROYECTOS=/tmp/obras python LMap_LiDAR.py --sin-ventana   # obras en otra carpeta
```

## Cómo probar ANTES de publicar (obligatorio)

En la 2.3.0 se publicó un `app.js` con un bloque duplicado: la pantalla quedó congelada y la usuaria vio su app "vacía".
Desde entonces la regla es: **ninguna versión sale sin abrir la interfaz en un navegador sin ventana**.

1. `node --input-type=module -e "import('./obralidar/web/app.js')"` no debe dar SyntaxError. `node --check` NO basta, porque no revisa módulos.
2. Arranca el motor y corre un script de Playwright (`pruebas/prueba_interfaz_*.py`). No debe aparecer ningún `PAGEERROR`. Revisa que carguen las obras, que abran los paneles y que funcione el flujo que cambiaste.
3. Para el motor de fotos o video, procesa datos reales y **mira la imagen resultante**. No te fíes solo de los números.

## Publicar una versión

```python
from obralidar import actualizador as a
a.publicar("<carpeta destino>", "notas en español")   # crea LMap_LiDAR_<v>.zip + version.json (sha256)
```
Sube primero `obralidar/VERSION`. Cada PC instala desde **Ajustes → Actualizaciones**: respalda la versión anterior, reemplaza los archivos sin tocar `.venv`, instala con pip si cambió `requirements.txt` y reinicia.

## Tarea inmediata: montarlo en GitHub

1. Crea un repositorio **privado** (por ejemplo `lmap-lidar`) y sube este código con un `.gitignore` que excluya `.venv/`, `__pycache__/`, `demo/` y archivos de datos (`*.laz`, `*.las`, `*.tif`, `*.jpg` fuera de `web/`).
2. **Actualizaciones por GitHub Releases.** Por cada versión, crea un release con el tag `v<versión>` y adjunta `LMap_LiDAR_<v>.zip` y `version.json`. El actualizador lee `origen + "/version.json"` y `origen + "/" + archivo`. Con el origen `https://github.com/<dueño>/<repo>/releases/latest/download` funciona, porque urllib sigue la redirección.
   - **Ojo, repo privado:** los adjuntos de un release privado NO se descargan sin autenticación. Tienes dos opciones:
     (a) Agregar a `actualizador.py` un campo `token` en `config.json`, para usar la API de GitHub con la cabecera `Authorization: Bearer <token>` y `Accept: application/octet-stream`. El token debe ser de solo lectura y por repo.
     (b) Usar un segundo repo público solo con los zips. Ten en cuenta que el zip trae el código Python, así que no lo oculta.
   - Recomendado: (a).
3. Después, en cada PC: **Ajustes → Actualizaciones → Origen** con esa URL y marcar "Buscar al abrir".
4. Opcional: un GitHub Action que, al crear un tag `v*`, ejecute `publicar()` y adjunte los archivos al release.

## Pendientes (en orden)

1. **Ortofoto desde video.** Hay que terminarla: ya existe `modelo3d.cuadros_para_orto(video, carpeta)`. Saca cuadros nítidos cada ~20 % de la altura recorrida, con GPS del `.SRT` en EXIF y un comentario JPEG con `drone-dji:RelativeAltitude` y `GimbalPitchDegree=-90`, que `leer_foto` ya entiende. Falta:
   - Un endpoint (por ejemplo `/api/video/orto`) que extraiga los cuadros a una carpeta temporal y llame la misma lógica de `_orto_lmap` en `api.py`. Conviene refactorizar `_orto_lmap` para aceptar una función "preparar".
   - Una opción en la interfaz, en el panel Ortofoto: "o desde un video".
   - Probarla con `pruebas/hacer_video_prueba.py`, que arma un MP4 + `.SRT` a partir de fotos.
   - Sin `.SRT` no hay ortofoto; hay que avisarlo claramente.
2. **Planificador de vuelo para varios drones.** La usuaria lo pidió.
   - Dibujar el área en el mapa, elegir el dron, la altura o el GSD y los traslapes (80/70 %). Calcular líneas en zigzag, separación, velocidad (límite por intervalo de foto y por desenfoque con la obturación), intervalo, número de fotos, tiempo y baterías.
   - Si la obra ya tiene DSM, avisar del relieve: GSD en el punto más alto y el más bajo, y nunca más de 120 m sobre el terreno (límite de la Aerocivil).
   - Exportar KML con el área y las líneas, para verlas en el celular o importar el área en DJI Pilot 2 o apps de mapeo.
   - Modelos: Neo 2 (manual, f35≈19, 4000×3000), Mini 3/3 Pro/4 Pro (24 mm, 4032×3024), Air 3, Mavic 3/3 Enterprise (obturador mecánico), Phantom 4 RTK, M350+P1 y "Personalizado". **Verifica las especificaciones en las fichas de DJI antes de fijarlas.**
   - Para el Neo 2 el vuelo es manual: el plan es una guía. Consejo de vuelo: 90–110 m sobre el despegue, una pasada sobre el eje de las estructuras altas, cielo nublado y grúas quietas.
3. **Escalones en bordes de estructuras altas** de la ortofoto, como el borde del tablero del puente, unos 27 m sobre la quebrada. Ya se intentó:
   - Superficie con detalle real del tablero: salieron astillas.
   - Prueba de oclusión: no cambió nada.
   
   Lo correcto sería un **seamline optimization**: que las costuras entre fotos eviten cruzar bordes de estructura, por ejemplo con un costo de diferencia entre fotos más un corte de grafo. Hoy queda la versión "suave", que a la usuaria le parece de muy buena calidad.
   - **Errores encontrados al intentarlo** (corregirlos si se reactiva la superficie de detalle):
     - `uniform_filter` en float32 con cotas de ~2000 m pierde precisión; hay que restar la mediana y usar float64.
     - Los NaN rompen los filtros acumulativos.
4. **Archivos crudos DJI L1/L2** (.LDR/.IMU/.RTK…): no se pueden procesar, porque el formato es cerrado. Se recomienda pedir el LAS o usar DJI Terra.

## Cosas que ya funcionan (no romperlas)

- **LAS/LAZ:**
  - Import uno o varios (unir en un solo vuelo o separados).
  - DSM/DTM y terreno.
  - Medidas, volúmenes, perfiles, avance y grúas.
  - 3D, curvas DXF, LAS clasificada y coloreada.
- **Ortofoto desde fotos** (`fotogrametria.py`):
  - Probada con 50 fotos reales: 50/50 ubicadas, error GPS de 0,8 m, ~3 min.
  - **No cambies la selección dura de una foto por píxel ni la superficie suave** sin comparar visualmente antes y después.
- **Exportar ortofoto:** GeoTIFF+TFW+PRJ, JPG+JGW+PRJ (en CTM12, para CaTop) y KMZ en WGS84 por teselas.
- **Modelo 3D desde video:** con `.SRT` queda georreferenciado. Usa emparejado secuencial más emparejado por GPS.
- **Civil 3D:** polilíneas 3D (tecla L, cota desde DTM, DSM, punto alto o punto bajo), DXF, PNEZD y LandXML.
- **Mapa:** guardar imagen (PNG + PGW) y exportar.
- **Barra de tareas:** ícono propio (AppUserModelID + WM_SETICON).
- **Actualizaciones:** el reinicio espera a que la versión anterior libere el puerto.

## Estilo de trabajo con la usuaria

- **Respuestas cortas, en español y concretas.** Ella prueba en su PC y manda capturas.
- **No digas que algo está listo sin haberlo probado.** Si algo no se pudo mejorar, dilo claro, sin rodeos.
- Antes de publicar, prueba siempre la interfaz (ver arriba).

## Repositorio y actualizaciones (desde 2026-12-14)

- Código en GitHub (público): https://github.com/juansecorrea2310-dev/lmap-lidar (rama `main`).
- Las actualizaciones NO usan GitHub Releases: el zip y `version.json` de cada versión van en la carpeta
  `actualizaciones/` del repo. Origen para **Ajustes → Actualizaciones**:
  `https://raw.githubusercontent.com/juansecorrea2310-dev/lmap-lidar/main/actualizaciones`
- Para publicar una versión: probar (ver arriba), subir `obralidar/VERSION`, correr
  `actualizador.publicar("<repo>/actualizaciones", "notas")` desde una copia limpia (sin `.git` ni `actualizaciones/`),
  y hacer commit + push. Se puede borrar el zip de la versión anterior.
