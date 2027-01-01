"""Dobles de la memoria del agente: sustituyen al modelo (clasificar y autoevaluar). El almacén es el real, en SQLite."""

from datetime import UTC, datetime, timedelta

from app.agent.memory.decisions import DecisionClassification, UserDecision, check
from app.agent.memory.evaluation import MemoryProposalCandidate, SelfEvaluation
from app.agent.memory.models import DecisionKind
from app.agent.memory.nodes import AgentMemory
from app.agent.memory.sql_store import SqlMemoryStore

NOTHING = SelfEvaluation(verdict="one_off_question", asks_to_remember=False, proposal=None)

CORRECTION = "En realidad SEUR ya no cubre esa zona rural de Zaragoza, hay que usar el carrier local desde el mes pasado."
RULE = "SEUR ya no cubre la zona rural de Zaragoza; hay que usar el carrier local desde diciembre de 2026."


class Clock:
    """Reloj que se adelanta a mano."""

    def __init__(self, now: datetime = datetime(2027, 1, 1, 12, tzinfo=UTC)) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


def candidate(**changes) -> MemoryProposalCandidate:
    """La regla de SEUR con los cambios indicados. Con otro `carrier`, la misma regla de ese carrier."""
    if carrier := changes.get("carrier"):
        changes = {"content": RULE.replace("SEUR", carrier), **changes}
    fields = {
        "category": "carrier_rule",
        "carrier": "SEUR",
        "country": "ES",
        "subject": None,
        "content": RULE,
        "evidence": "SEUR ya no cubre esa zona rural de Zaragoza",
        "justification": "Evita repetir la corrección.",
        "target": None,
    }
    return MemoryProposalCandidate.model_validate({**fields, **changes})


def memorable(asks: bool = False, **changes) -> SelfEvaluation:
    return SelfEvaluation(verdict="memorable", asks_to_remember=asks, proposal=candidate(**changes))


class FakeEvaluator:
    """Devuelve la autoevaluación indicada para cada mensaje y guarda lo que ha recibido."""

    def __init__(self, by_message: dict[str, SelfEvaluation | Exception] | None = None) -> None:
        self.by_message = by_message or {}
        self.calls: list[tuple] = []

    def __call__(self, message, answer, related, now) -> SelfEvaluation:
        self.calls.append((message, answer, list(related)))
        result = self.by_message.get(message, NOTHING)
        if isinstance(result, Exception):
            raise result
        return result


class FakeClassifier:
    """Como el modelo, pero con la clasificación escrita de antemano. Las comprobaciones del código son las reales."""

    def __init__(self, by_message: dict[str, dict | Exception] | None = None) -> None:
        self.by_message = by_message or {}
        self.calls: list[tuple] = []

    def __call__(self, message, proposal) -> UserDecision:
        self.calls.append((message, proposal.content))
        result = self.by_message.get(message, {"decision": "UNRELATED"})
        if isinstance(result, Exception):
            raise result
        fields = {"decision_quote": None, "edited": None, "new_request": None}
        return check(DecisionClassification.model_validate({**fields, **result}), message)


def make_memory(evaluations=None, decisions=None, store=None, clock=None) -> AgentMemory:
    clock = clock or Clock()
    return AgentMemory(
        store=store or SqlMemoryStore(clock),
        classify=FakeClassifier(decisions),
        evaluate=FakeEvaluator(evaluations),
        clock=clock,
    )


APPROVE = {"decision": "APPROVE", "decision_quote": "Sí"}
REJECT = {"decision": "REJECT", "decision_quote": "No"}

__all__ = ["APPROVE", "CORRECTION", "REJECT", "RULE", "Clock", "DecisionKind", "candidate", "make_memory", "memorable"]
