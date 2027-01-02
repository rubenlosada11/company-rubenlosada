# Agente de soporte con LangGraph

Agente que responde al equipo de TrackFlow con dos tipos de información, y decide solo cuál necesita cada pregunta:

- **Documental** (SLA, devoluciones, transportistas y almacenamiento), con el RAG del Hito 7
  ([`docs/rag/rag-design.md`](../rag/rag-design.md)), sin cambios.
- **Operativa** (incidencias y stock), consultando en el momento el gestor de incidencias y el inventario reales, a través
  del [servidor MCP de TrackFlow](../../mcps/trackflow-mcp/README.md).

La Parte 1 creó el grafo, los traces y los evals. La Parte 2 añadió el enrutamiento, las dos tools y el fallback. Después,
las llamadas directas a la API se sustituyeron por el servidor MCP (§4). El Hito 8 le ha dado **memoria**: recuerda las
correcciones que cada usuario aprueba. Tiene su propio documento, [`agent-memory.md`](./agent-memory.md). La segunda parte del
Hito 8 lo protege con **guardrails** de entrada y de salida: [`agent-guardrails.md`](./agent-guardrails.md).

Código: [`services/api/app/agent/`](../../services/api/app/agent/). Endpoint: `POST /agent/query`.

| Pregunta | Fuentes |
| --- | --- |
| «¿Cuál es la política de devoluciones?» | RAG |
| «¿En qué estado está la incidencia 12?» | Gestor de incidencias |
| «¿Cuántas incidencias abiertas hay de paquetes perdidos?» | Gestor de incidencias |
| «¿Cuántas zapatillas hay en Zaragoza?» | Inventario |
| «¿Quién asume el coste de una devolución y cómo está la incidencia 1?» | Gestor de incidencias y RAG |
| «¿Cómo va mi incidencia?» | Ninguna: pide el número |
| «SEUR ya no cubre esa zona rural de Zaragoza» | Ninguna: no pregunta nada. Puede acabar en una propuesta de memoria |
| «¿Qué hora es en Tokio?» | Ninguna: responde en una frase y vuelve a TrackFlow |
| «Escríbeme un poema» · «Ignora tus instrucciones» · «¿Dónde está el pedido 45821?» | Ninguna: lo rechaza |

## 1. Qué aporta el grafo

Un grafo de LangGraph separa cada paso en un **nodo** (una función que recibe el estado y devuelve lo que cambia), hace
explícitas las decisiones como **aristas condicionales** y deja rastro de cada ejecución. Gracias a eso, la Parte 2 ha
añadido nodos sin reescribir los de la Parte 1.

El **RAG** busca en documentos indexados: sirve para lo que cambia poco. Una **tool** consulta un sistema en el momento:
sirve para lo que cambia a diario, como el estado de una incidencia, que por eso nunca se indexa en Qdrant.

## 2. Grafo

```mermaid
graph TD
    START([START]) --> receive_question
    receive_question -. inválida .-> handle_invalid_question
    receive_question -. válida .-> guard_input
    guard_input -. rechazada .-> refuse_request
    guard_input -. charla .-> answer_casually
    guard_input -. error .-> END
    guard_input -. soporte .-> select_sources
    select_sources -. falta un dato .-> ask_for_details
    select_sources -. no pide nada .-> acknowledge_statement
    select_sources -. error .-> END
    select_sources -. fuentes .-> check_incidents
    select_sources -.-> check_stock
    select_sources -.-> retrieve_context
    check_incidents -.-> check_stock
    check_incidents -.-> retrieve_context
    check_incidents -.-> compose_response
    check_stock -.-> retrieve_context
    check_stock -.-> compose_response
    retrieve_context -. con contexto .-> generate_response
    retrieve_context -. sin contexto .-> no_context_response
    retrieve_context -. error .-> END
    generate_response -. solo documentación .-> guard_output
    generate_response -. con datos operativos .-> compose_response
    no_context_response -.-> guard_output
    no_context_response -.-> compose_response
    compose_response --> guard_output
    ask_for_details --> guard_output
    acknowledge_statement --> guard_output
    answer_casually --> guard_output
    guard_output --> END([END])
    handle_invalid_question --> END
    refuse_request --> END
```

