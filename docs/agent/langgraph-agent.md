# Agente de soporte con LangGraph — Parte 1: migración y flujo del agente

Agente que responde al equipo Comercial de TrackFlow sobre SLA, devoluciones, transportistas y almacenamiento. Migra el
flujo de consulta del RAG ([`docs/rag/rag-design.md`](../rag/rag-design.md)) a un grafo de LangGraph **sin cambiar el
RAG**: los nodos llaman a las funciones que ya existían en [`data/pipelines/rag.py`](../../data/pipelines/rag.py).

Código: [`services/api/app/agent/`](../../services/api/app/agent/). Endpoint: `POST /agent/query`.

## 1. Qué aporta el grafo

`query()` compone en una línea `generate_answer(question, retrieve(question))`: funciona, pero desde fuera no se ve qué
decidió ni dónde falló, y añadir un paso obliga a reescribirla. El grafo separa cada paso en un **nodo** (una función
que recibe el estado y devuelve lo que cambia), hace explícitas las decisiones como **aristas condicionales** y deja
rastro de cada ejecución. La Parte 2 puede añadir nodos y tools sin tocar los existentes.

## 2. Grafo

```mermaid
graph TD
    START([START]) --> receive_question
    receive_question -. válida .-> retrieve_context
    receive_question -. inválida .-> handle_invalid_question
    retrieve_context -. con contexto .-> generate_response
    retrieve_context -. sin contexto .-> no_context_response
    retrieve_context -. error .-> END([END])
    generate_response --> END
    no_context_response --> END
    handle_invalid_question --> END
```

| Nodo | Responsabilidad | Llama a |
| --- | --- | --- |
| `receive_question` | Quita espacios, valida (texto, no vacía, ≤ 1.000 caracteres) e inicializa el estado | — |
| `handle_invalid_question` | Explica que la pregunta no es válida | — |
| `retrieve_context` | Recupera los chunks relevantes | `retrieve(question)` |
| `generate_response` | Redacta la respuesta con el contexto ya recuperado | `generate_answer(question, context)` |
| `no_context_response` | Reconoce que la documentación no cubre la pregunta, sin llamar al modelo | `NO_CONTEXT_ANSWER` del RAG |

**Routing** ([`graph.py`](../../services/api/app/agent/graph.py)): `route_after_receive` y `route_after_retrieval` son
funciones puras del estado. «Contexto suficiente» significa que `retrieve()` devuelve al menos un chunk: el umbral es el
suyo, 0,40 de similitud coseno, calibrado en el Hito 7. El agente no define otro.

### Estado

[`state.py`](../../services/api/app/agent/state.py): `question`, `context` (los chunks tal como los devuelve
`retrieve()`), `response` y `error` (un código, nunca el mensaje de la excepción). No hay historial de mensajes ni datos
de observabilidad. El identificador de la ejecución va en la configuración de LangGraph, no en el estado.

### Errores

| Situación | En el grafo | En la API |
| --- | --- | --- |
| Pregunta vacía | `error = invalid_question` | 422 |
| Qdrant o embeddings caídos | `retrieval_failed`, fin sin generar | 503 genérico |
| Modelo de generación caído | `generation_failed` | 503 genérico |
| Falta configuración | `not_configured` | 503 «no está configurado» |
| Excepción no prevista (bug) | Se propaga; el trace guarda el nodo y el tipo | 500 genérico |

### Compilación

`build_graph()` llama a `compile()` una vez por proceso, al arrancar la API (`init_agent()` en el *lifespan* de
`app/main.py`). Un grafo mal construido lanza `AgentBuildError` y la API no arranca. Si lo que falta es la carpeta
`data/` (la imagen de producción solo lleva `services/api/`), la API arranca y el agente responde 503, igual que
`/knowledge/query`.

## 3. Checkpoints y traces

Son dos cosas distintas:

| | Checkpoints | Traces |
| --- | --- | --- |
| Qué son | Copia del estado tras cada paso | Resumen de la ejecución: nodos, orden, duración, routing, fuentes y respuesta |
| Mecanismo | `InMemorySaver` de LangGraph | Tabla `agent_traces` en la base de `DATABASE_URL` |
| Duración | **En memoria**: las últimas 100 ejecuciones, se pierden al reiniciar | **Duraderos** |
| Consulta | `agent.checkpoints(trace_id)` en el mismo proceso | Consola, desde cualquier proceso |

El `thread_id` de los checkpoints es el `trace_id`: una pregunta, un hilo. Un checkpointer duradero
(`langgraph-checkpoint-sqlite` o `-postgres`) solo hace falta para reanudar conversaciones o esperar la aprobación de una
persona; es otra dependencia y se decide en la Parte 2. `SupportAgent(rag, checkpointer=…)` ya lo admite.

