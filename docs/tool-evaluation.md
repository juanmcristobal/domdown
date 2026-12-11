# Evaluación funcional de `domdown.tools`

## Alcance y método

Evaluación de solo lectura realizada en `feature/agent-tools` sobre el árbol de trabajo existente. No se modificaron implementaciones ni contratos durante la evaluación. Se midieron ejecuciones en este entorno local; los tiempos son observaciones puntuales, no garantías. No se midieron tokens de modelos.

La evidencia combina:

- HTML sintético con `<nav>`, `<footer>`, promociones, regiones anidadas, artículos relacionados, texto inline, enlaces, imagen, tabla, código y párrafos duplicados.
- Fixtures versionadas de `tests/real/manifest.json`, incluidas dos páginas G DATA del mismo sitio, Socket, Okta, Unit 42, BleepingComputer y Oracle.
- Llamadas directas a las nueve funciones públicas de `domdown.tools`, contrastadas con el HTML original, el `document` generado, snapshots Markdown y comparaciones baseline/candidate.

El experimento de criterios se realizó manualmente, sin LLM, harness ni integración externa. Las entradas a las herramientas fueron HTML de fixtures y criterios JSON explícitos.

## Inventario

| Herramienta | Responsabilidad, argumentos y resultados observados | Reutilización y límites | Evaluación |
| --- | --- | --- | --- |
| `run` | `html`, `options`, `criteria`, límites de Markdown y `include_trace`. Devuelve Markdown sin frontmatter, `document` completo, criterios efectivos, metadatos, warnings, hashes y traza. | Llama a `HtmlToMarkdownPipeline.run()`. La conversión coincide con los snapshots al comparar `document`; el campo `markdown` excluye frontmatter. `options` como diccionario desactiva fetches por defecto, pero un `DomdownOptions()` explícito conserva `allow_external_fetches=True`, por lo que un HTML GitHub compatible puede activar el fetch de `PrepareDocumentStage`. | **Correcta**, con riesgo condicional de red si se pasa una instancia de opciones con fetch activado. |
| `criteria_schema` | Sin argumentos. Describe campos de `ExtractionCriteria` y `DomdownOptions`, restricciones, defaults y ejemplo serializado. | Deriva los campos de los dataclasses y obtiene el ejemplo mediante `ExtractionCriteria().to_dict()`. Describe campos declarados sin efecto actual y distingue defaults de constructor y tool calls. No es el JSON Schema de las nueve herramientas; ese está en `TOOLS`. | **Correcta** para los contratos de criterios/opciones; la distinción con los esquemas de herramientas debe mantenerse presente. |
| `dom_tree` | `html`, selector raíz opcional, profundidad, nodos, muestra y límite de respuesta. Devuelve jerarquía, rutas, selectores y conteos de hijos/descendientes con razones de truncamiento. | Reutiliza `parse_html`, BeautifulSoup y SoupSieve. Calcula conteos en todo el DOM y poda ramas desde el final cuando llega al límite. El orden inicial puede gastar espacio en navegación antes de llegar al artículo; se puede reanclar con selector. | **Correcta**, aunque la primera vista depende del orden DOM y suele requerir consultas progresivas. |
| `dom_query` | `html`, selector CSS, paginación, límites por HTML/texto y respuesta. Devuelve atributos, HTML/texto, ruta, coincidencias totales y `has_more`. | Usa `parse_html`, SoupSieve y la misma forma de ruta DOM que otros inspectores. La paginación funciona; el límite global puede reducir también la cantidad solicitada. No devuelve un selector canónico para cada resultado. | **Correcta** para investigar selectores y páginas de resultados. |
| `criteria_match` | Lista `{id, html}`, `criteria`, límites de muestras, `include_pipeline_effects` y límite de respuesta. Devuelve coincidencias estáticas, muestras, solapamientos y, opcionalmente, una traza del pipeline por documento. | Los matches CSS son sobre el DOM original; las trazas se obtienen llamando a `run`. El solapamiento compara conjuntos de nodos idénticos: no detecta que `article` contiene un nodo coincidente con `p`. Con efectos activados vuelve a parsear/procesar cada documento. | **Parcialmente correcta**: separa coincidencias y efectos, pero omite solapamiento por contención, relevante para deduplicación de `include`. |
| `batch_run` | Lista `{id, html, base_url?}`, opciones y criterios comunes, `compact`, límite de Markdown y `include_trace`. Devuelve estado y resultado por documento más agregados. | Reutiliza `run` y `_markdown_structure`. Completo y compacto dan el mismo hash; compact omite Markdown y traza, no el cálculo. No tiene límite global de respuesta. El criterio generado con replay exacto está ligado a un HTML; para probar varios documentos hay que construir reglas portables quitando metadatos de replay. El resumen compacto omite `status`, `nodes_removed` y `nodes_unwrapped` de las decisiones nativas. | **Parcialmente correcta**: procesa y aísla documentos, pero “compacto” puede seguir siendo grande y criterios exactos no generalizan. |
| `compare` | Dos resultados con Markdown, límites de diferencias/texto, modo compacto y máximo de respuesta. Devuelve hashes exactos, conteos y detalles baseline/candidate direccionales para texto, headings, links, destinos, imágenes, tablas, código, warnings y criterios. | Usa parser estructural interno basado en líneas/expresiones regulares y `SequenceMatcher`; no usa AST Markdown. No detecta nivel de heading: cambiar `# Same` por `## Same` cambia el hash, pero se informa un heading común sin cambio. Los párrafos que contienen imágenes se reportan también como diferencias de texto, duplicando esa evidencia. | **Parcialmente correcta**: detecta cambios de contenido y dirección, con puntos ciegos estructurales y evidencia redundante. |
| `dom_text_map` | Un HTML o lista identificada, selector, búsqueda literal, máximas regiones/profundidad, umbral y tamaño de muestras/respuesta. Devuelve regiones DOM con métricas y muestras, y matches con ancestros/contexto. | Reutiliza parser y selectores SoupSieve; el recorrido y las métricas son propios y vuelven a calcular `get_text` y `str(node)` por región. En texto inline puede omitir separadores de bloques; `direct_text_chars` y `descendant_text_chars` se normalizan por separado y no suman necesariamente `text_chars`. La búsqueda del nodo más específico puede dejar ambos contextos vacíos. | **Parcialmente correcta**: localiza regiones y frases, pero hay incoherencias métricas y contexto insuficiente. |
| `discover` | HTML, opciones y límite de respuesta. Devuelve criterios, raíz/selectores ganadores, decisiones, métricas, warnings y limitaciones, sin devolver Markdown. | Es una llamada a `run` con respuesta Markdown recortada a cero; por tanto calcula toda la extracción y no evita su coste. La traza nativa expone la decisión ganadora, no candidatos alternativos ni ranking. En documentos grandes, criterios con muchos IDs de replay exceden el límite y la herramienta devuelve `response_limit_too_small`. | **Parcialmente correcta** para explicar la selección ganadora; no satisface la exploración de alternativas y falla en HTML grande. |