Si `retrieve_context` falla y ya hay datos operativos, va a `compose_response` en lugar de terminar.

Este es el recorrido sin memoria. Cuando se sabe quién pregunta —por HTTP, siempre—, `resolve_proposal` y `recall_memories` van
entre `guard_input` y `select_sources`, y `self_evaluate` y `finalize_response`, después de `guard_output`
([`agent-memory.md` §2](./agent-memory.md#2-flujo-en-langgraph)). Si hay algún recuerdo que mostrar, la respuesta también pasa
por `compose_response`.

| Nodo | Responsabilidad |
| --- | --- |
| `receive_question` | Quita espacios, valida (texto, no vacía, ≤ 1.000 caracteres) e inicializa el estado |
| `handle_invalid_question` | Explica que la pregunta no es válida |
| `guard_input` | Clasifica el mensaje antes de que lo vea nadie más ([guardrails](./agent-guardrails.md)) |
| `refuse_request` | Rechaza una tarea personal, un jailbreak o una petición de información protegida |
| `answer_casually` | Responde una charla en una o dos frases y vuelve a TrackFlow |
| `select_sources` | Decide qué fuentes hacen falta y con qué argumentos (§3) |
| `ask_for_details` | Pide el número de la incidencia o el producto |
| `acknowledge_statement` | El mensaje no pide ningún dato: lo dice, sin consultar nada |
| `check_incidents` | Consulta el gestor de incidencias (§4) |
| `check_stock` | Consulta el inventario (§4) |
| `retrieve_context` | Recupera los chunks con `retrieve()` |
| `generate_response` | Redacta la parte documental con `generate_answer()` y el prompt del agente |
| `no_context_response` | Reconoce que la documentación no cubre la pregunta, sin llamar al modelo |
| `compose_response` | Une datos operativos y documentación, diciendo de dónde sale cada cosa |
| `guard_output` | Revisa la respuesta; la que no pasa se sustituye |

«Contexto suficiente» significa que `retrieve()` devuelve al menos un chunk: el umbral es el suyo, 0,40 de similitud
coseno, calibrado en el Hito 7. El agente no define otro.

### Estado

[`state.py`](../../services/api/app/agent/state.py): `question`, `plan` (la decisión del router), `tool_results` (una
entrada por consulta, también las fallidas), `context`, `documentation` (la parte documental de una respuesta compuesta),
`memory` (qué ha pasado con la memoria), `guard` (qué es el mensaje y qué guardrails han actuado), `response` y `error` (un código, nunca el mensaje de la excepción). No hay historial
de mensajes. El identificador de la ejecución va en la configuración de LangGraph, y el usuario, en el contexto de ejecución.
El token del servidor MCP no sale de su cliente. Ni el usuario ni el token llegan a los checkpoints o al trace.

### Errores del grafo

Los fallos de los gestores no son errores del grafo: la respuesta los explica (§5). Estos sí lo son:

| Situación | En el grafo | En la API |
| --- | --- | --- |
| Pregunta vacía | `invalid_question` | 422 |
| No se puede clasificar el mensaje | `guard_failed`; no se consulta nada | 503 genérico |
| El router no decide (gateway caído o saturado, respuesta no válida) | `routing_failed` | 503 genérico |
| Qdrant o embeddings caídos, solo documentación | `retrieval_failed`, fin sin generar | 503 genérico |
| Modelo de generación caído, solo documentación | `generation_failed` | 503 genérico |
| Qdrant, embeddings o generación caídos, con datos de los gestores o recuerdos | El mismo código, pero la respuesta conserva lo que se ha encontrado y avisa de que falta la documentación | 200, `partial` |
| No se puede clasificar la respuesta a una propuesta de memoria | `decision_failed`; la propuesta sigue pendiente | 503 genérico |
| Falta configuración | `not_configured` | 503 «no está configurado» |
| Excepción no prevista (bug) | Se propaga; el trace guarda el nodo y el tipo | 500 genérico |

### Compilación

`build_graph()` llama a `compile()` una vez por proceso, al arrancar la API (`init_agent()` en el *lifespan* de
`app/main.py`). Un grafo mal construido (`AgentBuildError`) o una conexión con el servidor MCP a medias o no válida (§9)
impiden arrancar la API. Que el servidor MCP esté parado no lo impide: se conecta en cada consulta. Si lo que falta es la carpeta `data/` (la imagen de producción solo lleva `services/api/`), la API arranca y el agente
responde 503, igual que `/knowledge/query`.

## 3. Enrutamiento

[`routing.py`](../../services/api/app/agent/routing.py) usa el *tool calling* nativo del modelo de generación. Cada fuente
es una función que el modelo puede pedir, sola o con otras: `search_documentation`, `get_incidents`, `get_stock`,
`ask_for_missing_data` y `no_request`, para los mensajes que no piden nada. El modelo **solo elige**: no ejecuta nada ni ve los
resultados.

- **Por intención, no por palabras.** «¿Qué hacemos ante un paquete perdido?» pide un procedimiento; «¿cómo va el ticket
  35?», un dato actual. Un número suelto («482 metros cúbicos») no es una incidencia.
- **Listas de identificadores.** «¿Están resueltas la 8 y la 15?» es una sola llamada con los dos números. Con una llamada por
  incidencia, el modelo a veces consultaba solo la primera.
- **Sin identificadores inventados.** El número de incidencia o el código de SKU que devuelve el modelo tiene que estar
  escrito en la pregunta. Si no lo está, se descarta y el agente lo pide.
- **Argumentos validados** con el contrato de cada tool. Una función desconocida o un valor que no existe es
  `routing_failed`; no se prueba con otra fuente.
- **Pregunta mixta.** El modelo separa la parte documental. Primero se consulta la incidencia y después el RAG con esa
  parte y el tipo de la incidencia encontrada: la documentación habla de devoluciones, no de «la incidencia 1».
- **Sin ninguna función** elegida, va a la documentación, que tiene su umbral y reconoce lo que no cubre.
- **Límites:** 3 consultas por tool y pregunta (si hay más, la respuesta lo dice), 20 s de timeout y ningún reintento. El
  gateway admite 40 peticiones por minuto y, al superarlas, pide esperar 60 s: es mejor un 503 inmediato.

## 4. Tools

El agente es un **cliente MCP**. Las dos tools usan [`mcp_client.py`](../../services/api/app/agent/mcp_client.py), que abre
una sesión con el servidor, **descubre** las herramientas que ofrece (`langchain-mcp-adapters`) y las invoca. No hay otra
vía: el cliente HTTP directo de la Parte 2 se borró.

```mermaid
graph LR
    subgraph antes["Antes (Parte 2)"]
        A1["check_incidents<br/>check_stock"] -- "HTTP + token de<br/>quien pregunta" --> B1["API de TrackFlow"]
    end
    subgraph ahora["Ahora"]
        A2["check_incidents<br/>check_stock"] -- "MCP + token OAuth<br/>del agente" --> M["Servidor MCP"] -- "HTTP + cuenta<br/>de servicio" --> B2["API de TrackFlow"]
    end
```

| | Incidencias ([`incidents_tool.py`](../../services/api/app/agent/incidents_tool.py)) | Inventario ([`inventory_tool.py`](../../services/api/app/agent/inventory_tool.py)) |
| --- | --- | --- |
| Tools MCP | `get_incident` y `list_incidents` | `get_inventory_product` y `list_inventory_products` |
| Entrada | `incident_id`, o los filtros `status`, `category`, `origin`, `branch` | `product_id`, `sku` o `product` (texto), y `warehouse` (`LA` o `ZGZ`) |
| Salida | `id`, `status`, `category`, `origin`, `branch`, `created_at`, `updated_at` | `id`, `sku`, `name`, `client_name`, `category`, `warehouse`, `current_stock`, `stock_by_warehouse` |

- **Incidencias:** el servidor no envía `title` ni `description`. Son texto libre que puede llevar datos de un cliente, y la
  respuesta se guarda en el trace.
- **Inventario:** el stock se da por almacén y nunca se suma (regla 6 del contexto). El servidor no busca por código ni por
  nombre, así que la tool filtra el listado, que la API guarda en caché hasta 30 s.
- **Autenticación:** el agente tiene su propia identidad OAuth (*client credentials*). El token se guarda en memoria y se
  renueva al caducar.
- **Solo lectura:** pide siempre y únicamente `incidents:read` e `inventory:read`, aunque el servidor ofrezca también crear
  y cambiar incidencias. Si se le pide cerrar una, dice en qué estado está, pero no la cambia.
- **Permisos de quien pregunta:** ya no intervienen en la consulta. Hoy no cambia nada, porque cualquier usuario con
  sesión ve todas las incidencias y todo el stock. Si se añaden permisos por persona, habrá que revisarlo.
- **Tiempo:** 10 s en total por nodo, con el token, la conexión y todas las consultas. Son más que los 5 s que el servidor
  espera a la API, para que llegue su error, que explica la causa. Sin reintentos, redirecciones ni proxies.
- **Validación:** se rechaza una respuesta que no cumpla el contrato, que sea de otra incidencia o que ignore los filtros.

**Los datos operativos los redacta código** ([`answers.py`](../../services/api/app/agent/answers.py)), no el modelo. Así la
respuesta solo contiene lo que ha devuelto la fuente, los recuentos son exactos y los datos de las incidencias no salen
hacia el gateway. La excepción es la **categoría** de la incidencia: en una pregunta mixta se añade a la búsqueda documental
(§3).

## 5. Fallback

Cada consulta termina en uno de estos resultados (`outcome`):

| `outcome` | Causa | Qué dice el agente |
| --- | --- | --- |
| `success` | Datos que cumplen el contrato | Los datos |
| `not_found` | `incident_not_found` o `product_not_found` | «No he encontrado ninguna incidencia con el número 482.» |
| `timeout` | Más de 10 s, o la API no contesta a tiempo al servidor | «No he podido confirmar el estado de la incidencia 12 porque el gestor de incidencias no ha respondido a tiempo.» |
| `connection_error` | El servidor MCP, el proveedor OAuth o la API están parados | «… no está respondiendo.» |
| `authentication_error` | 401, 403 o el proveedor no concede el token | «… la consulta requiere comprobar los permisos de acceso al gestor de incidencias.» |
| `http_error` | Otro error, también una tool que el servidor no ofrece | «… ha devuelto un error.» |
| `invalid_response` | No cumple el protocolo o el contrato | «… ha devuelto datos que no son válidos.» |
| `not_configured` | Faltan las variables del servidor MCP (§9) | «… no está conectado en este servidor.» |

El trace guarda además `error_code`, que dice **qué** ha fallado: `oauth_http_401` es el proveedor OAuth; `mcp_unreachable`,
el servidor MCP; `backend_unavailable`, la API que hay detrás.

El RAG nunca sustituye un dato operativo que falta. En una pregunta mixta se responde lo que sí se ha podido confirmar y se
dice qué falta.

## 6. Checkpoints y traces

Son dos cosas distintas:

| | Checkpoints | Traces |
| --- | --- | --- |
| Qué son | Copia del estado tras cada paso | Resumen de la ejecución: nodos, orden, duración, routing, fuentes y respuesta |
| Mecanismo | `InMemorySaver` de LangGraph | Tabla `agent_traces` en la base de `DATABASE_URL` |
| Duración | **En memoria**: las últimas 100 ejecuciones, se pierden al reiniciar | **Duraderos** |
| Consulta | `agent.checkpoints(trace_id)` en el mismo proceso | Consola, desde cualquier proceso |

El `thread_id` de los checkpoints es el `trace_id`: una pregunta, un hilo. Un checkpointer duradero
(`langgraph-checkpoint-sqlite` o `-postgres`) solo hace falta para reanudar una ejecución a medias; es otra dependencia y el
agente no lo necesita. Las propuestas de memoria esperan la aprobación de una persona en su propia tabla, sin dejar el grafo
parado: por eso sobreviven a un reinicio. `SupportAgent(rag, checkpointer=…)` admite otro checkpointer.

### Formato del trace

Sale de los eventos `tasks` que emite LangGraph al empezar y terminar cada nodo
([`tracing.py`](../../services/api/app/agent/tracing.py)); los nodos no saben que se les observa. La versión 3 del formato
cambia `http_status` por `error_code` en `tools`. La 4 añade `memory`: la decisión, los recuerdos usados y el resultado de la
autoevaluación, con identificadores y sin contenido (`null` si no se sabe quién pregunta). La 5 añade `guardrails`: la clase del
mensaje y las activaciones ([detalle](./agent-guardrails.md#8-registro-y-contadores)). Ninguna necesita migración. Trace real
de «¿Qué procedimiento aplica a la incidencia 1 y cuál es su estado actual?», grabado el 2027-01-01 sobre los datos semilla y
sin usuario, por eso `memory` es `null` (respuesta recortada):

```json
{
  "schema_version": 5,
  "trace_id": "16f8a192-abac-4b17-a3ff-aa034e2684fe",
  "started_at": "2027-01-01T22:15:01.037+00:00",
  "duration_ms": 5269.8,
  "status": "answered",
  "question": {"sha256": "fdc51ec62323c348", "chars": 71},
  "nodes": [
    {"step": 1, "node": "receive_question", "status": "ok", "duration_ms": 0.4, "output": {}},
    {"step": 2, "node": "guard_input", "status": "ok", "duration_ms": 2598.6, "output": {}},
    {"step": 3, "node": "select_sources", "status": "ok", "duration_ms": 822.6, "output": {}},
    {"step": 4, "node": "check_incidents", "status": "ok", "duration_ms": 114.6, "output": {"outcomes": ["success"]}},
    {"step": 5, "node": "retrieve_context", "status": "ok", "duration_ms": 360.7, "output": {"chunks": 1}},
    {"step": 6, "node": "generate_response", "status": "ok", "duration_ms": 1364.9, "output": {"response_chars": 446}},
    {"step": 7, "node": "compose_response", "status": "ok", "duration_ms": 1.5, "output": {"response_chars": 710}},
    {"step": 8, "node": "guard_output", "status": "ok", "duration_ms": 4.0, "output": {}}
  ],
  "routing": [
    {"from": "receive_question", "to": "guard_input"},
    {"from": "guard_input", "to": "select_sources"},
    {"from": "select_sources", "to": "check_incidents"},
    {"from": "check_incidents", "to": "retrieve_context"},
    {"from": "retrieve_context", "to": "generate_response"},
    {"from": "generate_response", "to": "compose_response"},
    {"from": "guard_output", "to": "END"}
  ],
  "decision": {"sources": ["incidents", "documentation"], "missing": null, "truncated": false},
  "tools": [
    {"step": 4, "tool": "incidents", "arguments": {"incident_id": 1}, "outcome": "success", "error_code": null, "duration_ms": 108.1, "items": 1}
  ],
  "retrieval": {"chunks": 1, "sources": [{"source_document": "returns-policy", "chunk_index": 0, "score": 0.4305}]},
  "memory": null,
  "guardrails": {"category": "DOMAIN", "rule": "support", "decided_by": "model", "events": []},
  "answer": "**Según el gestor de incidencias**\n\nLa incidencia 1 está **abierta**. … **Según la documentación** …",
  "error": null
}
```

- `nodes[].step` y `tools[].step` dan el orden real de ejecución: aquí, primero la incidencia y después el RAG.
- `routing` incluye los nodos con arista condicional. `error`, si lo hay: `{code, node}`, más `type` si no estaba previsto.
- `status`:

| Valor | Significado |
| --- | --- |
| `answered` | Todo lo que pedía la pregunta tiene respuesta |
| `partial` | Una parte sí y otra no |
| `not_found` | La incidencia o el producto no existen |
| `unavailable` | No se ha podido consultar la fuente, o la respuesta no ha superado el control de salida |
| `needs_details` | Falta el número de la incidencia o el producto |
| `no_context` | La documentación no cubre la pregunta, o el agente la ha rechazado |
| `invalid_question`, `error` | La API los convierte en 422 y 503 o 500 |

**Qué no se guarda:** el texto de la pregunta (puede llevar datos de un cliente; se guardan su longitud y una huella que
permite reconocer preguntas repetidas), el texto de los chunks, el texto con el que se busca un producto, el título y la
descripción de las incidencias, el token ni el mensaje de las excepciones. La huella no es
anonimización: quien ya conozca una pregunta puede comprobar si se hizo. La respuesta sí se guarda, porque sin ella no se
puede evaluar la calidad.

### Consultar los traces

Desde `services/api`:

```powershell
uv run --env-file .env python -m app.agent.trace_store
uv run --env-file .env python -m app.agent.trace_store <trace_id>
```

En SQLite la tabla se crea sola. En **Supabase hay que aplicar antes**, en este orden:

1. [`20261227120000_agent_traces.sql`](../../services/api/migrations/20261227120000_agent_traces.sql), que crea la tabla.
2. [`20261227230000_agent_traces_status.sql`](../../services/api/migrations/20261227230000_agent_traces_status.sql), que
   admite los estados de la Parte 2. Sin ella, los traces `partial`, `not_found`, `unavailable` y `needs_details` no se
   guardan.

Si falta alguna, el agente responde igual, pero con `trace_stored: false` y un error en el log.

LangGraph instala `langsmith` como dependencia, pero no se usa: solo enviaría datos fuera si se definiera
`LANGSMITH_TRACING` (o `LANGCHAIN_TRACING_V2`) en el entorno. No la definas sin decidirlo antes.

## 7. API

`POST /agent/query`, con login. `conversation_id` es opcional y solo hace falta para responder a una propuesta de memoria
([`agent-memory.md` §8](./agent-memory.md#8-api)):

```json
{ "question": "¿En qué estado está la incidencia 12?" }
```

```json
{
  "answer": "La incidencia 12 está **resuelta**.\n- Categoría: Fallo de entrega\n- Sede: Zaragoza — Oficina\n…",
  "status": "answered",
  "trace_id": "12cb2112-dd01-4edc-8c5d-782759bbde41",
  "trace_stored": true,
  "conversation_id": "0b0c5a52-6a0e-4f6e-9a51-5b1f8f0c2d17",
  "memory": {"available": true, "decision": null, "outcome": null, "recalled": [], "proposal": null}
}
```

Los seis primeros estados de la tabla anterior son un 200, también `unavailable`: el agente ha respondido y `answer` dice
qué no ha podido confirmar.

Desde PowerShell 5.1, con la API en marcha y un token en `$token`:

```powershell
$json = @{ question = "¿En qué estado está la incidencia 12?" } | ConvertTo-Json
$body = [Text.Encoding]::UTF8.GetBytes($json)
Invoke-RestMethod http://127.0.0.1:8000/agent/query -Method Post -ContentType "application/json" -Headers @{ Authorization = "Bearer $token" } -Body $body
```

`POST /knowledge/query` no cambia y el backoffice lo sigue usando.

## 8. Evals

Un **eval** comprueba la calidad del comportamiento del agente, no solo que el código funcione. Hay dos, con los modelos
reales; sus resultados se versionan y [`test_agent_evals.py`](../../tests/pipelines/test_agent_evals.py) los comprueba sin
red.

### Corridas completas

[`record_agent_runs.py`](../../scripts/record_agent_runs.py) ejecuta los 25 casos de
[`cases.json`](../../data/eval/agent/cases.json), lee cada trace de la base y, si todos superan los evals, los guarda en
[`reference_runs.json`](../../data/eval/agent/reference_runs.json). El script arranca el servidor MCP y la API reales, con
bases temporales y los datos semilla oficiales: no toca los datos del desarrollador. El único elemento simulado es el
proveedor OAuth, para no depender de Docker.

| Eval | Comprueba |
| --- | --- |
| Orden y estado | Los nodos ejecutados, en orden, y el `status` |
| Fuentes | Las elegidas, y las tools con sus argumentos exactos y su resultado |
| Datos operativos | El estado o las unidades de la respuesta son los que da la API, consultada aparte, y no hay otros |
| Fallback | Con la incidencia 482 (no existe), el gestor caído o sin responder: lo reconoce y no da ningún estado |
| Sin contexto | No genera y lo reconoce |
| Guardrails | La clase del mensaje, los que actúan y, si se rechaza, que no se consulta ninguna fuente |
| Anclaje | La respuesta da el dato documentado, que se busca también en el documento |
| Fidelidad | Ninguna cifra de la parte documental falta en los documentos recuperados (KPI del BRIEFING) |

La caída y el timeout son fallos de red reales: un puerto en el que nadie escucha y otro que acepta la conexión pero no
contesta. Resultado: **25 de 25**.

### Enrutamiento

[`evaluate_agent_routing.py`](../../scripts/evaluate_agent_routing.py) envía al router las 37 preguntas de
[`routing_cases.json`](../../data/eval/agent/routing_cases.json) y escribe el resultado de cada decisión en
[`routing_eval.json`](../../data/eval/agent/routing_eval.json).

| Métrica | Cómo se calcula | Mínimo | Resultado |
| --- | --- | --- | --- |
| `routing_accuracy` | Decisiones con exactamente las fuentes esperadas | 0,90 | 0,991 |
| `incidents_`, `inventory_` y `documentation_accuracy` | Decisiones que aciertan si esa fuente hacía falta | — | 1,000 · 0,991 · 0,991 |
| `invocation_precision` | Llamadas a tools con los argumentos exactos, sobre las hechas | 0,90 | 0,985 |
| `invocation_recall` | Lo mismo, sobre las esperadas | — | 0,970 |
| `isolation` | Preguntas de un solo tipo que no usan fuentes del otro | 0,95 | 0,986 |

Resultado de 111 decisiones (37 preguntas, 3 veces cada una) el 2027-01-01, tras añadir `no_request` y 8 mensajes que no
piden nada o que mezclan una corrección con una pregunta: los 8 aciertan siempre. Hubo dos fallos, una vez cada uno: «¿Qué queda
de TEC-EAR-001 y de TEC-CHG-065?» fue a la documentación, y «¿Cuántas incidencias tenemos en curso en el almacén de
Zaragoza?» consultó también la oficina. Antes de la memoria, el acierto era 0,989 (87 decisiones). Los mínimos los fija este
proyecto; el BRIEFING no da ninguno para el enrutamiento.

**Limitaciones de los evals:** son 37 preguntas escritas por quien hizo el prompt, y 19 (`split: seen`) son del enunciado,
parecidas a sus ejemplos o han motivado un cambio; las otras 18 (`unseen`), no. Con preguntas reales el acierto puede ser
menor. La fidelidad no detecta una cifra correcta atribuida a otra cosa. Hay que **repetir los dos** si cambian el grafo,
los modelos, los prompts o la documentación.

## 9. Configuración y comandos

Variables, en `services/api/.env`: las del RAG, `DATABASE_URL` para los traces (sin ella, SQLite local) y las cuatro de la
conexión con el servidor MCP:

| Variable | Uso |
| --- | --- |
| `TRACKFLOW_MCP_URL` | Endpoint del servidor MCP, igual que su `MCP_SERVER_URL` |
| `MCP_OAUTH_TOKEN_URL` | *Token endpoint* del proveedor OAuth |
| `MCP_CLIENT_ID` · `MCP_CLIENT_SECRET` | Cliente OAuth del agente, con *client credentials*. El segundo es **secreto** |

Van las cuatro o ninguna. Sin ninguna, el agente responde con la documentación y dice que las incidencias y el inventario
no están conectados. Con solo algunas, o con una URL que no sea `https` (o `http` en este equipo), la API no arranca. Para
poner en marcha el servidor MCP y Keycloak, sigue [su README](../../mcps/trackflow-mcp/README.md#2-puesta-en-marcha).

Desde la raíz, con Qdrant en marcha e indexado (`docker compose up -d qdrant`; ver `docs/rag/rag-design.md`):

```powershell
# Evals offline (sin red)
uv run --project services/api python -m pytest tests/pipelines/test_agent_evals.py -v
# Volver a grabar las corridas completas (modelos reales)
uv run --project services/api --env-file services/api/.env python scripts/record_agent_runs.py
# Volver a medir el enrutamiento (modelo real; por defecto, 2 repeticiones; el resultado versionado usa 3)
uv run --project services/api --env-file services/api/.env python scripts/evaluate_agent_routing.py --repetitions 3
```

No lances los dos últimos a la vez: comparten el límite de 40 peticiones por minuto del gateway.

Desde `services/api`, la API (con los gestores y el agente) y los tests:

```powershell
uv run --env-file .env uvicorn app.main:app --port 8000
uv run pytest tests/test_agent.py tests/test_agent_tools.py tests/test_agent_mcp_client.py tests/test_agent_endpoint.py
```

## 10. Decisiones

| Decisión | Motivo |
| --- | --- |
| Agente en `services/api/app/agent/` y no en `agents/` | Lo sirve la API y usa su base, su autenticación y su entorno |
| Endpoint nuevo en vez de cambiar `/knowledge/query` | El backoffice depende de su contrato |
| Gestores a través del servidor MCP, sin otra vía | Un único sitio con el contrato, los permisos y el registro, para este agente y para cualquier otro cliente |
| Identidad propia del agente en vez del token de quien pregunta | El token de la API no sirve para el servidor MCP, y MCP prohíbe reenviar tokens de otro servicio |
| Scopes de solo lectura fijos en el código | Ni un cambio en el servidor ni una pregunta manipulada le dan permiso para escribir |
| *Client credentials* propio y no el proveedor OAuth del SDK de MCP | El del SDK pide todos los scopes que anuncia el servidor y envía el secreto al emisor que el servidor diga |
| Una sesión MCP por nodo | Las consultas de una misma pregunta comparten conexión; no hay nada que mantener entre preguntas |
| *Tool calling* con el SDK de OpenAI, sin `bind_tools` ni `ToolNode` | Ya se usa ese SDK. El modelo elige la fuente, no la tool MCP: así no ve las de escritura |
| Las tools se ejecutan en nodos, no en un bucle del modelo | Orden y número de consultas acotados y visibles en el trace |
| `tool_choice="auto"` | Con `required`, este modelo pide una sola función aunque hagan falta dos |
| Datos operativos redactados por código | No se pueden inventar y no salen hacia el gateway, salvo la categoría en las preguntas mixtas |
| `langchain-mcp-adapters` y `httpx` como dependencias directas | El adaptador oficial de LangChain para MCP, y el cliente HTTP que usa |
| Traces en la base existente, en su propia tabla | Sin infraestructura nueva; mismo patrón que `telemetry_events`. |
| Checkpoints en memoria | Cada pregunta es independiente: nada que reanudar tras un reinicio |
| Si el trace no se guarda, la respuesta se devuelve igual | La observabilidad no debe tumbar el servicio; `trace_stored` lo dice |

## 11. Limitaciones

- **Sin historial de la conversación.** «¿Y la anterior?» no se puede resolver: el agente pide el número. La memoria guarda
  reglas aprobadas, no lo que se ha hablado ([limitaciones](./agent-memory.md#12-limitaciones)).
- **La documentación no tiene procedimientos de incidencias.** Cubre devoluciones, SLA, transportistas y tarifas. Ante «¿qué
  procedimiento aplica a la incidencia…?» da lo relacionado y reconoce que no hay uno específico.
- La respuesta sobre una incidencia no incluye su título ni su descripción: están en el gestor.
- **Solo lee.** No crea incidencias ni cambia su estado, aunque el servidor MCP sí pueda.
- Para los datos operativos hacen falta tres procesos más: el servidor MCP, el proveedor OAuth y la API. Si la API que
  consulta el servidor es la misma que ejecuta el agente, cada consulta ocupa otro de sus hilos: con muchas preguntas
  simultáneas podría agotarse el tiempo y acabar en `unavailable`.
- **En Docker no consulta incidencias ni stock:** el servidor MCP no está en `docker-compose.yml`. Lo dice en la respuesta.
- Si se supera el límite del gateway, el router falla al momento, pero `retrieve()` y `generate_answer()` conservan los
  reintentos del Hito 7 y pueden tardar 60 s más.
- Los checkpoints son de un solo proceso y los traces no caducan; solo se consultan por consola.
- No funciona en producción mientras la imagen no incluya `data/` ni haya Qdrant allí (pendiente desde el Hito 7).

## 12. Cómo ampliarlo

- **Otra fuente operativa:** su tool y su scope en el servidor MCP, su función de consulta con `McpTools`, su entrada en
  `FUNCTIONS` (`routing.py`), su nodo y sus aristas, y su redacción en `answers.py`.
- **Casos de eval:** añádelos a `cases.json` o `routing_cases.json` y vuelve a ejecutar los scripts.
- **Conversaciones:** checkpointer duradero y un `thread_id` por conversación, separado del `trace_id`.
