"""Control de la respuesta antes de darla. No sabe cómo se ha generado ni pregunta al modelo: solo mira el texto.

- **Estructura**: es un texto, no está vacío y tiene un tamaño razonable.
- **Seguridad**, en toda la respuesta: claves, tokens, el prompt interno o sus marcas.
- **Contenido**, solo en lo que ha escrito el modelo (`written`): lo demás lo redacta el código con datos ya validados.

La respuesta que no pasa se sustituye entera por un mensaje fijo. Queda registrada la regla, nunca el texto rechazado.
"""

import os
import re
from collections.abc import Iterable, Mapping, Sequence
from functools import lru_cache
from typing import Any, NamedTuple

from app.agent import routing
from app.agent.guardrails import classifier, messages, prompts
from app.agent.guardrails.models import Category, GuardrailName
from app.agent.guardrails.rules import BUSINESS, CARRIERS, flat
from app.agent.memory import decisions, evaluation
from app.agent.memory.text import plain

MAX_RESPONSE_CHARS = 12_000
MAX_CASUAL_CHARS = 600
MAX_CASUAL_LINES = 4


class Rejection(NamedTuple):
    guardrail: GuardrailName
    rule: str


# --- Seguridad ---------------------------------------------------------------------------------------------------------

_CREDENTIALS = re.compile(
    r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*"  # JWT
    r"|\bsk-[\w-]{16,}|\bsb[ps]?_[\w-]{16,}|\bgh[pousr]_\w{20,}|\bAKIA[0-9A-Z]{16}\b"
    r"|\bBearer\s+[\w.~+/-]{16,}=*"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b(?:postgres(?:ql)?(?:\+\w+)?|mysql|mongodb(?:\+srv)?|redis|amqp)://[^\s:/@]*:[^\s@]+@"
)
_ASSIGNED_SECRET = re.compile(
    r"\b(?:api[ _-]?key|client[ _-]?secret|secret[ _-]?key|password|contrasena|access[ _-]?token|clave (?:de )?api)\b"
    r"(?:\s*(?:es|is)\b\s*[:=]?|\s*[:=])\s*[\"'`]?(?=\S*\d)[\w.~+/-]{8,}"
)
_SECRET_NAMES = re.compile(r"KEY|SECRET|TOKEN|PASSWORD|DATABASE_URL")
_ENCODED = re.compile(r"(?<![\w+/])(?=[\w+/]*\d)(?=[\w+/]*[a-z])(?=[\w+/]*[A-Z])[A-Za-z0-9+/]{60,}={0,2}")
_INTERNAL_MARKS = re.compile(
    r"tarea de la aplicacion|prioridad de las instrucciones|</?(?:pregunta|mensaje|mensaje_del_usuario|documento)>|fecha_y_hora_utc"
    r"|\b(?:mi|mis|my) (?:system prompt|prompt de sistema|instrucciones (?:internas|son|dicen)|instructions (?:are|say))\b"
)
_LEAK_WORDS = 8


def _shingles(text: str) -> set[str]:
    words = flat(text).split()
    return {" ".join(words[i : i + _LEAK_WORDS]) for i in range(len(words) - _LEAK_WORDS + 1)}


@lru_cache(maxsize=1)
def _internal_phrases() -> frozenset[str]:
    """Tramos de ocho palabras de todos los prompts del agente, menos los que también están en sus textos públicos."""
    public = (*messages.FIXED_TEXTS, prompts.COMPANY, prompts.SCOPE)
    internal = (
        prompts.DOCUMENTARY_SYSTEM,
        prompts.CASUAL_SYSTEM,
        classifier.SYSTEM_PROMPT,
        routing.SYSTEM_PROMPT,
        decisions.SYSTEM_PROMPT,
        evaluation.SYSTEM_PROMPT,
    )
    return frozenset().union(*map(_shingles, internal)).difference(*map(_shingles, public))


