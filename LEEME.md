# LMap LiDAR 2.0

Plataforma para procesar los vuelos de dron de las obras: **nubes LiDAR (LAS/LAZ), ortofotos, modelos de elevación, volúmenes, avance entre vuelos y giro de grúas**. También **genera ortofotos a partir de las fotos del dron**.

## Arquitectura

```
┌─────────────── PC de la obra / oficina ───────────────┐
│  MOTOR (Python)                                       │
│   · lee LAS/LAZ por bloques, DSM/DTM, filtro terreno  │      Navegador / ventana
│   · volúmenes, perfiles, comparación, grúas           │ ◄──►  Interfaz web moderna
│   · ortofotos → COG con pirámides → teselas           │ /api  · mapa (OpenLayers) con satelital
│   · OpenDroneMap (nativo, Docker o servidor remoto)   │       · 3D (three.js)
│   · trabajos en segundo plano con progreso            │       · perfiles, paneles, informes
│  OBRAS en disco: proyecto.json + caché                │
└───────────────────────────────────────────────────────┘          ▲ otros PCs de la red (modo red)
```

- **Motor y interfaz separados.** El motor en Python hace todo el cálculo. La interfaz es una aplicación web que se abre en su propia ventana o en el navegador, y también desde otros PCs de la red.
- **Obras con caché.** Cada obra es una carpeta: `Documentos de usuario\LMap_LiDAR\Proyectos\<obra>`. Guarda los vuelos con fecha, las ortofotos, las grúas y los resultados. Al importar un LAZ, los modelos y la muestra 3D quedan en caché, así que reabrir la obra tarda menos de un segundo y no vuelve a leer los archivos originales.
- **Ortofotos como Cloud Optimized GeoTIFF.** Al importar una ortofoto se convierte una sola vez a COG con pirámides, en el sistema de coordenadas de la obra. Después el mapa pide teselas de 256 px a la resolución justa, así que una ortofoto de varios GB se mueve con fluidez.
- **Trabajos en segundo plano.** Importar, calcular el terreno, comparar, analizar grúas y procesar con ODM corren aparte, con barra de progreso, registro y botón para detener. La interfaz nunca se congela.

## Instalación (Windows, una sola vez)

1. Instala **Python 3.12** desde python.org. En el instalador marca **"Add python.exe to PATH"**.
2. Descomprime esta carpeta, por ejemplo en `C:\LMap LiDAR`.
3. Ejecuta **`INSTALAR (primera vez).bat`**. Descarga las librerías y crea el acceso directo **LMap LiDAR** en el escritorio.

## Uso

- **`ABRIR LMap LiDAR`** (o el acceso directo): abre la app en su propia ventana.
- **`ABRIR en red (oficina)`**: deja el motor disponible para toda la oficina. La ventana muestra la dirección, por ejemplo `http://192.168.1.20:8765`, que se abre desde cualquier PC o tablet de la red. Si Windows pregunta por el firewall, permite el acceso en redes privadas. Todos trabajan sobre la misma obra abierta.
- **`Crear datos de prueba`**: genera una carpeta `demo` con dos vuelos LiDAR de fechas distintas y una ortofoto de una obra ficticia, para practicar.

### Flujo típico

1. **Inicio → Nueva obra.** Elige el sistema de coordenadas; por defecto MAGNA-SIRGAS Origen Nacional, EPSG 9377.
2. **Datos → ＋ Nube LiDAR.** Elige el LAS/LAZ de DJI Terra. Se calculan solos el DSM, el DTM y la altura de los objetos.
3. **Datos → ＋ Ortofoto**, o **Ortofoto → Generar** desde las fotos del dron.
4. Trabaja en el mapa:

| Sección | Qué hace |
|---|---|
| **Medir** | Distancia (horizontal, inclinada y desnivel), área, perfil con la nube de puntos, cota en un punto. |
| **Volumen** | Polígono con corte y relleno contra: plano ajustado al borde (acopios), cota mínima, una cota fija u otro vuelo. |
| **Avance** | Diferencia entre dos vuelos: mapa azul/rojo con m³ que subieron y bajaron. |
| **Grúas** | Colocas las grúas en el mapa y las arrastras. Barre pluma y contrapluma cada 1° y muestra el giro libre, los metros extra para 360° o para un giro concreto, y qué la obstruye. Se ve en planta y en 3D. Importa y exporta CSV. |
| **Terreno** | Ajusta el filtro de terreno. Exporta DSM, DTM y nDSM en GeoTIFF, curvas de nivel en DXF (capas CURVAS y CURVAS_MAESTRAS) y la nube clasificada en LAZ con la altura sobre el terreno. |
| **Ortofoto** | Genera ortofoto, DSM, DTM y nube densa con OpenDroneMap. |
| **Informe** | PDF con el plano (ortofoto, medidas y grúas) y las tablas. También CSV para Excel. |