No se encontró otra herramienta pública registrada: `TOOLS` contiene exactamente estas nueve. Dependencias de parseo/selector: BeautifulSoup, lxml y SoupSieve, ya usadas por DomDown; el resto de trabajo en herramientas usa biblioteca estándar.

## Evidencia funcional

### Extracción y replay

Para siete fixtures reales (dos G DATA, Socket, Okta, Unit 42, BleepingComputer y Oracle), `run(...).document` fue idéntico byte por byte al snapshot de `tests/real/raw`. El campo `markdown` fue más corto porque no incluye el frontmatter, diferencia importante al interpretar resultados. Para los dos artículos G DATA, los criterios de `discover` reprodujeron el mismo `markdown` y hash que la extracción automática.

La traza de `discover` en G DATA coincide con `run.trace.decisions`. En un HTML sintético, `criteria_match` contó `#story`, `.promo` y `.related` en el DOM original; la traza confirmó que los dos excludes se aplicaron y eliminaron el contenido esperado. El pipeline automático ya había quitado esos bloques, por lo que baseline y candidato produjeron Markdown idéntico: las coincidencias estáticas por sí solas no demuestran una diferencia de salida.

### Selectores y exploración progresiva

Un selector `#story` devuelto por `dom_text_map` se reutilizó correctamente en `dom_tree` y `dom_query`; selectores de `dom_tree` también son selecciones SoupSieve válidas. En la página G DATA, `dom_tree(selector="#main-content")` mostró primero navegación sticky y overlay de búsqueda. El ámbito era correcto, pero para entender el artículo había que continuar con el contenedor descendiente.

