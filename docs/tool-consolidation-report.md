# Consolidación de `domdown.tools`

## Cambios

- `dom_text_map` usa una normalización visible en orden DOM con espacios entre
  bloques y continuidad inline. Excluye `script`, `style`, `noscript`, `template`,
  SVG/canvas, iframes y objetos embebidos; deja las métricas estructurales bajo
  `include_metrics=True`, evita duplicar muestras cortas y toma contexto de
  búsqueda del contenedor que rodea la coincidencia.
- `discover` instrumenta `choose_root` y la selección nativa de subárboles. Ejecuta
  parse/prepare/metadata/clean, sin conversión Markdown; expone métricas/ranking
  nativos, decisiones, muestras y el selector ganador. Los diagnósticos almacenan
  un máximo configurable de candidatos y describen cuántas evaluaciones se
  omitieron. Los adaptadores pueden seleccionar contenido por rutas distintas y
  no siempre producen filas candidatas.
- `run`, `discover` y `batch_run` devuelven criterios portables (selectores y
  opciones) por defecto, con un resumen de replay separado. `include_full_criteria`
  opta por los metadatos exactos y sus node IDs; quitarlos no garantiza replay
  idéntico. `criteria_schema` genera y valida su ejemplo con la API nativa.
- `batch_run` tiene límite global `max_response_chars`. En modo compacto omite
  Markdown, trazas y metadata completos. En modo completo reduce en orden trazas,
  metadata y muestras Markdown, conserva hashes/longitudes y marca lo truncado;
  los modos procesan el mismo HTML con el mismo pipeline.
- `compare` conserva el nivel del encabezado y reporta cambios de nivel como una
  pareja baseline/candidate, sin repetirlos como pérdidas y altas independientes.
  Los bloques de texto dejan fuera Markdown de enlaces e imágenes, que se informa
  en sus secciones estructurales.
- `criteria_match` clasifica pares de selectores por coincidencia exacta,
  contención, independencia o ausencia de coincidencias. Su respuesta por defecto
  resume efectos del pipeline; `include_pipeline_trace=True` entrega la traza.
- `dom_query` da un selector reutilizable por coincidencia. `dom_tree` mantiene
  sus límites y exploración progresiva. No se modificó el pipeline de extracción.

## Evidencia y medidas

El experimento manual con los dos HTML G DATA usó `discover`, `dom_tree`,
`dom_query`, `dom_text_map`, `criteria_match`, `batch_run` y `compare`. Ambos
discovery eligieron `#main-content`; ese selector coincidió una vez en cada DOM.
El candidato portable `include=["#main-content"]`, con exclusiones para `nav`,
`.nm-search-overlay` y `.nm-page-section-content-right`, reprodujo exactamente
ACRStealer (19.889 caracteres). En KissLoader produjo 14.856 caracteres frente a
15.010 del baseline; `compare` señaló tres encabezados y dos enlaces presentes
solo en baseline. Esto evidencia una diferencia de plantilla y no determina qué
versión editorial es mejor.

Mediciones locales sobre `socket.dev` (HTML de 2.911 caracteres). Bytes son
serialización JSON compacta UTF-8. Los valores anteriores proceden de la
evaluación previa de `docs/tool-evaluation.md`; tiempos son observaciones puntuales
y no equivalen a tokens de un LLM.

| Tool/schema | Bytes anteriores → actuales | Respuesta anterior → actual | Tiempo anterior → actual |
| --- | ---: | ---: | ---: |
| `run` | 6.751 → 6.537 | 6.330 → 6.351 | 22,1 ms → 17,6 ms |
| `criteria_schema` | 232 → 222 | 8.974 → 9.049 | 0,03 ms → 0,9 ms |
| `dom_tree` | 757 → 699 | 18.371 → 17.527 | 1,75 ms → 4,35 ms* |
| `dom_query` | 699 → 640 | 3.909 → 3.907 | 1,37 ms → 2,69 ms* |
| `criteria_match` | 4.361 → 4.128 | 2.223 → 1.059 | 13,2 ms → 13,0 ms |
| `batch_run` | 6.941 → 6.600 | completo: 5.703 → 5.286; compacto: 1.694 → 1.254 | compacto: 17,4 ms → 17,6 ms |
| `compare` | 1.271 → 1.167 | 3.288 → 2.211 | 0,30 ms → 0,14 ms |
| `dom_text_map` | 1.460 → 1.476 | 8.792 → 5.222 | 4,07 ms → 2,09 ms |
| `discover` | 3.118 → 3.081 | 1.449 → 15.973 | 17,4 ms → 20,8 ms |

\* Una ejecución actual; las demás cifras actuales son medianas de tres
ejecuciones. `discover` incluye evidencia de candidatos nativos que antes no
estaba en la respuesta. En G DATA, dos documentos dieron 2.414 bytes compactos
frente a 23.492 completos; el completo quedó marcado truncado por el límite global
de 24.000 caracteres. Ambos modos conservaron los mismos hashes. El compacto
tomó 0,371 s y el completo 0,378 s en esta medición.

Los nueve esquemas disminuyen o permanecen casi iguales (con la excepción menor
de `dom_text_map`, +16 bytes y `criteria_match`, que incorpora una opción para
traza detallada). Las respuestas compactas de `criteria_match`, `batch_run`,
`compare` y `dom_text_map` bajaron en estas fixtures; `discover` crece porque
ahora incluye evidencia que faltaba. Las mediciones no afirman ahorro de tokens.

## Compatibilidad y limitaciones

Cambian los campos de salida `criteria` en `run`, `discover` y `batch_run`: ahora
son portables. Para datos de replay completos, pedir `include_full_criteria=True`
y usar el resultado con el mismo documento y versión. `criteria_match` deja de
incluir la traza completa por defecto; se puede pedir explícitamente. Se añaden
campos de dirección del nivel en headings y categorías de contención en overlaps.
Los límites pueden omitir filas completas en respuestas extensas; la respuesta
indica qué se omitió.

El parser de `compare` sigue cubriendo solo construcciones comunes de Markdown.
`dom_text_map` aún calcula métricas de subárbol y regiones solapadas sobre el DOM;
los valores por región no se deben sumar. Los tiempos dependen de la máquina y
las páginas de G DATA son dos ejemplos, no una prueba de generalización para todo
el sitio.

## Verificación

- `tests/test_tools.py`: 39 pruebas.
- `make test`: 472 pruebas en ocho shards.
- Black, isort, flake8, `compileall` y `git diff --check`: correctos.
- No se añadieron dependencias ni herramientas públicas.