### Formato del trace

Sale de los eventos `tasks` que emite LangGraph al empezar y terminar cada nodo
([`tracing.py`](../../services/api/app/agent/tracing.py)); los nodos no saben que se les observa. Trace real de «¿Cuál es
la tarifa estándar de almacenamiento en Zaragoza?», enviada por HTTP el 2026-12-27 y leído después de parar la API:

```json
{
  "schema_version": 1,
  "trace_id": "117edbce-be84-4972-a2b3-9a47a95bf9fa",
  "started_at": "2026-12-27T12:32:32.394+00:00",
  "duration_ms": 1734.6,
  "status": "answered",
  "question": { "sha256": "04779bc3fcfdf33c", "chars": 58 },
  "nodes": [
    { "step": 1, "node": "receive_question", "status": "ok", "duration_ms": 1.0, "output": {} },
    { "step": 2, "node": "retrieve_context", "status": "ok", "duration_ms": 997.1, "output": { "chunks": 3 } },
    { "step": 3, "node": "generate_response", "status": "ok", "duration_ms": 726.9, "output": { "response_chars": 123 } }
  ],
  "routing": [
    { "from": "receive_question", "to": "retrieve_context" },
    { "from": "retrieve_context", "to": "generate_response" }
  ],
  "retrieval": {
    "chunks": 3,
    "sources": [
      { "source_document": "storage-pricing", "chunk_index": 0, "score": 0.5819 },
      { "source_document": "carrier-coverage", "chunk_index": 1, "score": 0.4497 },
      { "source_document": "storage-pricing", "chunk_index": 2, "score": 0.4406 }
    ]
  },
  "answer": "La tarifa estándar de almacenamiento en Zaragoza es **16 EUR por metro cúbico al mes**.  \nFuente: Tarifas de Almacenamiento",
  "error": null
}
```

`status`: `answered`, `no_context`, `invalid_question` o `error`. `routing` solo incluye los nodos con arista
condicional. `error`, si lo hay: `{code, node}`, más `type` si fue una excepción no prevista.

**Qué no se guarda:** el texto de la pregunta (puede llevar datos de un cliente; se guardan su longitud y una huella que
permite reconocer preguntas repetidas), el texto de los chunks ni el mensaje de las excepciones. La huella no es
anonimización: quien ya conozca una pregunta puede comprobar si se hizo. La respuesta sí se guarda, porque sin ella no se
puede evaluar la calidad.

### Consultar los traces

Desde `services/api`:

```powershell
uv run --env-file .env python -m app.agent.trace_store
uv run --env-file .env python -m app.agent.trace_store <trace_id>
```

En SQLite la tabla se crea sola. En **Supabase hay que aplicar antes**
[`20261227120000_agent_traces.sql`](../../services/api/migrations/20261227120000_agent_traces.sql); sin ella el agente
responde igual, pero con `trace_stored: false` y un error en el log.

LangGraph instala `langsmith` como dependencia, pero no se usa: solo enviaría datos fuera si se definiera
`LANGSMITH_TRACING` (o `LANGCHAIN_TRACING_V2`) en el entorno. No la definas sin decidirlo antes.

## 4. API

`POST /agent/query`, con login:

```json
{ "question": "¿Cuál es la tarifa estándar de almacenamiento en Zaragoza?" }
```

```json
{
  "answer": "La tarifa estándar de almacenamiento en Zaragoza es **16 EUR por metro cúbico al mes**.  \nFuente: Tarifas de Almacenamiento",
  "status": "answered",
  "trace_id": "117edbce-be84-4972-a2b3-9a47a95bf9fa",
  "trace_stored": true
}
```

Desde PowerShell 5.1, con la API en marcha y un token en `$token`:

```powershell
$json = @{ question = "¿Cuál es la tarifa estándar de almacenamiento en Zaragoza?" } | ConvertTo-Json
$body = [Text.Encoding]::UTF8.GetBytes($json)
Invoke-RestMethod http://127.0.0.1:8000/agent/query -Method Post -ContentType "application/json" -Headers @{ Authorization = "Bearer $token" } -Body $body
```

`POST /knowledge/query` no cambia y el backoffice lo sigue usando.

## 5. Evals

Un **eval** comprueba la calidad del comportamiento del agente, no solo que el código funcione. Aquí se separan tres
pasos:

1. **Generar** corridas reales: [`scripts/record_agent_runs.py`](../../scripts/record_agent_runs.py) ejecuta los casos
   de [`cases.json`](../../data/eval/agent/cases.json) con Qdrant y los modelos reales.
