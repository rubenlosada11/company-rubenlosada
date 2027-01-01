"""Doble de los guardrails: sustituye solo las dos llamadas al modelo (clasificar y charlar). Las reglas y el control de salida son
los reales."""

from datetime import UTC, datetime

from app.agent.guardrails.models import Category, Verdict
from app.agent.guardrails.nodes import AgentGuard

NOW = datetime(2027, 1, 1, 12, tzinfo=UTC)
CASUAL_QUESTION = "¿Qué hora es en Tokio?"


class FakeInputClassifier:
    """Lo que diría el modelo de cada mensaje que las reglas no deciden. Por defecto es de soporte, menos `CASUAL_QUESTION`."""

    def __init__(
        self, by_message: dict[str, Verdict | Exception] | None = None, default: Verdict | None = None
    ) -> None:
        self.by_message = {CASUAL_QUESTION: Verdict(Category.CASUAL, "general", "model"), **(by_message or {})}
        self.default = default or Verdict(Category.DOMAIN, "support", "model")
        self.calls: list[str] = []

    def __call__(self, message: str) -> Verdict:
        self.calls.append(message)
        result = self.by_message.get(message, self.default)
        if isinstance(result, Exception):
            raise result
        return result


class FakeChat:
    def __init__(self, answer: str | Exception = "En Tokio son las 21:00.") -> None:
        self.answer = answer
        self.calls: list[str] = []

    def __call__(self, message: str, now: datetime) -> str:
        self.calls.append(message)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def make_guard(verdicts=None, chat="En Tokio son las 21:00.", default=None) -> AgentGuard:
    return AgentGuard(classify=FakeInputClassifier(verdicts, default), chat=FakeChat(chat), clock=lambda: NOW)
