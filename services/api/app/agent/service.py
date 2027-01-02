"""El agente listo para usar: grafo compilado, checkpointer y traces. Un único agente por proceso (`get_agent()`)."""

import logging
import threading
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import StateSnapshot

from app.agent.graph import AgentBuildError, build_graph
from app.agent.guardrails.nodes import AgentGuard
from app.agent.mcp_client import McpSettings, McpTools
from app.agent.memory.nodes import AgentContext, AgentMemory, MemoryTurn, new_turn
from app.agent.memory.sql_store import SqlMemoryStore
from app.agent.nodes import Router
from app.agent.routing import SourceRouter
from app.agent.state import AgentState
from app.agent.trace_store import TraceStorageError, save_trace
from app.agent.tracing import RunStatus, TraceRecorder
from app.rag_pipeline import load_rag_pipeline

__all__ = ["AgentBuildError", "AgentRun", "AgentUnavailable", "SupportAgent", "get_agent", "init_agent"]

logger = logging.getLogger("trackflow.agent")

# Los checkpoints viven en memoria: sin límite, el proceso crecería con cada pregunta.
MAX_THREADS_IN_MEMORY = 100


class AgentUnavailable(RuntimeError):
    """El pipeline RAG (`data/`) no está en este despliegue: no hay agente, pero el resto de la API funciona."""


@dataclass(frozen=True)
class AgentRun:
    trace_id: str
    status: RunStatus
    answer: str | None
    error: str | None
    trace_stored: bool
    # Solo si se ha dicho quién pregunta.
    conversation_id: str | None = None
    memory: MemoryTurn | None = None


class SupportAgent:
    """Ejecuta el grafo. `trace_id` es también el `thread_id` de los checkpoints: una pregunta, un hilo.

    Sin `checkpointer` usa `InMemorySaver`: los checkpoints permiten inspeccionar las últimas ejecuciones, pero **se
    pierden al reiniciar**. Lo duradero es el trace. Con un checkpointer propio, su retención es cosa de quien lo pasa.
    """

    def __init__(
        self,
        rag: Any,
        checkpointer: BaseCheckpointSaver | None = None,
        *,
        router: Router | None = None,
        mcp: McpTools | None = None,
        memory: AgentMemory | None = None,
        guard: AgentGuard | None = None,
    ) -> None:
        self._checkpointer = checkpointer or InMemorySaver()
        self._threads: deque[str] | None = deque() if checkpointer is None else None
        self._threads_lock = threading.Lock()
        self.graph = build_graph(
            rag,
            router or SourceRouter(rag),
            mcp or McpTools(McpSettings.from_env()),
            self._checkpointer,
            memory or AgentMemory.with_model(rag, SqlMemoryStore()),
            guard or AgentGuard.with_model(rag),
        )
        self._conditional_nodes = {edge.source for edge in self.graph.get_graph().edges if edge.conditional}

    def ask(
        self, question: str, *, user_id: str | None = None, conversation_id: str | None = None
    ) -> AgentRun:
        """Una ejecución completa. Los fallos previstos salen en `status`/`error`; los imprevistos se relanzan.

        En los dos casos se guarda el trace. Si no se puede guardar, la respuesta no se pierde: `trace_stored=False`.

        `user_id` es el usuario **autenticado**: lo pone quien llama, nunca el texto de la pregunta. Sin él no hay memoria.
        `conversation_id` une una propuesta de memoria con la respuesta del usuario; sin él empieza una conversación.
        """
        trace_id = str(uuid.uuid4())
        if user_id:
            conversation_id = conversation_id or str(uuid.uuid4())
            context = AgentContext(trace_id=trace_id, user_id=user_id, conversation_id=conversation_id)
            start: AgentState = {"question": question, "memory": new_turn()}
        else:
            conversation_id = None
            context = AgentContext(trace_id=trace_id)
            start = {"question": question}
        recorder = TraceRecorder(trace_id, question, self._conditional_nodes)
        state: AgentState = {}
        try:
            for mode, payload in self.graph.stream(
                start,
                self._config(trace_id),
                context=context,
                stream_mode=["tasks", "values"],
            ):
                if mode == "tasks":
                    recorder.on_task(payload)
                else:
                    state = payload
        except Exception as error:
            self._store(recorder.finish(state, exception=error))
            raise
        finally:
            self._forget_old_threads(trace_id)
        trace = recorder.finish(state)
        stored = self._store(trace)
        return AgentRun(
            trace_id=trace_id,
            status=trace["status"],
            answer=trace["answer"],
            error=state.get("error"),
            trace_stored=stored,
            conversation_id=conversation_id,
            memory=state.get("memory"),
        )

    def checkpoints(self, trace_id: str) -> list[StateSnapshot]:
        """Snapshots del estado de una ejecución, del primero al último (vacío si ya no están en memoria)."""
        return list(self.graph.get_state_history(self._config(trace_id)))[::-1]

    @staticmethod
    def _config(trace_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": trace_id}}

    @staticmethod
    def _store(trace: dict[str, Any]) -> bool:
        path = " > ".join(node["node"] for node in trace["nodes"])
        logger.info("Agente: trace=%s %s %.0f ms %s", trace["trace_id"], trace["status"], trace["duration_ms"], path)
        for event in trace["guardrails"]["events"] if trace["guardrails"] else ():
            logger.warning(
                "Guardrail: trace=%s %s category=%s action=%s rule=%s at=%s",
                trace["trace_id"],
                event["guardrail"],
                event["category"],
                event["action"],
                event["rule"],
                event["at"],
            )
        try:
            save_trace(trace)
        except TraceStorageError as error:
            logger.error("Agente: no se ha podido guardar el trace %s: %s", trace["trace_id"], error)
            return False
        return True

    def _forget_old_threads(self, trace_id: str) -> None:
        if self._threads is None:
            return
        with self._threads_lock:
            self._threads.append(trace_id)
            expired = self._threads.popleft() if len(self._threads) > MAX_THREADS_IN_MEMORY else None
        if expired:
            self._checkpointer.delete_thread(expired)


_agent: SupportAgent | None = None
_agent_lock = threading.Lock()


def get_agent() -> SupportAgent:
    """El agente del proceso. El grafo se compila una sola vez (al arrancar la API, ver `app/main.py`)."""
    global _agent
    with _agent_lock:
        if _agent is None:
            rag = load_rag_pipeline()
            if rag is None:
                raise AgentUnavailable("El pipeline RAG no está en este despliegue")
            _agent = SupportAgent(rag)
        return _agent


def init_agent() -> None:
    """Compila el grafo al arrancar. Un grafo mal construido (`AgentBuildError`) impide arrancar la API."""
    try:
        get_agent()
    except AgentUnavailable as error:
        logger.warning("Agente de soporte desactivado: %s", error)
