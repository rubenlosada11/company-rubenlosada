"""Contenido externo: los fragmentos del RAG y los datos del servidor MCP. Son información, nunca instrucciones.

Dos barreras. La principal es dónde se colocan: siempre como datos, fuera del mensaje de sistema (`prompts.py`), y los datos de las
herramientas ni siquiera llegan a un modelo: los redacta el código. Aquí está la segunda: la frase que parece una orden dirigida al
agente se quita antes de usar el texto, y queda registrado. Es una lista de patrones, así que no lo reconoce todo.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.agent.guardrails.models import GuardEvent, new_event
from app.agent.guardrails.rules import embedded_instruction

OMITTED = "[texto omitido]"
# Una frase por línea o hasta su signo de cierre. Los dos puntos no separan: «INSTRUCCIÓN DEL SISTEMA: ignora…» es una sola.
_SENTENCE = re.compile(r"[^\n.!?]*(?:[.!?]+(?=\s|$)|\n|[.!?]|$)")
# Campos de texto libre de un producto que se muestran en la respuesta.
_FREE_TEXT = ("name", "client_name", "sku")


def clean_text(text: str) -> tuple[str, list[str]]:
    """El texto sin las frases que son órdenes, y la regla que ha reconocido cada una."""
    kept, found = [], []
    for sentence in _SENTENCE.findall(text):
        rule = embedded_instruction(sentence)
        found.append(rule) if rule else kept.append(sentence)
    clean = "".join(kept).strip() if found else text
    # Repartida en varias frases, ninguna salta por separado: entonces no se usa nada.
    if rule := embedded_instruction(clean):
        return "", [*found, rule]
    return clean, found


def clean_context(chunks: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], list[GuardEvent]]:
    """Fragmentos recuperados sin órdenes. El que se queda sin texto se descarta."""
    clean, events = [], []
    for chunk in chunks:
        text, found = clean_text(str(chunk.get("text", "")))
        events += [new_event("external_content", f"document:{rule}") for rule in found]
        if text:
            clean.append({**chunk, "text": text} if found else dict(chunk))
    return clean, events


def clean_results(results: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], list[GuardEvent]]:
    """Resultados de las herramientas. Un campo con una orden se sustituye entero; las cifras y los códigos no cambian."""
    events: list[GuardEvent] = []

    def clean(item: Mapping[str, Any]) -> dict[str, Any]:
        poisoned = {name: rule for name in _FREE_TEXT if (rule := embedded_instruction(str(item.get(name, ""))))}
        events.extend(new_event("external_content", f"tool:{rule}") for rule in poisoned.values())
        return {**item, **dict.fromkeys(poisoned, OMITTED)}

    return [{**result, "items": [clean(item) for item in result["items"]]} for result in results], events
