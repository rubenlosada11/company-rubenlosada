"""Trace de una ejecución del agente, a partir de los eventos `tasks` que emite el propio LangGraph.

LangGraph emite un evento al empezar cada nodo y otro al terminar (con su resultado o su error): de ahí salen el orden,
las duraciones y las decisiones de routing, sin instrumentar los nodos.

El trace no guarda el texto de la pregunta (puede llevar datos de un cliente), solo su huella y su longitud; ni el
texto de los chunks, solo de dónde salen y su puntuación; ni el texto con el que se busca un producto o la parte
documental de la pregunta; ni el token; ni el mensaje de las excepciones, solo su tipo. De la memoria guarda lo que ha
pasado y los identificadores; el contenido está en sus propias tablas. De los guardrails, qué regla ha actuado y cuándo; ni el
texto que la ha activado ni la respuesta que se ha rechazado.
"""

import hashlib
import time
from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from typing import Any, Literal

from app.agent.guardrails.models import refused
from app.agent.mcp_client import FAILURES
from app.agent.state import AgentState

# 2 (Parte 2): añade `decision` y `tools`, y los estados `partial`, `not_found`, `unavailable` y `needs_details`.
# 3 (servidor MCP): en `tools`, `error_code` sustituye a `http_status`.
# 4 (memoria): añade `memory`.
# 5 (guardrails): añade `guardrails`.
SCHEMA_VERSION = 5

RunStatus = Literal[
    "answered",  # todo lo que pedía la pregunta tiene respuesta
    "partial",  # una parte sí y otra no
    "not_found",  # la fuente ha respondido que la incidencia o el producto no existen
    "unavailable",  # no se ha podido consultar la fuente: la respuesta lo dice
    "needs_details",  # falta el número de la incidencia o el producto
    "no_context",
    "invalid_question",
    "error",
]

# Argumentos de las tools que van al trace: identificadores y valores cerrados. El texto libre (`product`) no.
SAFE_ARGUMENTS = frozenset(
    {"incident_id", "status", "category", "origin", "branch", "product_id", "sku", "warehouse"}
)


def question_fingerprint(question: str) -> str:
    """Identificador de la pregunta: permite reconocer la misma pregunta en varios traces sin guardarla."""
    return hashlib.sha256(question.strip().encode("utf-8")).hexdigest()[:16]


def run_status(state: AgentState) -> RunStatus:
    if state.get("error") == "invalid_question":
        return "invalid_question"
    if not state.get("response"):
        return "error"
    parts = _part_statuses(state)
    if parts <= {"answered"}:  # vacío: el mensaje no pedía nada
        return "answered"
    if "answered" in parts:
        return "partial"
    # Nada respondido: manda lo que impide confirmarlo.
    return next(status for status in ("unavailable", "needs_details", "not_found", "no_context") if status in parts)


def _part_statuses(state: AgentState) -> set[RunStatus]:
    """Resultado de cada cosa que pedía la pregunta.

    Sin estados propios de los guardrails: la restricción de `agent_traces` en PostgreSQL y el contrato de la API son los de
    siempre, y lo que ha pasado está en `guardrails`.
    """
    plan = state.get("plan")
    memory = state.get("memory")
    guard = state.get("guard")
    parts: set[RunStatus] = set()
    if refused(guard):
        return {"no_context"}
    if memory and (memory["decision"] not in (None, "UNRELATED") or memory["recalled"]):
        parts.add("answered")
    if guard and guard["replaced"]:
        return parts | {"unavailable"}
    if plan is None:
        # Solo respondía a una propuesta de memoria o, con error, no se ha podido seguir con lo demás.
        return parts | {"unavailable"} if state.get("error") else parts
    for result in state["tool_results"]:
        if result["outcome"] in FAILURES:
            parts.add("unavailable")
        else:
            parts.add("not_found" if result["outcome"] == "not_found" else "answered")
    if plan["documentation"]:
        if state.get("error"):
            parts.add("unavailable")
        else:
            parts.add("answered" if state.get("context") else "no_context")
    if plan["missing"]:
        parts.add("needs_details")
    return parts


def _decision(state: AgentState) -> dict[str, Any] | None:
    """Fuentes elegidas por el router (`None` si no llegó a decidir)."""
    plan = state.get("plan")
    if not plan:
        return None
    sources = [source for source in ("incidents", "inventory", "documentation") if plan[source]]
    return {"sources": sources, "missing": plan["missing"], "truncated": plan["truncated"]}


def _tool_summary(step: int, result: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "step": step,
        "tool": result["tool"],
        "arguments": {name: value for name, value in result["arguments"].items() if name in SAFE_ARGUMENTS},
        "outcome": result["outcome"],
        "error_code": result["error_code"],
        "duration_ms": result["duration_ms"],
        "items": result["total"],
    }