2. **Persistir** el trace: el script lo lee de la base donde ha quedado guardado y, si todos superan los evals, los
   exporta a [`reference_runs.json`](../../data/eval/agent/reference_runs.json).
3. **Evaluar offline**: [`tests/pipelines/test_agent_evals.py`](../../tests/pipelines/test_agent_evals.py) lee ese
   fichero, sin red ni LLM.

| Eval | Comprueba |
| --- | --- |
| 1. Orden | Recepción → recuperación → generación, según el trace |
| 2. Sin contexto | Cero chunks, pasa por `no_context_response`, no genera y lo reconoce en la respuesta |
| 3. Anclaje | La respuesta da el dato documentado (30 días de devolución; compensación del 5 %), se recuperó de su documento y no lo contradice. El dato se busca también en el documento: si la política cambia, el eval falla |
| 4. Pregunta vacía | No llega a recuperación |

Otros tests alteran un trace correcto (orden cambiado, «130 días», respuesta inventada…) y comprueban que cada eval lo
detecta. Los evals offline juzgan corridas ya grabadas: hay que **volver a grabarlas** si cambian el grafo, los modelos,
el prompt o la documentación.

## 6. Comandos

Desde la raíz, con Qdrant en marcha e indexado (`docker compose up -d qdrant`; ver `docs/rag/rag-design.md`):

```powershell
# Evals offline (sin red)
uv run --project services/api python -m pytest tests/pipelines/test_agent_evals.py -v
# Todos los tests de pipelines, RAG incluido
uv run --project services/api python -m pytest tests/pipelines
# Volver a grabar las corridas de referencia (usa los modelos reales)
uv run --project services/api --env-file services/api/.env python scripts/record_agent_runs.py
```

Desde `services/api`, los tests del grafo y del endpoint:

```powershell
uv run pytest tests/test_agent.py tests/test_agent_endpoint.py
```

**Variables de entorno:** las del RAG (`GEEKS_LLM_API_KEY`, `GEEKS_LLM_BASE_URL`, `RAG_EMBEDDING_MODEL`,
`RAG_GENERATION_MODEL`, `QDRANT_URL`) y `DATABASE_URL` para los traces (sin ella, SQLite local). El agente no añade
ninguna.

## 7. Decisiones

| Decisión | Motivo |
| --- | --- |
| Agente en `services/api/app/agent/` y no en `agents/` | Lo sirve la API y usa su base, su autenticación y su entorno |
| Endpoint nuevo en vez de cambiar `/knowledge/query` | El backoffice depende de su contrato |
| Traces en la base existente, en su propia tabla | Sin infraestructura ni dependencias nuevas; mismo patrón que `telemetry_events` y `task_dead_letters` |
| Checkpoints en memoria | Cada pregunta es independiente: nada que reanudar tras un reinicio |
| Si el trace no se guarda, la respuesta se devuelve igual | La observabilidad no debe tumbar el servicio; `trace_stored` lo dice |
| La pregunta vacía la rechaza el grafo, no Pydantic | La regla vive en un solo sitio y deja trace |
| Carga del RAG movida de `routes/knowledge.py` a `app/rag_pipeline.py` | La comparten los dos endpoints; el comportamiento no cambia |

## 8. Limitaciones

- Sin memoria de conversación: cada pregunta es independiente.
- `status: answered` significa que hubo contexto y el modelo respondió. Si los chunks eran parecidos pero no contenían el
  dato, la propia respuesta lo dice y el estado sigue siendo `answered`.
- Los checkpoints son de un solo proceso: con varios workers, cada uno tiene los suyos.
- Los traces no caducan ni hay endpoint para consultarlos: solo la consola.
- Los evals cubren cuatro casos. El anclaje se comprueba por el dato literal, no por el sentido de toda la respuesta.
- No funciona en producción mientras la imagen no incluya `data/` ni haya Qdrant allí (pendiente desde el Hito 7).

## 9. Puntos de extensión para la Parte 2

- **Nodo nuevo:** una función en `nodes.py` y su `add_node` en `graph.py`. El trace lo recoge sin cambios.
- **Tool:** se llama desde un nodo; si necesita datos de otro nodo, se añade la clave al estado.
- **Decisión nueva:** una función pura y `add_conditional_edges` con sus destinos. El campo `routing` la incluye sola.
- **Estado:** añade la clave a `AgentState` e inicialízala en `receive_question`.
- **Evals:** un caso en `cases.json`, su evaluador en
  [`data/process/agent_evaluation.py`](../../data/process/agent_evaluation.py) si hace falta, y volver a grabar.
- **Conversaciones:** checkpointer duradero y un `thread_id` por conversación, separado del `trace_id`.