En el HTML real de BleepingComputer, `dom_query("tr", limit=10, max_response_chars=4000)` detectó 1.343 filas, devolvió 5 y señaló `has_more=true` y `truncated=true`. En Oracle (618.593 caracteres) `dom_tree` tardó 0,385 s y marcó profundidad, nodos y respuesta como límites activos.

### `dom_text_map`: distribución y búsqueda

En el HTML controlado con encabezado seguido inmediatamente por párrafo, la región `#story` devolvió `text_start="Security updateWe are improving safety…"`; refleja concatenación de nodos sin separador de bloque. La misma región tenía `text_chars=240`, `direct_text_chars=0` y `descendant_text_chars=253`. Al no haber texto directo, total y descendiente deberían ser coherentes bajo una misma normalización; hoy no lo son porque el cálculo de descendientes inserta separadores entre nodos.

La búsqueda de `"improving safety"`, distribuida dentro de un `<strong>`, encontró correctamente ese nodo y el selector era reutilizable. Como el nodo específico solo contenía la frase, `context_before` y `context_after` quedaron vacíos aunque el párrafo contenedor tenía contexto. La búsqueda es sensible a mayúsculas y busca texto normalizado literal.

HTML incompleto (`<main><p>Broken <b>inline text`) fue aceptado de forma recuperable por `run`, `dom_tree`, `dom_query` y `dom_text_map`, coherente con lxml. Selectores CSS inválidos de `dom_query` y `criteria_match` devolvieron errores JSON estructurados, aunque el mensaje de SoupSieve incluye detalle de parser multilínea.

En las dos páginas G DATA, `dom_text_map` retornó 20 y 21 regiones (23.490 y 23.720 bytes UTF-8), truncadas por profundidad; la mayoría de las primeras regiones eran `html`, scripts de `<head>`, `body` y ancestros que repetían casi todo el texto editorial. Esto vuelve a exponer contenido estructurado de scripts y concentra la respuesta en contenedores solapados. No entrega un agregado de selectores comunes entre documentos.

### `compare`: dirección y estructura

Con un HTML sintético, se cambiaron título, párrafo, etiqueta/destino de imagen, texto de enlace, celda de tabla y bloque de código manteniendo todos sus conteos. `compare` detectó hash distinto, pérdida/recuperación direccional de encabezados, modificación de texto de enlace y cambios de imagen, tabla y código. Los conteos estructurales se mantuvieron iguales, como se esperaba.

En otra prueba, solo se cambió un título de nivel 1 a nivel 2. El hash detectó que el Markdown no era idéntico, pero `details.headings` reportó un heading común y ninguna diferencia porque el parser conserva el texto, no el nivel. La comparación de párrafos también incluyó el Markdown de imagen en `details.text`, además de `details.images`.

### Experimento manual de criterios en dos artículos G DATA

