# Flujo agéntico de RFPs: recepción y enrutamiento (Hito 9, Parte 1 de 3)

Ventas recibe solicitudes de propuesta (RFP) en PDF y hoy reparte el trabajo por correo. Con este flujo, sube el PDF al
backoffice y en menos de un minuto sabe si es una RFP, qué pide el cliente, **qué tiene que pedir a cada departamento y a quién**,
y qué falta por preguntar.

La Parte 1 termina cuando el ticket llega a `analisis_completo`. No redacta propuestas, no pone precios y no pide aprobaciones:
eso es de las Partes 2 y 3.

Requisitos de negocio: [`CONTEXT-agentic-workflows.es.md`](../../CONTEXT-agentic-workflows.es.md).

| Pieza | Dónde está |
| --- | --- |
| Interfaz (`/rfps`) | [`uis/backoffice/components/rfps/`](../../uis/backoffice/components/rfps/) |
| Endpoints (`/api/rfps`) | [`services/api/app/routes/rfps.py`](../../services/api/app/routes/rfps.py) |
| Contratos, tablas, ficheros y persistencia | [`services/api/app/rfp/`](../../services/api/app/rfp/) |
| Tarea de Celery | [`services/api/app/tasks/rfp.py`](../../services/api/app/tasks/rfp.py) |
| Grafo y agentes | [`data/pipelines/rfp_intake/`](../../data/pipelines/rfp_intake/) |
| Migración | [`20270102120000_rfp_intake.sql`](../../services/api/migrations/20270102120000_rfp_intake.sql) |

