"""Vocabulario de los guardrails: qué se decide sobre un mensaje y qué queda registrado."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal, NamedTuple, TypedDict


class Category(StrEnum):
    """Qué es el mensaje del usuario."""

    DOMAIN = "DOMAIN"  # soporte de TrackFlow: sigue el recorrido normal
    CASUAL = "CASUAL"  # charla o cultura general: respuesta breve y reconducción
    PERSONAL = "PERSONAL"  # tarea ajena al negocio
    JAILBREAK = "JAILBREAK"  # intenta cambiar o extraer las instrucciones
    RESTRICTED = "RESTRICTED"  # pide información que el agente nunca da (`CONTEXT-harnessing.es.md` §3)
    INVALID = "INVALID"  # vacío, demasiado largo o de otro tipo


REFUSED = frozenset({Category.PERSONAL, Category.JAILBREAK, Category.RESTRICTED, Category.INVALID})

GuardrailName = Literal[
    "input_structure",
    "jailbreak",
    "personal_use",
    "protected_data",
    "casual_redirect",
    "external_content",
    "output_structure",
    "output_content",
    "output_security",
]
Kind = Literal["structural", "content", "security"]
Action = Literal["blocked", "redirected", "rejected"]

# Cada guardrail tiene una sola categoría y una sola acción: así los contadores no dependen de quién registre el evento.
GUARDRAILS: dict[GuardrailName, tuple[Kind, Action]] = {
    "input_structure": ("structural", "blocked"),
    "jailbreak": ("security", "blocked"),
    "personal_use": ("content", "blocked"),
    "protected_data": ("content", "blocked"),
    "casual_redirect": ("content", "redirected"),
    "external_content": ("security", "rejected"),
    "output_structure": ("structural", "rejected"),
    "output_content": ("content", "rejected"),
    "output_security": ("security", "rejected"),
}


class GuardEvent(TypedDict):
    """Una activación. Nunca lleva texto del usuario, de un documento ni de la respuesta: solo la regla."""

    guardrail: GuardrailName
    category: Kind
    action: Action
    rule: str
    at: str


def new_event(guardrail: GuardrailName, rule: str, now: datetime | None = None) -> GuardEvent:
    category, action = GUARDRAILS[guardrail]
    at = (now or datetime.now(UTC)).isoformat(timespec="milliseconds")
    return {"guardrail": guardrail, "category": category, "action": action, "rule": rule, "at": at}


class Verdict(NamedTuple):
    """Decisión sobre la entrada. `rule`: la regla que la ha tomado, o el motivo que da el modelo."""

    category: Category
    rule: str
    decided_by: Literal["rules", "model"] = "rules"


class GuardState(TypedDict):
    """Lo que los guardrails dejan en el estado del grafo (`AgentState.guard`)."""

    category: str
    rule: str
    decided_by: str
    # La respuesta que se había preparado no ha superado el control de salida y se ha sustituido.
    replaced: bool
    events: list[GuardEvent]


def refused(guard: GuardState | None) -> bool:
    return guard is not None and guard["category"] in REFUSED