1. `discover` encontró `#main-content` como selector ganador en ambos documentos.
2. `dom_tree` y `dom_query` revelaron navegación, search overlay, panel lateral, cuerpo y footer; `dom_text_map` mostró el cuerpo y módulos relacionados, pero también textos de scripts y ancestros repetidos.
3. Se probó el criterio portable `include=["#main-content"]`, `exclude=["nav", ".nm-search-overlay", ".nm-page-section-content-right"]` mediante `criteria_match` y `batch_run`.
4. En ACRStealer, el candidato produjo exactamente el mismo Markdown que baseline: 19.889 caracteres. En KissLoader, produjo 14.856 frente a 15.010 y `compare` mostró la desaparición de los headings `Content`, `Share Article`, `Topics` y cambios de links al final del documento.
5. Se simplificó a `include=["#main-content"]`, `exclude=["nav"]`. En KissLoader, el Markdown simplificado coincidió con baseline; en ACRStealer, volvió a incluir heading/link de `Topics` que el candidato más estricto había eliminado. Por ello, no se puede afirmar que el mismo selector común optimice ambos documentos: el experimento evidencia una diferencia estructural real del sitio.
6. La forma compacta conservó los mismos hashes que la forma completa. En ambos documentos el criterio explícito se serializó como `{"schema_version":1,...}` sin metadatos de replay, lo que permitió aplicar las mismas reglas a los dos HTML.

El ciclo aporta valor: `discover` propone el punto de partida; `dom_tree`/`dom_query` ubican estructuras; `criteria_match` comprueba matches; `batch_run` prueba portabilidad; `compare` muestra pérdidas/recuperaciones. `dom_text_map` se solapa con árbol y query y hoy no reduce suficiente ruido de scripts/ancestros. `criteria_schema` ayuda a evitar campos inventados, pero no resuelve la diferencia entre criterios ligados a replay exacto y reglas portables; esta se descubre por error o al conocer el contrato.

## Rendimiento y tamaños

Tamaños de cada definición JSON de `TOOLS`, en bytes UTF-8 compactados con `json.dumps`:

| Tool | Bytes |
| --- | ---: |
| `run` | 6.751 |
| `criteria_schema` | 232 |
| `dom_tree` | 757 |
| `dom_query` | 699 |
| `criteria_match` | 4.361 |
| `batch_run` | 6.941 |
| `compare` | 1.271 |
| `dom_text_map` | 1.460 |
| `discover` | 3.118 |

En `socket.dev` (2.911 caracteres de HTML), respuesta y tiempo observados:

| Operación | Tiempo | Bytes de respuesta |
| --- | ---: | ---: |
| `run` completa | 22,1 ms | 6.330 |
| `run` con Markdown limitado a 128 y sin trace | 17,4 ms | 1.602 |
| `criteria_schema` | 0,03 ms | 8.974 |
| `dom_tree` | 1,75 ms | 18.371 |
| `dom_query("article")` | 1,37 ms | 3.909 |
| `criteria_match` de un documento | 13,2 ms | 2.223 |
| `batch_run` completa, 1 documento | 17,5 ms | 5.703 |
| `batch_run(compact=True)`, 1 documento | 17,4 ms | 1.694 |
| `compare` completa, mismo resultado | 0,30 ms | 3.288 |
| `compare(compact=True)`, mismo resultado | 0,25 ms | 3.286 |
| `dom_text_map` | 4,07 ms | 8.792 |
| `discover` | 17,4 ms | 1.449 |

En el caso pequeño, compacto no reduce `compare` porque hay pocas diferencias. Con 40 headings y 40 párrafos distintos, la respuesta pasó de 3.611 a 2.647 bytes: límite de 100 detalles frente a 20, con conteos y `details_omitted` conservados.

En dos artículos G DATA de 64.786 y 61.915 caracteres, `batch_run` demoró 0,465 s y ocupó 84.538 bytes completo; compacto demoró 0,403 s y ocupó 5.979 bytes. Los hashes por documento coincidieron. El ahorro es de representación; no evita el coste de conversión.