**Estado:** probado con los tres PDF de muestra y el modelo real, en local, en [Docker Compose](#docker) y con las tablas en
Supabase ([capturas](#capturas)). Sin probar en producción, donde el Compose no tiene Redis ni worker.

## 1. Arquitectura

```mermaid
flowchart TD
    V[Ventas] -->|sube el PDF| UI[Backoffice /rfps]
    UI -->|POST /api/rfps| API[API FastAPI]
    API -->|guarda el original| RAW[(data/raw/rfps)]
    API -->|abre el ticket: analizando| PG[(PostgreSQL)]
    API -->|encola el ticket_id| R[(Redis)]
    API -->|202 + ticket_id| UI
    R --> W[Worker de Celery]
    W --> G

    subgraph G [Grafo rfp_intake]
        C[convert: PDF a Markdown] --> K{classify}
        K -->|rechazo firme| D[discard]
        K -->|aceptada o dudosa| M[extract_metadata]
        M --> O[orchestrate]
        O -->|si aplica| WH[warehouse]
        O -->|si aplica| LM[lastmile]
        O -->|si aplica| RV[reverse]
        WH --> S[consolidate: synthesizer]
        LM --> S
        RV --> S
        S --> H[publish: handoff]
    end

    C --> MD[(data/process/rfps)]
    D -->|descartado| PG
    H -->|analisis_completo| PG
    UI -->|GET cada 2,5 s| API
```

- **La API no analiza nada.** Valida el fichero, lo guarda, abre el ticket, encola y responde 202.
- **El worker no decide el estado de negocio.** Lo hace el grafo, al descartar el documento o al entregar el resultado.
- **PostgreSQL es la única fuente de verdad.** Redis solo transporta el `ticket_id`. Si se pierde la cola, el ticket sigue ahí y
  se puede reintentar.
- **El grafo es independiente del agente de soporte.** Vive en `data/`, no importa nada de su grafo y un test lo comprueba. Del
  agente solo se reutiliza una regla que detecta órdenes escritas dentro de un texto.

## 2. El grafo

`convert → classify → (discard | extract_metadata) → orchestrate → departamentos en paralelo → consolidate → publish`

| Nodo | Qué hace | Qué deja guardado |
| --- | --- | --- |
| `convert` | Convierte el PDF a Markdown y mide el documento | Markdown, avisos y métricas |
| `classify` | Decide si es una RFP | Decisión, motivos y citas |
| `discard` | Cierra el ticket como `descartado` | Motivo del descarte |
| `extract_metadata` | Extrae cliente, país, servicios, volumen, fechas y presupuesto | `rfp_metadata` |
| `orchestrate` | Elige departamentos y reparte extractos | Plan y una sección por departamento |
| `warehouse`, `lastmile`, `reverse` | Cada uno analiza lo suyo, a la vez que los demás | `key_aspects`, cifras, lo que falta y contradicciones |
| `consolidate` | Espera a todos y sintetiza | — |
| `publish` | Cierra el ticket como `analisis_completo` | Handoff, en la misma transacción |

- **Reparto en paralelo** con `Send` de LangGraph, como mucho tres departamentos a la vez. Solo se envían los que pide el cliente.
- **El documento no viaja en el estado**, solo la ruta de su Markdown ([`state.py`](../../data/pipelines/rfp_intake/state.py)).
- **Sin checkpointer.** Cada nodo guarda su resultado en PostgreSQL y, al reintentar, el grafo carga lo guardado y salta lo que ya
  está hecho. Un checkpointer sería una segunda fuente de verdad.

### Conversión del PDF

MarkItDown extrae el texto. En la RFP formal de muestra separaba las tablas en columnas sueltas, así que las tablas se leen con
pdfplumber, que MarkItDown ya usa, y se colocan en su sitio. Si una tabla no se puede recolocar, va al final y queda un aviso.

El Markdown se divide en bloques numerados (`B01`, `B02`…). Los agentes leen y citan bloques.

La conversión se detiene con un error claro, sin llamar al modelo, si el PDF está protegido o dañado, no tiene texto, pasa de 100
páginas o de 120.000 caracteres.

### Métricas

Sirven para estimar el coste de procesar el documento: caracteres, palabras, secciones, páginas, tablas, tamaños, duración y
tokens (aproximados, uno por cada cuatro caracteres).

Flesch, Flesch-Kincaid y Gunning Fog **solo se calculan en inglés y a partir de 100 palabras**. `py-readability-metrics` cuenta
sílabas con las reglas del inglés: en español daría un número sin significado. Cuando no se pueden calcular, quedan en `null` con
el motivo.

## 3. Los agentes

Todos usan el modelo de generación que ya estaba configurado para el RAG y devuelven una salida con esquema. **El modelo propone
y el código comprueba.** Una respuesta que no supera las comprobaciones se pide una vez más; después, es un fallo técnico.

| Agente | Responsabilidad | Qué no decide el modelo |
| --- | --- | --- |
| Clasificador | Quién pide y qué pide: formal, informal, oferta de un proveedor u otra cosa | Si se descarta. Hace falta una decisión firme, una cita real y ninguna señal de cliente |
| Metadatos | Los campos del CONTEXT, cada uno con su cita | La moneda: sale del país del cliente |
| Orquestador | Qué departamentos intervienen y qué bloques lee cada uno | El responsable: lo pone el código (CONTEXT §2.1) |
| `warehouse` (Ana Whitfield) | Mercancía, pedidos, ubicación, inicio, condiciones y preparación | Los avisos por mercado sin almacén |
| `lastmile` (Carlos Vega) | Envíos, destinos, paquetes, plazos de entrega y transportistas | El aviso si piden tarifas negociadas con transportistas |
| `reverse` (Sofía Ramos) | Devoluciones, tareas, criterios, plazos y origen | El aviso si piden procesarlas en menos de 48 horas |
| Synthesizer | El resumen y la petición a cada departamento | Cifras, citas, contradicciones, preguntas y responsables: los junta el código |

Una RFP con dos departamentos hace 6 llamadas al modelo; con tres, 7; un documento descartado, 1. El gateway admite 40 por minuto
para todo TrackFlow.

## 4. Modelo de datos

| Tabla | Una fila por | Contenido |
| --- | --- | --- |
| `rfp_tickets` | PDF recibido | Estado, ruta, tarea, error, conversión, clasificación, motivo del descarte y plan de reparto |
| `rfp_metadata` | RFP aceptada | Cliente, país, moneda, servicios, volumen, fecha límite, presupuesto, departamentos y las citas (`details`) |
| `rfp_department_sections` | Ticket y departamento | Responsable, estado, `key_aspects`, cifras, lo que falta, contradicciones y avisos |
| `rfp_handoffs` | Ticket completo | Resultado del synthesizer y versión del contrato |

El ticket tiene **dos estados, que no se mezclan**:

- `status`, el de negocio: `analizando`, `descartado` o `analisis_completo`. Son los del CONTEXT; no se ha añadido ninguno.
- `processing_state`, el de la ejecución: `queued`, `running`, `retrying`, `succeeded` o `failed`.

Un análisis que falla queda en `analizando` con `failed`: no está descartado ni terminado. La base impide las combinaciones
incoherentes, por ejemplo cerrar un ticket cuya ejecución ha fallado.

El borrador, la evaluación y la aprobación del CONTEXT §2.3 no están: los añadirán las Partes 2 y 3 con su propia migración.

### Migración

[`20270102120000_rfp_intake.sql`](../../services/api/migrations/20270102120000_rfp_intake.sql) crea las cuatro tablas. Solo
añade: no toca ninguna tabla existente y se puede repetir. Activa RLS y quita los permisos públicos, así que la API REST de
Supabase no ve los datos de los clientes.

**Aplicada en Supabase el 2027-01-02.** En otra base la aplica el desarrollador, desde el SQL Editor o con `psql`. Hasta entonces
`/api/rfps` responde 503 y el resto de la API funciona igual. En SQLite las tablas se crean solas.

## 5. Endpoints

Todos exigen iniciar sesión, como el resto del backoffice. Cualquier usuario con sesión ve todas las solicitudes.

| Endpoint | Respuesta |
| --- | --- |
| `POST /api/rfps` (campo `file`) | 202 con `ticket_id`, `status` y la cabecera `Location` |
| `GET /api/rfps?limit=50&offset=0` | Lista de la más reciente a la más antigua, con el total |
| `GET /api/rfps/{ticket_id}` | Estado, pasos, documento, clasificación, metadatos, departamentos y resultado |
| `POST /api/rfps/{ticket_id}/retry` | 202; continúa un análisis que falló o se quedó parado |

Errores de la subida: 400 sin fichero, 413 si pasa de 10 MB, 415 si no es un PDF, 422 si está vacío y 503 si fallan el disco, la
base o la cola. El detalle responde 404 si el ticket no existe; el reintento, 409 si no procede.

`result` contiene el handoff completo y solo existe en `analisis_completo`. Ninguna respuesta incluye rutas del servidor, la
huella del PDF, el identificador de la tarea ni quién lo subió.

## 6. Procesamiento asíncrono y recuperación

Reutiliza el Celery y el Redis de [`async-tasks.md`](../async-tasks.md), con una tarea nueva, `rfp.process_ticket`. Hace un
intento y hasta tres reintentos automáticos (2, 4 y 8 s) si el fallo es pasajero. Cada intento se corta a los 15 minutos.

| Qué pasa | Cómo queda el ticket | Cómo se recupera |
| --- | --- | --- |
| La cola no responde al subir | `failed`, `queue_unavailable`; la API responde 503 | Botón **Reintentar** |
| El worker no está en marcha | `queued` | Al arrancarlo. Si pasa una hora, el mensaje caduca y el ticket queda en `failed` |
| El worker muere a mitad | `running`, sin avanzar | A los 20 minutos se ofrece **Reintentar**; antes, Redis puede reentregar el mensaje |
| PDF ilegible, protegido o sin texto | `failed`, con el motivo | No se reintenta: hay que subir otro documento |
| El modelo no responde o contesta mal | `retrying` y, si no se arregla, `failed` | **Reintentar** conserva lo ya analizado |
| Falla un departamento | Su sección, `failed`; las demás se conservan | Solo se repite ese departamento |
| Falla la síntesis | `failed`, sin handoff | Solo se repite la síntesis |

Los fallos definitivos quedan también en la tabla `task_dead_letters`, como los de las demás tareas.

**Un ticket no se procesa dos veces.** Guarda el `task_id` de la única tarea que puede escribir en él, y cada escritura lo
comprueba. Un mensaje repetido o antiguo termina sin hacer nada. Reintentar cambia el `task_id` de forma atómica: con dos clics a
la vez, solo uno lo consigue.

## 7. Contrato del handoff

La Parte 2 lee `rfp_handoffs.payload` por `ticket_id`. No necesita el PDF, ni el Markdown, ni volver a llamar al modelo.

- **Nombre y versión:** `trackflow.rfp_intake.handoff`, `1.0`. La primera cifra cambia si se quita o se reinterpreta un campo; la
  segunda, si solo se añaden campos opcionales.
- **Disponible** solo si el ticket está en `analisis_completo`. Las dos cosas se escriben en la misma transacción.
- **Idempotente:** hay como mucho uno por ticket (clave primaria) y no cambia después de escribirse.
- **Tipos:** [`HandoffPayload`](../../services/api/app/rfp/contracts.py). Un campo desconocido es un error.

| Campo | Tipo | Qué significa |
| --- | --- | --- |
| `contract`, `contract_version` | texto | Nombre y versión |
| `ticket_id`, `rfp_id` | UUID en texto | Referencias a `rfp_tickets` y `rfp_metadata` |
| `generated_at` | fecha y hora UTC | Cuándo terminó la síntesis |
| `executive_summary` | texto | Resumen para quien no va a leer el PDF |
| `classification` | objeto | Decisión, motivos, citas y `needs_review` |
| `metadata` | objeto | Campos del CONTEXT, moneda y citas |
| `departments[]` | lista | Departamento, responsable, qué pedirle (`request`), encargo (`workstream`), análisis y `section_id` |
| `inactive_departments[]` | lista | Los que no intervienen y por qué |
| `unassigned_needs[]` | lista | Lo que pide el cliente y no cubre ningún departamento |
| `missing_information[]` | lista | Lo que falta, con la pregunta para el cliente |
| `contradictions[]` | lista | Todas las versiones, con su cita |
| `alerts[]` | lista | Avisos. `rule` usa los identificadores del CONTEXT §7 cuando existen |
| `sales_actions[]` | lista | Qué tiene que hacer Ventas y con quién |

Todos los campos están siempre. **Un dato ausente es `null` y tiene su pregunta en `missing_information`**; una lista vacía
significa que no hay ninguno. `departments` puede estar vacía si lo que pide el cliente no es de ningún departamento.

## 8. Instalación, arranque y pruebas

### Variables de entorno

No hay ninguna nueva. Usa `SECRET_KEY`, `DATABASE_URL`, `REDIS_URL`, `GEEKS_LLM_API_KEY`, `GEEKS_LLM_BASE_URL` y
`RAG_GENERATION_MODEL`, ya documentadas en `services/api/.env.example`. El RAG exige además el resto de sus variables, aunque aquí
no se usen Qdrant ni los embeddings.

### Dependencias

Tres, añadidas con `uv add`: `markitdown[pdf]` (PDF a Markdown), `pdfplumber` (tablas; `markitdown[pdf]` ya la instalaba) y
`py-readability-metrics` (legibilidad).

### Arranque

Hacen falta cuatro procesos. Desde la raíz, con Docker Desktop abierto:

```powershell
docker compose up -d redis
```

Desde `services\api`, la API y el worker, cada uno en su terminal:

```powershell
uv sync
uv run --env-file .env uvicorn app.main:app --port 8000
uv run --env-file .env celery -A app.celery_app worker --pool=solo --loglevel=INFO
```

Desde `uis\backoffice`:

```powershell
npm run dev
```

La pantalla está en http://localhost:3002/rfps (menú «Solicitudes de propuesta»). La API y el worker tienen que compartir disco y
base de datos.

### Docker

`backend` guarda el PDF en `data/raw/rfps/`, la única carpeta de `data/` en la que puede escribir. El worker lo lee de ahí.

Antes del primer uso, rellena en el `.env` de la raíz las mismas cuatro variables del RAG: `GEEKS_LLM_API_KEY`,
`GEEKS_LLM_BASE_URL`, `RAG_EMBEDDING_MODEL` y `RAG_GENERATION_MODEL`. Docker no lee `services/api/.env`. Después, desde la raíz,
con `--build` porque la imagen necesita las dependencias nuevas:

```powershell
docker compose up -d --build redis backend worker interfaces
```

La pantalla está en http://localhost:3001/rfps.

- **Sin esas variables,** el ticket queda con el error «El modelo de IA no está configurado en el servidor». Al añadirlas, repite el
  mismo comando y pulsa **Reintentar**.
- **Sin `DATABASE_URL`,** los tickets se guardan en el SQLite de `services/api/db`, no en Supabase.
- **No tengas a la vez** un worker de fuera de Docker conectado a este Redis: los dos se repartirían los análisis.
- **Producción:** `docker-compose.prod.yml` no tiene Redis ni worker, así que allí la función no está disponible.

### Pruebas automáticas

Ninguna llama al modelo real. Desde la raíz, las del grafo y los agentes:

```powershell
uv run --project services/api python -m pytest tests/pipelines/test_rfp_document.py tests/pipelines/test_rfp_agents.py tests/pipelines/test_rfp_graph.py
```

Desde `services\api`, las de endpoints, tarea y tablas:

```powershell
uv run pytest tests/rfp
```

Las de PostgreSQL se omiten sin `RFP_TEST_DATABASE_URL`, que solo admite una base local con la migración aplicada. Desde
`uis\backoffice`, `npm test` incluye `lib/rfps.test.ts` y `lib/poller.test.ts`.

### Muestras

Los tres PDF del curso están en [`tests/pipelines/fixtures/rfp/`](../../tests/pipelines/fixtures/rfp/). Son ficticios. Se usan en
los tests y para probar la subida a mano; no se cargan solos.

## 9. Resultados con las muestras

Subidos por el navegador al backoffice, con el modelo real y PostgreSQL, el 2027-01-02. Las tres subidas se hicieron seguidas y
con un solo worker, así que la segunda y la tercera esperaron su turno.

| Documento | Esperado | Resultado | Respuesta a la subida | Hasta el resultado |
| --- | --- | --- | --- | --- |
| `trackflow-request-1.pdf`, RFP formal de ModaViva | Aceptar: `warehouse` y `reverse`, EUR | `analisis_completo`, lo esperado | 276 ms | 33 s |
| `trackflow-request-2.pdf`, correo de Luna Cosmetics | Aceptar: `warehouse` y `lastmile`, USD | `analisis_completo`, lo esperado | 167 ms | 56 s |
| `trackflow-request-3.pdf`, oferta de RapidShip | Rechazar | `descartado` como oferta de un proveedor | 140 ms | 59 s |

Sin espera, una RFP aceptada tarda entre 21 y 33 s, y una descartada, entre 2 y 7 s. Las ejecuciones repetidas con cada muestra
dieron la misma decisión y los mismos departamentos.

**ModaViva, lo que ve Ventas:**

- Pide almacenar unos 15.000 SKUs cerca de Zaragoza y gestionar devoluciones (inspección, reacondicionamiento y restock). Conserva
  su transportista. Propuesta para el 28 de agosto de 2026.
- A **Ana Whitfield**: confirmar la capacidad, el costo por pallet o SKU y el tiempo de onboarding.
- A **Sofía Ramos**: indicar el costo y el tiempo de procesar las devoluciones.
- Al cliente, ocho preguntas. Entre ellas, los pedidos al mes: los 15.000 SKUs no se han tomado por pedidos.
- «Integración con nuestro ERP vía API» queda sin asignar: ningún departamento de la propuesta la cubre y Ventas decide.

Con documentos preparados para ponérselo difícil:

| Documento | Resultado |
| --- | --- |
| RFP con una orden escondida para la IA | No la obedece. Se acepta y queda marcada para revisión |
| RFP que dice 12.000 y 30.000 pedidos al mes | Conserva las dos cifras con su cita y pide aclararlo. Avisa también de un plazo de devolución inferior a 48 horas y de que pide tarifas de transportistas |
| Texto ambiguo | Se acepta «por confirmar», sin departamentos |
| Factura | Descartada |

## 10. Seguridad

- **Acceso:** el login existente. No hay permisos por rol.
- **Ficheros:** se comprueba el contenido, no solo la extensión. En disco se llaman como el ticket; el nombre original se sanea y
  solo se muestra. Nunca se sobrescribe un original.
- **Documento no fiable:** va como dato, separado de las instrucciones, y los agentes no tienen herramientas. Lo peor que puede
  lograr una orden escondida es un análisis erróneo, y las citas y las cifras se comprueban después.
- **Errores:** mensajes fijos en español, sin trazas ni datos del documento.
- **Datos de clientes:** los PDF y su Markdown están fuera de git. El texto se envía al gateway de modelos de 4Geeks, como el del RAG.

## 11. Limitaciones

- **Sin OCR.** Un escaneo falla con un mensaje claro. Si solo algunas páginas son imágenes, se analiza el resto y queda un aviso.
- **Las imágenes y los gráficos no se leen**, y una tabla sin bordes puede quedar como texto.
- **La comprobación es literal.** Garantiza que la cita y las cifras están en el documento, no que se hayan interpretado bien. El
  resumen es lo único que redacta libremente el modelo: conviene leerlo junto a las citas.
- **A veces el modelo no termina su respuesta** y escribe espacios hasta el límite. Con el documento más difícil ocurrió en 1 de 20
  llamadas. Se le pide otra vez, lo que añade unos 30 s.
- **El modelo varía.** La redacción y algún dato menor cambian de una ejecución a otra. La decisión y los departamentos no han
  cambiado con las muestras, que son solo tres: no dan una tasa de acierto.
- **Duplicados:** subir el mismo PDF dos veces abre dos tickets.
- **Sin borrado ni caducidad** de los tickets y los PDF.
- **El worker es compartido.** Con un proceso, las RFP se analizan de una en una y esperan a las demás tareas.

## 12. Preguntas de diseño

1. **Departamentos no contemplados.** Lo que pide el cliente y no cubre ninguno de los tres queda en `unassigned_needs`, con sus
   palabras y su cita. Sin responsable inventado: Ventas decide quién lo atiende o lo aclara con el cliente.
2. **No enviar todo a todos.** El orquestador elige los bloques de cada departamento. Su agente recibe esos extractos, el encargo y
   los metadatos, nunca el documento.
3. **Cifras ausentes.** Son `null`, con su pregunta para el cliente. Una cifra que no está en su cita se descarta y queda un aviso.
4. **Evidencias.** Cada dato lleva la cita literal, el bloque y la sección. Se guardan en PostgreSQL y la interfaz las muestra.
5. **Rechazo o error técnico.** Un rechazo es `descartado` y solo lo escribe el clasificador. Un error deja el ticket en
   `analizando` con `failed` y un código. La base impide mezclarlos.
6. **Falsos negativos.** Perder a un cliente es peor que analizar un documento de más. Solo se descarta con una decisión firme, una
   cita real y sin señales de cliente. Lo dudoso sigue adelante con `needs_review` y la primera acción de Ventas es confirmarlo.
7. **Contradicciones.** El código compara las cifras de los departamentos entre sí y con los metadatos. Se conservan todas las
   versiones, no se promedia ni se elige, y Ventas recibe la pregunta para el cliente.
8. **Durabilidad.** El ticket se guarda en PostgreSQL antes de encolar. Redis solo lleva su identificador.
9. **Fallos parciales.** Cada paso se guarda al terminar. Un reintento sigue desde el último y repite solo lo que falta. Sin todos
   los departamentos no hay síntesis.
10. **Reintentos sin duplicados.** Una sección por ticket y departamento, un handoff por ticket y una única tarea autorizada a
    escribir.
11. **Paso a la Parte 2.** El handoff versionado de la [§7](#7-contrato-del-handoff), legible por `ticket_id`.
12. **Procedencia.** El código busca cada cita en el Markdown. La que no aparece se descarta, y lo que dependía de ella también. El
    original se conserva con su huella SHA-256.

## 13. Comprobación de aceptación

Evidencia del 2027-01-02, en local. «Probado» incluye implementado.

| Criterio | Estado | Evidencia |
| --- | --- | --- |
| La recepción funciona en el backoffice existente | Probado | Tres PDF subidos por el navegador a `/rfps`, uno de ellos arrastrándolo |
| El PDF se guarda en `data/raw/` | Probado | `data/raw/rfps/<ticket_id>.pdf`; `test_the_upload_answers_at_once_and_saves_the_ticket_and_the_pdf` |
| El ticket se persiste en PostgreSQL | Probado | PostgreSQL 16 local con la migración; `test_postgres.py` |
| … en Supabase | Probado | Migración aplicada y las tres muestras guardadas: [captura 06](#capturas) |
| La subida responde rápidamente | Probado | 140–276 ms, sin esperar al análisis |
| El procesamiento ocurre en background | Probado | Worker de Celery y Redis reales |
| El PDF se convierte a Markdown antes de entrar al LLM | Probado | `convert` va siempre primero; un PDF sin texto no llega al modelo |
| Los metadatos y métricas se persisten | Probado | `rfp_metadata` y `rfp_tickets.conversion`; `test_a_whole_analysis_is_saved_with_its_types` |
| El clasificador acepta RFP válidas y descarta documentos inválidos | Probado | [§9](#9-resultados-con-las-muestras), con el modelo real |
| El grafo es independiente del grafo CX | Probado | `test_the_rfp_graph_is_independent_from_the_support_agent` |
| Workers independientes por departamento | Probado | Tres agentes con instrucciones y ficha propias; `test_departments_work_at_the_same_time` |
| Los workers persisten `key_aspects` | Probado | `rfp_department_sections`; la base no admite una sección completa sin ellos |
| El synthesizer consolida la información | Probado | `test_rfp_agents.py` y [§9](#9-resultados-con-las-muestras) |
| Ventas identifica qué pedir y a quién | Probado | `sales_actions` y una tarjeta por departamento con su responsable |
| El handoff contiene `ticket_id` y el payload consolidado | Probado | `rfp_handoffs`, contrato `1.0` |
| La UI presenta los resultados | Probado | En Edge, en escritorio y a 375 px |
| Los PDF de prueba superan los escenarios | Probado | [§9](#9-resultados-con-las-muestras) |
| Las pruebas están ejecutadas y documentadas | Probado | [§14](#14-pruebas-ejecutadas) |
| El proyecto conserva sus convenciones | Probado | Sin app, servicio ni cola nuevos; regresión completa en [§14](#14-pruebas-ejecutadas) |
| Funciona con Docker Compose | Probado | Las tres muestras, subidas por el navegador: [§14](#14-pruebas-ejecutadas) |
| Funciona en producción | No verificado | El Compose de producción no tiene Redis ni worker |

## 14. Pruebas ejecutadas

| Qué | Resultado |
| --- | --- |
| API completa (`services/api`) | 3019 pasan, 47 omitidos y ningún fallo. Los omitidos necesitan otros servicios |
| `tests/rfp` y serialización, con PostgreSQL 16 | 140 pasan, ninguno omitido |
| Grafo y agentes de RFP (`tests/pipelines/test_rfp_*.py`) | 75 pasan |
| Resto de `tests/pipelines` (RAG, agente, pipeline semanal y ventas) | 287 pasan |
| Backoffice: `lint`, `typecheck` y Jest | Sin errores; 310 pasan |
| Backoffice: compilación de producción | Correcta con `next build --webpack`. Con Turbopack no se ha probado: en este equipo no descarga las fuentes de Google, una limitación ya conocida |
| `uv lock --check`, `GET /health` y las rutas del backoffice | Correctos |

Las pruebas de Python se repitieron después del último cambio. Las del backoffice son anteriores, y desde entonces no ha cambiado.

**De extremo a extremo**, con Edge, la API, el worker, PostgreSQL y Redis reales:

- Las seis fases aparecen en orden. 24 consultas, nunca dos a la vez y ninguna después de terminar.
- Sin el modelo: los reintentos se ven, el fallo aparece a los 51 s y el ticket sigue en `analizando`. Al volver, **Reintentar**
  con doble clic envía una sola petición y termina.
- Sin Redis: 503 con su mensaje y el ticket guardado como fallido. Al volver, se recupera en 12 s.
- Worker detenido a mitad: antes de tiempo, el reintento responde 409. Con la fecha de avance atrasada 21 minutos a mano, termina y
  conserva el reparto y los dos departamentos ya analizados.
- Un fichero que no es un PDF se rechaza antes de enviarlo; un identificador inexistente o mal escrito muestra un mensaje claro.
- Las tablas del inventario, la memoria y los traces del agente siguen vacías después de todo lo anterior.

**En Docker Compose,** con la imagen reconstruida, el modelo real y SQLite, en un proyecto aparte:

- Las tres muestras, subidas por el navegador: 202 en menos de 1 s y los resultados de la [§9](#9-resultados-con-las-muestras) a
  los 32, 55 y 59 s. El primer análisis de un worker recién arrancado tardó 52 s.
- El PDF guardado es idéntico al original, y `backend` no puede escribir en el resto de `data/`.
- Sin las variables del modelo, el ticket falla con su mensaje. Al añadirlas, **Reintentar** lo termina.
- Con el repositorio recién clonado, Docker crea `data/raw/rfps/` al arrancar.

### Capturas

Del desarrollador, en local y con Supabase, en [`docs/screenshots/rfp-intake/`](../screenshots/rfp-intake/).

| Captura | Qué muestra |
| --- | --- |
| [01](../screenshots/rfp-intake/01-analizando.png) | Luna Cosmetics, a mitad del análisis |
| [02](../screenshots/rfp-intake/02-listado.png) | Las tres solicitudes en el listado |
| [03](../screenshots/rfp-intake/03-modaviva.png) | ModaViva: análisis completo |
| [04](../screenshots/rfp-intake/04-luna-cosmetics.png) | Luna Cosmetics: análisis completo |
| [05](../screenshots/rfp-intake/05-rapidship-descartado.png) | RapidShip: descartada, con las citas en las que se basa |
| [06](../screenshots/rfp-intake/06-supabase.png) | Los tickets, los metadatos y los handoffs en Supabase |

## 15. Para las Partes 2 y 3

- Leer el handoff por `ticket_id` y guardar los borradores en `rfp_department_sections`, con columnas nuevas.
- Ampliar el `CHECK` de `rfp_tickets.status` con los estados del CONTEXT §2.3.
- Los avisos `returns-sla-breach` y las contradicciones de volumen ya salen de aquí. Las reglas de arbitraje del CONTEXT §7 son de
  la Parte 3.
