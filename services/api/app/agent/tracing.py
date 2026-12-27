"""Trace de una ejecución del agente, a partir de los eventos `tasks` que emite el propio LangGraph.

LangGraph emite un evento al empezar cada nodo y otro al terminar (con su resultado o su error): de ahí salen el orden,
las duraciones y las decisiones de routing, sin instrumentar los nodos.

El trace no guarda el texto de la pregunta (puede llevar datos de un cliente), solo su huella y su longitud; ni el
texto de los chunks, solo de dónde salen y su puntuación; ni el mensaje de las excepciones, solo su tipo.
"""

import hashlib
import time
from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from typing import Any, Literal

from app.agent.state import AgentState

SCHEMA_VERSION = 1

RunStatus = Literal["answered", "no_context", "invalid_question", "error"]


def question_fingerprint(question: str) -> str:
    """Identificador de la pregunta: permite reconocer la misma pregunta en varios traces sin guardarla."""
    return hashlib.sha256(question.strip().encode("utf-8")).hexdigest()[:16]


def run_status(state: AgentState) -> RunStatus:
    if state.get("error") == "invalid_question":
        return "invalid_question"
    if state.get("error") or not state.get("response"):
        return "error"
    return "answered" if state.get("context") else "no_context"


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def _output_summary(result: Mapping[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    if result.get("context"):
        summary["chunks"] = len(result["context"])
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
        node["output"] = _output_summary(result)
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
            "retrieval": self._retrieval,
            "answer": state.get("response") if exception is None else None,
            "error": error,
        }