En dos documentos grandes (BleepingComputer, 503.554 caracteres; Oracle, 618.593), `batch_run(compact=True)` demoró 10,282 s y aún ocupó 222.128 bytes. Los criterios exactos incluían respectivamente 8.207 y 25.645 `retained_node_ids`. Por esto, el modo compacto no garantiza respuestas pequeñas.

En un caso de prueba controlado, la traza completa de exclude decía `nodes_removed=1` y `status="applied"`; el resumen compacto conservó `action`, `selector` y `matches`, pero omitió el estado y el número de nodos eliminados. Así, el compacto confirma que el selector coincidió, pero no da toda la evidencia del efecto nativo.

El tamaño de respuesta `discover` fue 3.778 bytes en ACRStealer y 3.887 en KissLoader; en BleepingComputer y Oracle tardó 2,014 s y 6,839 s respectivamente y devolvió `response_limit_too_small` con el límite predeterminado de 24.000 caracteres. La serialización de criterios de replay es parte esencial del resultado y no cabe en el máximo actual.

Los tiempos indican cálculos repetidos: `discover` tarda prácticamente lo mismo que `run` porque invoca la conversión completa; `criteria_match` con efectos vuelve a ejecutar `run` después del análisis estático; `dom_text_map` consulta y serializa subárboles repetidamente, lo que escala con la suma del tamaño de los subárboles y no solo con el tamaño del HTML. En los documentos medidos, `dom_text_map` tardó 1,122 s en BleepingComputer y 1,648 s en Oracle con límites de región bajos.

## Revisión arquitectónica y prioridades

Las herramientas reutilizan el parser, SoupSieve, `HtmlToMarkdownPipeline.run()` y criterios nativos. No hay un segundo motor de extracción. Sí existe código auxiliar separado para contadores/parsing Markdown en `batch_run` y `compare`, además de generadores de selector/ruta y medidas de texto propios en `dom_tree` y `dom_text_map`. Parte de la repetición está justificada por sus resultados distintos; la medición sugiere que las métricas repetidas de `dom_text_map` son el mayor coste localizable.

Prioridad recomendada para cambios futuros:

1. **Alta — `discover`:** que un HTML grande produzca resultado utilizable bajo límites, distinguiendo metadatos imprescindibles y evidencia recortable. El pipeline no expone candidatos alternativos, así que cualquier expansión requeriría decidir si instrumentar la selección nativa.
2. **Alta — `dom_text_map`:** unificar la normalización para que total/directo/descendiente sean coherentes; obtener contexto de búsqueda del ancestro inmediato; evitar que scripts y ancestros repetidos desplacen regiones útiles sin clasificar semánticamente.
3. **Alta — `criteria_match`:** informar solapamiento por contención y no solo identidad de nodo; la selección de include deduplica outermost, por lo que esa evidencia importa.
4. **Media — `compare`:** conservar nivel de encabezado, reducir solapamiento entre texto e imágenes, y documentar sintaxis Markdown que el parser de líneas no interpreta estructuralmente.
5. **Media — `batch_run`:** considerar límites globales de respuesta y controlar el volumen de los criterios ligados a replay en modo compacto. Hoy el límite de Markdown es por documento y no limita criterios, metadata ni traza.
6. **Baja — eficiencia:** compartir helpers de selectores/rutas y evitar reparsing en `criteria_match`/`discover` solo si se puede conservar exactamente la semántica pública y nativa.

No se recomienda inferir calidad desde conteos o word retention. La evidencia actual permite observar diferencias, pero la decisión editorial sigue perteneciendo al consumidor.

## Comprobaciones

`make test` pasó: 468 tests en 8 shards. También pasaron Black, isort, flake8 y `git diff --check` sobre los archivos Python existentes modificados. Esta evaluación no modifica ni corrige los hallazgos.
