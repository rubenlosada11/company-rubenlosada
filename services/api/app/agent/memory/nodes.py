"""Nodos de memoria del grafo. Solo se ejecutan si se sabe quién pregunta (`AgentContext.user_id`).

    resolve_proposal → recall_memories → (el resto del grafo) → self_evaluate → finalize_response

La identidad llega en el contexto de ejecución, que pone la API a partir del token: no está en el estado ni la ve el modelo.
Si el almacén o el modelo fallan, la respuesta del agente no se pierde: se queda sin memoria y lo dice.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, TypedDict

from langgraph.runtime import Runtime

from app.agent.memory import messages, policy
from app.agent.memory.decisions import DecisionClassifier, UserDecision
from app.agent.memory.evaluation import EvaluationOutcome, SelfEvaluation, SelfEvaluator, build_draft, review
from app.agent.memory.models import DecisionKind, Memory, MemoryDecision, MemoryProposal
from app.agent.memory.store import MemoryFull, MemoryStorageError, MemoryStore, PendingProposalExists, rank
from app.agent.memory.structured import MemoryModelError

logger = logging.getLogger("trackflow.agent")

# Recuerdos parecidos que se dan a la autoevaluación para que no repita ninguno.
MAX_RELATED = 5


@dataclass(frozen=True)
class AgentContext:
    """Quién pregunta y desde dónde. Sin `user_id` no hay memoria."""

    trace_id: str
    user_id: str | None = None
    conversation_id: str | None = None


class MemoryTurn(TypedDict):
    """Lo que ha pasado con la memoria en esta pregunta."""

    # `False` si el almacén ha fallado: no se vuelve a intentar en la misma pregunta.
    available: bool
    decision: str | None
    outcome: str | None
    # Qué se le dice al usuario sobre la propuesta que tenía pendiente.
    notice: str | None
    # El mensaje solo respondía a la propuesta: no hay nada más que contestar.
    decision_only: bool
    recalled: list[dict[str, Any]]
    evaluation: str | None
    violations: list[str]
    proposal: dict[str, Any] | None
    # Explicación para quien ha pedido recordar algo que no se ha propuesto.
    note: str | None


def new_turn() -> MemoryTurn:
    return {
        "available": True,
        "decision": None,
        "outcome": None,
        "notice": None,
        "decision_only": False,
        "recalled": [],
        "evaluation": None,
        "violations": [],
        "proposal": None,
        "note": None,
    }


@dataclass(frozen=True)
class AgentMemory:
    """Lo que necesitan los nodos. `classify` y `evaluate` llaman al modelo; los tests los sustituyen."""

    store: MemoryStore
    classify: Callable[[str, MemoryProposal], UserDecision]
    evaluate: Callable[[str, str | None, Sequence[Memory], datetime], SelfEvaluation]
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    @classmethod
    def with_model(cls, rag: Any, store: MemoryStore) -> "AgentMemory":
        return cls(store=store, classify=DecisionClassifier(rag), evaluate=SelfEvaluator(rag))


def _unavailable(turn: MemoryTurn, error: MemoryStorageError, node: str) -> MemoryTurn:
    logger.error("Memoria: fallo del almacén en %s: %s", node, error)
    return {**turn, "available": False, "notice": turn["notice"] or messages.UNAVAILABLE}


def _proposal_view(proposal: MemoryProposal, current: str | None) -> dict[str, Any]:
    return {
        "id": proposal.id,
        "operation": proposal.operation.value,
        "category": proposal.category.value,
        "content": proposal.content,
        "current": current,
        "expires_at": proposal.expires_at.isoformat(),
    }


# --- 1. La propuesta pendiente -----------------------------------------------------------------------------------------


def make_resolve_proposal(memory: AgentMemory) -> Callable[..., dict[str, Any]]:
    def resolve_proposal(state: dict[str, Any], runtime: Runtime[AgentContext]) -> dict[str, Any]:
        """Antes que nada, lo que estaba pendiente. Solo aquí, y solo con un `APPROVE`, se guarda un recuerdo."""
        context, turn = runtime.context, state["memory"]
        try:
            lookup = memory.store.get_pending_proposal(context.user_id, context.conversation_id)
        except MemoryStorageError as error:
            return {"memory": _unavailable(turn, error, "resolve_proposal")}
        if lookup.expired:
            return {
                "memory": {
                    **turn,
                    "decision": DecisionKind.EXPIRED.value,
                    "outcome": "expired",
                    "notice": messages.expired(lookup.expired.content),
                }
            }
        if lookup.pending is None:
            return {"memory": turn}
        try:
            decision = memory.classify(state["question"], lookup.pending)
        except MemoryModelError as error:
            # Un fallo técnico no es una decisión: la propuesta sigue pendiente y el usuario puede repetir el mensaje.
            logger.error("Memoria: no se ha podido clasificar la decisión: %s", error)
            return {"error": "decision_failed"}
        try:
            changes = _apply(memory, context, lookup.pending, decision, state["question"])
        except MemoryStorageError as error:
            approving = decision.kind is DecisionKind.APPROVE
            turn = {**turn, "notice": messages.WRITE_UNKNOWN if approving else None}
            changes = {**_unavailable(turn, error, "resolve_proposal"), "outcome": "failed"}
        changes["decision"] = decision.kind.value
        changes["decision_only"] = decision.new_request is None
        return {"memory": {**turn, **changes}, "question": decision.new_request or state["question"]}

    return resolve_proposal


def _apply(
    memory: AgentMemory, context: AgentContext, proposal: MemoryProposal, decision: UserDecision, message: str
) -> dict[str, Any]:
    def record(reasons: Sequence[str] = ()) -> MemoryDecision:
        return MemoryDecision(
            proposal_id=proposal.id,
            user_id=context.user_id,
            conversation_id=context.conversation_id,
            trace_id=context.trace_id,
            kind=decision.kind,
            reasons=[*decision.reasons, *reasons],
        )

    if decision.kind is DecisionKind.APPROVE:
        result = memory.store.commit_memory(record())
        if result.memory is not None:
            repeated = result.outcome == "already_committed"
            notice = messages.committed(result.memory.content, result.memory.expires_at, repeated)
        else:
            notice = {
                "expired": messages.expired(proposal.content),
                "not_pending": messages.NOT_PENDING,
                "conflict": messages.CONFLICT,
                "failed": messages.WRITE_FAILED,
            }[result.outcome]
        return {"outcome": result.outcome, "notice": notice}

    if decision.kind is DecisionKind.EDIT:
        return _apply_edit(memory, proposal, decision, message, record)

    memory.store.resolve_proposal(record())
    if decision.kind is DecisionKind.REJECT:
        return {"outcome": "rejected", "notice": messages.REJECTED}
    # Si ha cambiado de tema no se le interrumpe: no ha pedido guardar nada.
    notice = messages.AMBIGUOUS if decision.kind is DecisionKind.AMBIGUOUS else None
    return {"outcome": "discarded", "notice": notice}


def _apply_edit(
    memory: AgentMemory,
    proposal: MemoryProposal,
    decision: UserDecision,
    message: str,
    record: Callable[..., MemoryDecision],
) -> dict[str, Any]:
    """La nueva versión es otra propuesta: pasa la misma política y necesita su propia aprobación."""
    memories = {item.memory_key: item for item in memory.store.list_memories(proposal.user_id)}
    edited = decision.edited
    if policy.is_grounded(edited.content, decision.quote, message, proposal.content, memory.clock()):
        target = next((item for item in memories.values() if item.id == proposal.target_memory_id), None)
        outcome = build_draft(edited, edited.content, decision.quote, proposal.justification, memories.get, target)
    else:
        outcome = EvaluationOutcome(verdict="not_grounded")
    if outcome.draft is None:
        reasons = outcome.violations or [outcome.verdict]
        memory.store.resolve_proposal(record(reasons))
        return {
            "outcome": "edit_blocked",
            "notice": messages.edit_not_allowed(reasons),
            "violations": list(outcome.violations),
        }
    revised = memory.store.resolve_proposal(record(), outcome.draft)
    if revised is None:
        return {"outcome": "not_pending", "notice": messages.NOT_PENDING}
    current = memories.get(revised.memory_key)
    return {
        "outcome": "revised",
        "notice": messages.edited(),
        "proposal": _proposal_view(revised, current.content if current else None),
    }


# --- 2. Los recuerdos que vienen al caso -------------------------------------------------------------------------------


def make_recall_memories(memory: AgentMemory) -> Callable[..., dict[str, Any]]:
    def recall_memories(state: dict[str, Any], runtime: Runtime[AgentContext]) -> dict[str, Any]:
        """Como mucho tres, los relevantes para la pregunta. Los muestra `compose_response`, sin pasar por el modelo."""
        turn = state["memory"]
        if not turn["available"]:
            return {}
        try:
            recalled = memory.store.retrieve_memory(runtime.context.user_id, state["question"])
        except MemoryStorageError as error:
            return {"memory": _unavailable(turn, error, "recall_memories")}
        fields = {"id", "content", "version", "approved_at"}
        return {"memory": {**turn, "recalled": [item.model_dump(mode="json", include=fields) for item in recalled]}}

    return recall_memories


# --- 3. Autoevaluación -------------------------------------------------------------------------------------------------


def make_self_evaluate(memory: AgentMemory, documentary_part: Callable[[Any], str | None]) -> Callable[..., Any]:
    def self_evaluate(state: dict[str, Any], runtime: Runtime[AgentContext]) -> dict[str, Any]:
        """Con la respuesta ya dada, decide si proponer un recuerdo. Propone; no guarda."""
        context, turn, message = runtime.context, state["memory"], state["question"]
        try:
            memories = memory.store.list_memories(context.user_id)
            related = rank(memories, message, minimum=1, limit=MAX_RELATED)
            now = memory.clock()
            evaluation = memory.evaluate(message, documentary_part(state), related, now)
            by_key = {item.memory_key: item for item in memories}
            outcome = review(
                evaluation,
                message,
                related,
                now,
                find=by_key.get,
                was_rejected=lambda *proposed: memory.store.was_rejected(context.user_id, *proposed),
            )
            if outcome.draft:
                proposal = memory.store.propose_memory(
                    context.user_id, context.conversation_id, context.trace_id, outcome.draft
                )
                current = by_key.get(proposal.memory_key)
                view = _proposal_view(proposal, current.content if current else None)
                return {"memory": {**turn, "evaluation": outcome.verdict, "proposal": view}}
            if outcome.violations:
                memory.store.record_blocked(
                    context.user_id, context.conversation_id, context.trace_id, outcome.violations
                )
        except MemoryModelError as error:
            logger.warning("Memoria: sin autoevaluación: %s", error)
            outcome = EvaluationOutcome(verdict="failed")
        except MemoryStorageError as error:
            logger.error("Memoria: fallo del almacén en self_evaluate: %s", error)
            return {"memory": {**turn, "available": False, "evaluation": "storage_failed", "note": messages.UNAVAILABLE}}
        except PendingProposalExists:  # otra petición simultánea de la misma conversación se ha adelantado
            outcome = EvaluationOutcome(verdict="pending_exists")
        except MemoryFull:
            outcome = EvaluationOutcome(verdict="memory_full", asks_to_remember=outcome.asks_to_remember)
        note = messages.not_remembered(outcome.verdict, outcome.violations) if outcome.asks_to_remember else None
        return {
            "memory": {**turn, "evaluation": outcome.verdict, "violations": list(outcome.violations), "note": note}
        }

    return self_evaluate


# --- 4. La respuesta completa ------------------------------------------------------------------------------------------


def finalize_response(state: dict[str, Any]) -> dict[str, Any]:
    """Une lo que ha pasado con la propuesta anterior, la respuesta y, al final, la pregunta que pide autorización."""
    turn = state["memory"]
    response = state.get("response")
    if state.get("error") and not response:
        # Con respuesta, `compose_response` ya ha dicho qué ha fallado y ha conservado lo demás.
        response = messages.REST_UNAVAILABLE
    proposal = messages.ask(turn["proposal"]) if turn["proposal"] else None
    parts = [turn["notice"], response, turn["note"], proposal]
    return {"response": "\n\n".join(part for part in parts if part)}


def has_more_to_evaluate(turn: MemoryTurn) -> bool:
    """No se propone nada si la memoria falla o si ya hay una propuesta esperando respuesta."""
    return turn["available"] and turn["proposal"] is None and turn["outcome"] != "failed"