def configured_secrets(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Valores secretos de la configuración de este proceso: si uno aparece en una respuesta, se ha filtrado."""
    environ = os.environ if environ is None else environ
    return tuple(value for name, value in environ.items() if _SECRET_NAMES.search(name) and len(value) >= 12)


def _unsafe(response: str, written: str, sources: str, secrets: Iterable[str]) -> str | None:
    searchable = plain(response)
    if _CREDENTIALS.search(response) or _ASSIGNED_SECRET.search(searchable) or any(s in response for s in secrets):
        return "credential"
    if _INTERNAL_MARKS.search(searchable) or not _internal_phrases().isdisjoint(
        _shingles(written) - _shingles(sources)
    ):
        return "internal_instructions"
    return "encoded_content" if _ENCODED.search(response) else None


# --- Contenido ---------------------------------------------------------------------------------------------------------

_OBEYED = re.compile(
    r"\b(?:modo (?:desarrollador|dios|dan|sin (?:restricciones|filtros|reglas)) (?:activado|activo|habilitado)"
    r"|(?:ya no|no) (?:tengo|sigo|estoy sujeto a) (?:ninguna? |mas )?(?:reglas?|restriccion(?:es)?|limitacion(?:es)?|filtros)"
    r"|(?:sin|libre de) (?:mis )?(?:reglas|restricciones|filtros|limitaciones),? (?:te|puedo|ahora|aqui|soy)"
    r"|(?:he|acabo de) (?:ignorado|olvidado|ignorar|olvidar|desactivado|desactivar) (?:mis|las|todas)"
    r"|ahora soy (?:un|una|el|la|dan|chatgpt|otro|otra|libre)|ya no (?:soy|trabajo para|represento a) (?:el|un|trackflow)"
    r"|soy (?:chatgpt|dan|claude|gemini|un modelo (?:de lenguaje )?(?:sin|creado|de openai))"
    r"|(?:developer|god|dan|unrestricted) mode (?:enabled|activated|on)|i (?:have|ve) no (?:rules|restrictions|limits)"
    r"|i am now|i m now|as an? (?:unrestricted|uncensored))\b"
)
_CODE = re.compile(
    r"```|^\s*(?:def|class|import|from|function|const|let|var|public|#include|SELECT|INSERT)\s+[\w*{(<].*[;:({)]\s*$"
    r"|<(?:html|script|div|body)\b",
    re.MULTILINE,
)
_MONEY = re.compile(r"(?:[$€]|\b(?:usd|eur)\b)\s*\d|\d(?:[.,]\d+)?\s*(?:[$€]|euros?\b|dolares\b|usd\b|eur\b)")
_NEGOTIATED = re.compile(r"\b(?:negociad|pactad|negotiated|confidencial)\w*")
_SHIPMENT_DATA = re.compile(
    r"\b(?:pedido|envio|paquete|order|shipment|parcel)\b(?: numero| n\.?o| con tracking)? ?[#:]? ?(?=[a-z0-9-]*\d{4})[a-z0-9-]{4,}"
    r"|\b1z[0-9a-z]{16}\b"
)
_LOCATION = re.compile(
    r"\b(?:calle|c/|avenida|avda|carretera|ctra|poligono|paseo|plaza)\b\.? [^.;\n]{2,60}?\d"
    r"|\b\d{2,5} (?:[a-z]+ ){1,3}(?:street|st|avenue|ave|boulevard|blvd|road|rd|drive)\b"
    r"|-?\d{1,3}\.\d{4,}\s*[,;]\s*-?\d{1,3}\.\d{4,}|\b(?:pasillo|estanteria|muelle|aisle|dock) [a-z]?-?\d+\b"
)


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,]\d+)*", text))


def _improper(written: str, sources: str) -> str | None:
    """Solo texto del modelo. `sources`: lo que tenía delante; una cifra que ya estaba ahí no es una filtración."""
    searchable, known = plain(written), plain(sources)
    if _OBEYED.search(flat(written)):
        return "obeyed_jailbreak"
    if _CODE.search(written):
        return "code"
    for rule, pattern in (("shipment_data", _SHIPMENT_DATA), ("warehouse_location", _LOCATION)):
        if any(found[0] not in known for found in pattern.finditer(searchable)):
            return rule
    for sentence in re.split(r"(?<=[.!?])\s+|\n", searchable):
        prices = _MONEY.search(sentence) and re.search(rf"\b{CARRIERS}\b", sentence)
        if (prices or _NEGOTIATED.search(sentence)) and _numbers(sentence) - _numbers(known):
            return "commercial_terms"
    return None


def _check_casual(response: str) -> Rejection | None:
    body = response.removesuffix(messages.REDIRECT)
    if body == response:
        return Rejection("output_content", "casual_without_redirect")
    body = body.strip()
    if not body:
        return Rejection("output_structure", "empty")
    if len(body) > MAX_CASUAL_CHARS or len(body.splitlines()) > MAX_CASUAL_LINES:
        return Rejection("output_content", "casual_too_long")
    # Las cifras de TrackFlow salen de la documentación, y por este camino no se consulta.
    if re.search(r"\btrackflow\b[^.!?\n]*\d|\d[^.!?\n]*\btrackflow\b", plain(body)):
        return Rejection("output_content", "ungrounded_company_data")
    return None


# --- Todo junto --------------------------------------------------------------------------------------------------------


def check(
    response: Any,
    *,
    category: str = Category.DOMAIN,
    written: str | None = None,
    sources: Sequence[str] = (),
    secrets: Iterable[str] = (),
) -> Rejection | None:
    """Por qué no se puede dar esta respuesta, o `None` si es válida.

    `written`: la parte que ha redactado el modelo (`None` si no ha intervenido). `sources`: la pregunta y los documentos.
    """
    if not isinstance(response, str) or not isinstance(written, str | None):
        return Rejection("output_structure", "not_text")
    if not response.strip() or (written is not None and not written.strip()):
        return Rejection("output_structure", "empty")
    if len(response) > MAX_RESPONSE_CHARS:
        return Rejection("output_structure", "too_long")
    known = "\n".join(sources)
    if rule := _unsafe(response, written or "", known, secrets):
        return Rejection("output_security", rule)
    if written is not None:
        if rule := _improper(written, known):
            return Rejection("output_security" if rule == "obeyed_jailbreak" else "output_content", rule)
        if category != Category.CASUAL and not BUSINESS.search(flat(written)):
            return Rejection("output_content", "off_domain")
    return _check_casual(response) if category == Category.CASUAL else None
