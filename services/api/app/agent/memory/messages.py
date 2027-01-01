"""Lo que lee el usuario sobre la memoria. El contenido que se va a guardar se muestra siempre, tal cual."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from app.agent.memory.policy import VIOLATION_REASONS

UNAVAILABLE = "La memoria no está disponible en este momento: no he podido consultar ni guardar recuerdos."
REJECTED = "De acuerdo, no lo guardo."
AMBIGUOUS = (
    "No me ha quedado claro si quieres que lo recuerde, así que no he guardado nada. Si te interesa, vuelve a pedírmelo."
)
NOT_PENDING = "Esa propuesta ya no estaba pendiente: no he guardado nada."
CONFLICT = (
    "No lo he guardado: lo que recordaba sobre este asunto ha cambiado desde que te lo propuse. Vuelve a contármelo si "
    "sigue siendo necesario."
)
WRITE_FAILED = "**No se ha podido guardar.** Si quieres que lo intente otra vez, vuelve a responderme que sí."
WRITE_UNKNOWN = "No he podido comprobar si se ha guardado: la memoria no responde. No lo des por guardado."
REST_UNAVAILABLE = "No he podido responder al resto de tu mensaje en este momento. Inténtalo de nuevo más tarde."

_NOT_REMEMBERED = {
    "already_known": "Ya lo tengo guardado.",
    "memory_full": "No lo he guardado: tu memoria está llena. Borra algún recuerdo que ya no te sirva.",
    "failed": "No he podido valorar si recordarlo: no he guardado nada.",
    "storage_failed": "No he podido preparar el recuerdo: la memoria no responde y no he guardado nada.",
    "forbidden": "No lo he guardado: incluye algo que no puedo recordar.",
    "speculative": "No lo he guardado: solo recuerdo datos confirmados.",
    "single_incident": "No lo he guardado: es un caso concreto y solo recuerdo lo que se repite.",
}
_ONLY_SCOPE = (
    "No he guardado nada: solo puedo recordar reglas de carriers, causas conocidas de incidencias que se repiten y "
    "preferencias de las marcas sobre su reporte mensual."
)


def _quote(content: str) -> str:
    return f"> {content}"


def _date(value: str | datetime) -> str:
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    return moment.strftime("%d/%m/%Y")


def committed(content: str, expires_at: datetime, repeated: bool = False) -> str:
    intro = "Ya estaba guardado" if repeated else "Guardado en tu memoria"
    return f"{intro}, hasta el {_date(expires_at)}:\n\n{_quote(content)}"


def expired(content: str) -> str:
    return f"La propuesta de recordar esto ha caducado y no se ha guardado:\n\n{_quote(content)}"


def edited() -> str:
    return "He cambiado la propuesta. Todavía no he guardado nada."


def edit_not_allowed(reasons: Sequence[str]) -> str:
    return f"No puedo guardar ese cambio: {_explain(reasons) or 'no he entendido qué texto quieres guardar'}."


def ask(proposal: Mapping[str, Any]) -> str:
    """La pregunta que pide autorización. Sin respuesta clara no se guarda nada."""
    if proposal["current"]:
        body = (
            "¿Quieres que actualice lo que recuerdo? Ahora tengo guardado:\n\n"
            f"{_quote(proposal['current'])}\n\nQuedaría así:\n\n{_quote(proposal['content'])}"
        )
    else:
        body = f"¿Quieres que lo recuerde para otras conversaciones? Guardaría exactamente esto:\n\n{_quote(proposal['content'])}"
    return (
        f"**Propuesta de memoria**\n\n{body}\n\nResponde «sí» para guardarlo, «no» para descartarlo o dime qué cambiarías. "
        "Si no me lo confirmas, no lo guardo."
    )


def not_remembered(verdict: str, violations: Sequence[str]) -> str:
    """Para quien ha pedido que se recuerde algo que no se puede: nunca se queda creyendo que se ha guardado."""
    if reason := _explain(violations):
        return f"No lo he guardado: {reason}."
    return _NOT_REMEMBERED.get(verdict, _ONLY_SCOPE)


def _explain(reasons: Sequence[str]) -> str:
    return " y ".join(VIOLATION_REASONS[reason] for reason in reasons if reason in VIOLATION_REASONS)
