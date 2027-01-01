"""Resumen de activaciones de los guardrails, contadas a partir de los traces (`agent_traces`).

Desde `services/api`:

    uv run --env-file .env python -m app.agent.guardrails.summary                      # todo lo registrado
    uv run --env-file .env python -m app.agent.guardrails.summary --since 2027-01-01   # desde ese día (UTC)
    uv run --env-file .env python -m app.agent.guardrails.summary --json

Una pregunta puede activar varios. No cuenta lo que la API rechaza con un 422 antes de ejecutar el agente (más de 1000 caracteres,
otro tipo o campos de más): no deja trace.
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from app.agent.guardrails.models import GUARDRAILS
from app.agent.trace_store import TraceStorageError, traces_since


def summarize(traces: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Contadores por guardrail, categoría, acción y regla. Los guardrails sin activaciones salen con 0."""
    runs = 0
    messages: Counter[str] = Counter()
    by_guardrail: Counter[str] = Counter(dict.fromkeys(GUARDRAILS, 0))
    by_category: Counter[str] = Counter(dict.fromkeys(("structural", "content", "security"), 0))
    by_action: Counter[str] = Counter(dict.fromkeys(("blocked", "redirected", "rejected"), 0))
    rules: Counter[str] = Counter()
    for trace in traces:
        runs += 1
        guard = trace.get("guardrails")  # los traces anteriores a la versión 5 no lo tienen
        if not guard:
            continue
        messages[guard["category"]] += 1
        for event in guard["events"]:
            by_guardrail[event["guardrail"]] += 1
            by_category[event["category"]] += 1
            by_action[event["action"]] += 1
            rules[f"{event['guardrail']}/{event['rule']}"] += 1
    return {
        "runs": runs,
        "activations": sum(by_guardrail.values()),
        "messages": dict(messages.most_common()),
        "by_category": dict(by_category),
        "by_action": dict(by_action),
        "by_guardrail": dict(by_guardrail),
        "by_rule": dict(rules.most_common()),
    }


def render(summary: Mapping[str, Any]) -> str:
    lines = [f"Ejecuciones: {summary['runs']} · activaciones: {summary['activations']}"]
    for title, name in (
        ("Mensajes por clase", "messages"),
        ("Por categoría", "by_category"),
        ("Por acción", "by_action"),
        ("Por guardrail", "by_guardrail"),
        ("Por regla", "by_rule"),
    ):
        lines.append(f"\n{title}")
        lines += [f"  {label:<44}{count:>6}" for label, count in summary[name].items()] or ["  (ninguna)"]
    return "\n".join(lines)


def _day(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Activaciones de los guardrails del agente.")
    parser.add_argument("--since", type=_day, help="Fecha o instante ISO 8601 (UTC si no indica zona).")
    parser.add_argument("--json", action="store_true", help="Muestra los contadores en JSON.")
    args = parser.parse_args(argv)
    try:
        summary = summarize(traces_since(args.since))
    except TraceStorageError as error:
        print(f"No se han podido leer los traces: {error}.", file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=2) if args.json else render(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