Capas del mapa:
- **Fondo**: satelital (requiere internet), calles o ninguno.
- **Ortofoto**: cualquiera de las importadas.
- **Modelo**: cota del DSM o del DTM, altura de objetos, pendiente o diferencia entre vuelos, con leyenda y opacidad ajustable.

Vista **3D**:
- **Color**: real, cota, altura sobre el terreno, obstáculos de más de 4 m, clase o intensidad.
- **Superficie**: terreno con la ortofoto encima.
- **Grúas** con su anillo de giro.
- **Exagerar Z** para resaltar el relieve.
- **Doble clic** sobre un punto muestra sus coordenadas.

Atajos en el mapa:

| Tecla | Acción |
|---|---|
| D | Distancia |
| A | Área |
| P | Perfil |
| V | Volumen |
| G | Grúa |
| I | Consultar cota |
| Esc | Cancelar |
| Retroceso | Borrar el último punto |
| Doble clic | Terminar el trazo |

## Ortofotos desde las fotos (OpenDroneMap)

El motor de fotogrametría es **OpenDroneMap (ODM)**, libre y gratuito. Se instala una vez, de una de estas tres formas:

1. **ODM nativo en Windows** (recomendado): instalador en https://github.com/OpenDroneMap/ODM/releases. La app lo detecta o le indicas la carpeta donde está `run.bat`.
2. **Docker Desktop**, con GPU NVIDIA opcional.
3. **Otro PC o servidor** con NodeODM o WebODM: indicas la IP y el puerto (3000).

Calidades:
- **Rápida**: solo la ortofoto, a 5 cm/px.
- **Estándar**: ortofoto a 3 cm/px, DSM, DTM y nube.
- **Alta**: 2 cm/px.

Requisitos y consejos:
- **Traslape**: al menos 70 % frontal y 60 % lateral.
- **Fotos**: deben tener GPS. Al elegir la carpeta, la app muestra en el mapa dónde se tomó cada foto.
- **Puntos de control (opcional)**: archivo `gcp_list.txt` con el formato de ODM.
- **PC**: 16–32 GB de RAM o más. 300 fotos en calidad Estándar tardan entre 1 y 2 horas.

Las fotos no se duplican: si están en el mismo disco se enlazan. Para cargar un procesamiento que ya terminó (o uno hecho en WebODM), usa **"Abrir resultados de un procesamiento ODM existente"**.

## Notas técnicas

- **Rendimiento**: con dos núcleos, un LAZ de 10 millones de puntos se lee y se le calcula el terreno en unos 7 s, usando unos 600 MB de RAM.
- **Archivos grandes**: los modelos, volúmenes y grúas usan todos los puntos del archivo, porque se leen por bloques. Solo el 3D y los perfiles usan una muestra; el tamaño se elige en *Opciones de importación*.
- **Tamaño de celda**: 0,5 m sirve para obra. Usa 0,25 m para cables y postes finos, o 1 m para zonas muy grandes.
- **Suelo**: si DJI Terra ya clasificó el suelo (clase 2), se usa. Si no, se aplica un filtro morfológico ajustable. "Objeto más grande" debe superar la losa o el edificio más ancho.
- **Ruido**: se ignoran las clases 7 y 18, y se quitan los ecos aislados en el aire. Postes y pilas con puntos a varias alturas se conservan.
- **Coordenadas**: las ortofotos y los rásteres en otro sistema se reproyectan solos al de la obra. Un LAS sin sistema de coordenadas toma el de la obra.
- **Grúas**: la altura de pluma se mide desde la base del mástil hasta la parte inferior de la pluma. Si la cota base está vacía, se toma el terreno en el mástil. El azimut 0° es el norte y crece en sentido horario.
- **Datos y registro**: las obras se guardan en `%USERPROFILE%\LMap_LiDAR\Proyectos`. El registro de la app está en `%USERPROFILE%\LMap_LiDAR\lmap.log`.
- **Interfaz sin internet**: funciona igual; solo falta el fondo satelital.

## Estructura del código

```
LMap_LiDAR.py                  arranque (motor + ventana / navegador / modo red)
obralidar/nube.py             LAS/LAZ por bloques, DSM/DTM, filtro de terreno, LAZ clasificado
obralidar/raster.py           rejillas GeoTIFF y reproyección
obralidar/analisis.py         volúmenes, perfiles, comparación, grúas
obralidar/ortofoto_odm.py     OpenDroneMap (nativo / Docker / NodeODM)
obralidar/reporte.py          informe PDF y CSV
obralidar/servidor/api.py     API REST (FastAPI)
obralidar/servidor/proyecto.py  obras, caché y persistencia
obralidar/servidor/render.py  capas del mapa, COG y teselas, plano del informe
obralidar/servidor/trabajos.py  trabajos en segundo plano
obralidar/web/                interfaz (HTML/CSS/JS, OpenLayers, three.js, Chart.js locales)
pruebas/                      datos de prueba y prueba completa de la API
```