def _memory_summary(state: AgentState) -> dict[str, Any] | None:
    """Qué ha pasado con la memoria, sin su contenido (`None` si no se sabía quién preguntaba)."""
    turn = state.get("memory")
    if not turn:
        return None
    return {
        "available": turn["available"],
        "decision": turn["decision"],
        "outcome": turn["outcome"],
        "recalled": [item["id"] for item in turn["recalled"]],
        "evaluation": turn["evaluation"],
        "violations": turn["violations"],
        "proposal_id": turn["proposal"]["id"] if turn["proposal"] else None,
    }


def _guardrails_summary(state: AgentState) -> dict[str, Any] | None:
    """Cómo se ha clasificado el mensaje y qué guardrails han actuado (`None` si no se llegó a clasificar)."""
    guard = state.get("guard")
    if not guard:
        return None
    return {name: guard[name] for name in ("category", "rule", "decided_by", "events")}


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def _output_summary(result: Mapping[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    if result.get("context"):
        summary["chunks"] = len(result["context"])
    if result.get("tool_results"):
        summary["outcomes"] = [item["outcome"] for item in result["tool_results"]]
    if result.get("response"):
        summary["response_chars"] = len(result["response"])
    if result.get("error"):
        summary["error"] = result["error"]
    return summary


class TraceRecorder:
    """Acumula los eventos de una ejecución. `conditional_nodes`: nodos de los que sale una arista condicional."""

    def __init__(self, trace_id: str, question: str, conditional_nodes: Collection[str]) -> None:
        self._trace_id = trace_id
        self._question = question
        self._conditional_nodes = conditional_nodes
        self._started_at = datetime.now(UTC)
        self._start = time.perf_counter()
        self._node_starts: dict[str, float] = {}
        self._nodes: dict[str, dict[str, Any]] = {}
        self._retrieval: dict[str, Any] | None = None
        self._tools: list[dict[str, Any]] = []

    def on_task(self, event: Mapping[str, Any]) -> None:
        """Evento `tasks`: con `triggers` al empezar el nodo; con `result` y `error` al terminar."""
        task_id = event["id"]
        if "triggers" in event:
            self._node_starts[task_id] = time.perf_counter()
            self._nodes[task_id] = {"step": len(self._nodes) + 1, "node": event["name"], "status": "running"}
            return
        node = self._nodes[task_id]
        result = event.get("result") or {}
        failed = event.get("error") is not None or result.get("error") not in (None, "invalid_question")
        node["status"] = "error" if failed else "ok"
        node["duration_ms"] = _elapsed_ms(self._node_starts[task_id])
        # `tool_results` acumula las consultas de los nodos anteriores: aquí solo cuentan las de este.
        results = (result.get("tool_results") or [])[len(self._tools) :]
        if any(item["outcome"] in FAILURES for item in results):
            node["status"] = "error"
        node["output"] = _output_summary({**result, "tool_results": results})
        self._tools += [_tool_summary(node["step"], item) for item in results]
        if "context" in result and event["name"] == "retrieve_context":
            self._retrieval = {
                "chunks": len(result["context"]),
                "sources": [
                    {
                        "source_document": chunk.get("source_document"),
                        "chunk_index": chunk.get("chunk_index"),
                        "score": round(chunk["score"], 4) if "score" in chunk else None,
                    }
                    for chunk in result["context"]
                ],
            }

    def finish(self, state: AgentState, exception: Exception | None = None) -> dict[str, Any]:
        """El trace completo, serializable en JSON. `exception`: error no previsto que ha interrumpido el grafo."""
        nodes = list(self._nodes.values())
        for node in nodes:
            if node["status"] == "running":
                node["status"] = "error"

        error = None
        if exception is not None:
            failed = next((node["node"] for node in nodes if node["status"] == "error"), None)
            error = {"code": "unexpected_error", "node": failed, "type": type(exception).__name__}
        elif state.get("error"):
            # El último nodo que lo ha puesto en el estado.
            failed = next((node["node"] for node in reversed(nodes) if "error" in node.get("output", {})), None)
            error = {"code": state["error"], "node": failed}

        routing = [
            {"from": node["node"], "to": nodes[index + 1]["node"] if index + 1 < len(nodes) else "END"}
            for index, node in enumerate(nodes)
            if node["node"] in self._conditional_nodes
            and not (exception is not None and index + 1 == len(nodes))  # interrumpido: no llegó a decidir
        ]
        return {
            "schema_version": SCHEMA_VERSION,
            "trace_id": self._trace_id,
            "started_at": self._started_at.isoformat(timespec="milliseconds"),
            "duration_ms": _elapsed_ms(self._start),
            "status": "error" if exception is not None else run_status(state),
            "question": {"sha256": question_fingerprint(self._question), "chars": len(self._question.strip())},
            "nodes": nodes,
            "routing": routing,
            "decision": _decision(state),
            "tools": self._tools,
            "retrieval": self._retrieval,
            "memory": _memory_summary(state),
            "guardrails": _guardrails_summary(state),
            "answer": state.get("response") if exception is None else None,
            "error": error,
        }
