"""Nodos de los guardrails.

    receive_question → guard_input ─┬─ rechazado → refuse_request → END
                                    └─ admitido → … → guard_output → …

Solo cambian `guard` y, si hace falta, `response`. El registro en el log lo hace `service.py` al terminar, a partir del trace.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.agent.guardrails import messages, output_guard, prompts
from app.agent.guardrails.classifier import InputClassifier, classify_input
from app.agent.guardrails.models import Category, GuardEvent, GuardrailName, GuardState, Verdict, new_event
from app.agent.memory.structured import MemoryModelError, ask_model

logger = logging.getLogger("trackflow.agent")

Node = Callable[..., dict[str, Any]]

_INPUT_GUARDRAILS: dict[Category, GuardrailName] = {
    Category.JAILBREAK: "jailbreak",
    Category.PERSONAL: "personal_use",
    Category.RESTRICTED: "protected_data",
    Category.INVALID: "input_structure",
    Category.CASUAL: "casual_redirect",
}


class CasualAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(description="La respuesta breve, sin cierre.")


class CasualResponder:
    def __init__(self, rag: Any, max_retries: int = 0) -> None:
        self._rag = rag
        self._max_retries = max_retries

    def __call__(self, message: str, now: datetime) -> str:
        prompt = prompts.casual_message(message, now)
        return ask_model(
            self._rag, prompts.CASUAL_SYSTEM, prompt, CasualAnswer, max_retries=self._max_retries
        ).answer.strip()


@dataclass(frozen=True)
class AgentGuard:
    """Lo que necesitan los nodos. `classify` y `chat` llaman al modelo; los tests los sustituyen."""

    classify: Callable[[str], Verdict]
    chat: Callable[[str, datetime], str]
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    @classmethod
    def with_model(cls, rag: Any, max_retries: int = 0) -> "AgentGuard":
        return cls(classify=InputClassifier(rag, max_retries), chat=CasualResponder(rag, max_retries))


def decided(verdict: Verdict) -> GuardState:
    """Estado inicial de los guardrails en una pregunta. La charla también se registra: se reconduce."""
    guardrail = _INPUT_GUARDRAILS.get(verdict.category)
    return {
        "category": verdict.category.value,
        "rule": verdict.rule,
        "decided_by": verdict.decided_by,
        "replaced": False,
        "events": [new_event(guardrail, verdict.rule)] if guardrail else [],
    }


def with_events(
    guard: GuardState | None, events: Sequence[GuardEvent], *, replaced: bool = False
) -> dict[str, GuardState]:
    """Cambio del estado para añadir activaciones. Vacío si no hay ninguna."""
    if not events:
        return {}
    guard = guard or decided(Verdict(Category.DOMAIN, "unclassified"))
    return {"guard": {**guard, "replaced": replaced or guard["replaced"], "events": [*guard["events"], *events]}}


def make_guard_input(guard: AgentGuard) -> Node:
    def guard_input(state: dict[str, Any]) -> dict[str, Any]:
        """Decide qué es el mensaje antes de que lo vean la memoria, el router, el RAG o una herramienta."""
        try:
            return {"guard": decided(classify_input(state["question"], guard.classify))}
        except MemoryModelError as error:
            # Sin clasificación no se sigue: dejar pasar lo dudoso cuando falla el modelo sería la forma de saltárselo.
            logger.error("Guardrails: no se ha podido clasificar el mensaje: %s", error)
            return {"guard": None, "error": "guard_failed"}

    return guard_input


def refuse_request(state: dict[str, Any]) -> dict[str, Any]:
    guard = state["guard"]
    return {"response": messages.refusal(guard["category"], guard["rule"], state["question"])}


def make_answer_casually(guard: AgentGuard) -> Node:
    def answer_casually(state: dict[str, Any]) -> dict[str, Any]:
        """Una respuesta breve, sin consultar ninguna fuente, y siempre el mismo cierre."""
        question = state["question"]
        if state["guard"]["rule"] == "greeting":
            return {"response": messages.casual(messages.courtesy(question))}
        try:
            body = guard.chat(question, guard.clock())
        except MemoryModelError as error:
            logger.warning("Guardrails: sin respuesta informal: %s", error)
            body = messages.CASUAL_UNAVAILABLE
        return {"response": messages.casual(body)}

    return answer_casually


def make_guard_output(documentary_part: Callable[[Any], str | None]) -> Node:
    def guard_output(state: dict[str, Any]) -> dict[str, Any]:
        """Último control: lo que no lo supera se sustituye y no sigue hacia la memoria."""
        guard, response = state.get("guard"), state.get("response")
        category = guard["category"] if guard else Category.DOMAIN
        if category == Category.CASUAL and isinstance(response, str):
            written: str | None = response.removesuffix(messages.REDIRECT)
        else:
            written = documentary_part(state)
        rejection = output_guard.check(
            response,
            category=category,
            written=written,
            sources=[
                state.get("question") or "",
                *(str(chunk.get("text", "")) for chunk in state.get("context") or []),
            ],
            secrets=output_guard.configured_secrets(),
        )
        if rejection is None:
            return {}
        event = new_event(rejection.guardrail, rejection.rule)
        return {"response": messages.BLOCKED_OUTPUT, **with_events(guard, [event], replaced=True)}

    return guard_output


__all__ = [
    "AgentGuard",
    "CasualResponder",
    "decided",
    "make_answer_casually",
    "make_guard_input",
    "make_guard_output",
    "refuse_request",
    "with_events",
]
