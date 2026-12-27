"""Evaluadores del agente de soporte: comprueban un **trace ya guardado**, sin ejecutar el grafo, el LLM ni Qdrant.

Cada función recibe el trace (formato en `docs/agent/langgraph-agent.md`) y devuelve la lista de problemas: vacía si lo
supera. Las usan `tests/pipelines/test_agent_evals.py` (offline) y `scripts/record_agent_runs.py` (al grabar).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
CASES_PATH = REPO_ROOT / "data" / "eval" / "agent" / "cases.json"
REFERENCE_RUNS_PATH = REPO_ROOT / "data" / "eval" / "agent" / "reference_runs.json"

# Lo que debe reconocer una respuesta sin contexto.
NO_INFORMATION = re.compile(r"no tengo (esa )?información", re.IGNORECASE)


def load_cases(path: Path = CASES_PATH) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["cases"]


def _normalize(text: str) -> str:
    """Espacios unificados y sin espacio antes de «%»: «5 %» y «5%» son el mismo dato."""
    return re.sub(r"\s+%", "%", re.sub(r"\s+", " ", text)).casefold()


def _contains(text: str, value: str) -> bool:
    """`value` como dato completo: «30 días» no está en «130 días», ni «5%» en «95%»."""
    return re.search(rf"(?<![\d.,]){re.escape(_normalize(value))}(?!\w)", _normalize(text)) is not None


def check_question(trace: Mapping[str, Any], question: str) -> list[str]:
    """El trace es de esa pregunta (misma huella que `app/agent/tracing.py`)."""
    expected = hashlib.sha256(question.strip().encode("utf-8")).hexdigest()[:16]
    return [] if trace["question"]["sha256"] == expected else ["el trace es de otra pregunta"]


def check_path(trace: Mapping[str, Any], expected_nodes: Sequence[str], expected_status: str) -> list[str]:
    """Nodos ejecutados, en orden, y estado final."""
    problems = []
    executed = [node["node"] for node in sorted(trace["nodes"], key=lambda node: node["step"])]
    if executed != list(expected_nodes):
        problems.append(f"nodos ejecutados {executed}, se esperaban {list(expected_nodes)}")
    if trace["status"] != expected_status:
        problems.append(f"estado {trace['status']!r}, se esperaba {expected_status!r}")
    return problems


def check_no_context(trace: Mapping[str, Any]) -> list[str]:
    """Sin chunks relevantes: se desvía a `no_context_response`, no se genera y la respuesta lo reconoce."""
    problems = []
    executed = {node["node"] for node in trace["nodes"]}
    if (trace.get("retrieval") or {}).get("chunks") != 0:
        problems.append("la recuperación no devolvió cero chunks")
    if "no_context_response" not in executed:
        problems.append("no se ejecutó no_context_response")
    if "generate_response" in executed:
        problems.append("se llamó al modelo sin contexto")
    if {"from": "retrieve_context", "to": "no_context_response"} not in trace["routing"]:
        problems.append("el routing no registra el desvío por falta de contexto")
    if not NO_INFORMATION.search(trace.get("answer") or ""):
        problems.append("la respuesta no reconoce que falta información")
    return problems


def check_grounding(trace: Mapping[str, Any], grounding: Mapping[str, Any], document_text: str) -> list[str]:
    """La respuesta da el dato documentado, recuperado de su documento, y no lo contradice.

    El valor esperado se comprueba antes en el documento fuente: si la política cambia, el caso queda obsoleto y falla.
    """
    value, source = grounding["value"], grounding["source_document"]
    answer = trace.get("answer") or ""
    problems = []
    if not _contains(document_text, value):
        problems.append(f"«{value}» ya no está en {source}: actualiza el caso")
    if source not in {item["source_document"] for item in (trace.get("retrieval") or {}).get("sources", [])}:
        problems.append(f"no se recuperó ningún chunk de {source}")
    if not _contains(answer, value):
        problems.append(f"la respuesta no contiene «{value}»")
    if grounding.get("value_pattern"):
        found = set(re.findall(grounding["value_pattern"], _normalize(answer)))
        if others := found - {_normalize(value)}:
            problems.append(f"la respuesta da otros valores: {sorted(others)}")
    return problems


def evaluate_case(case: Mapping[str, Any], trace: Mapping[str, Any], documents: Mapping[str, str]) -> list[str]:
    """Todos los evaluadores que aplican al caso. `documents`: `source_document` → texto."""
    problems = check_question(trace, case["question"])
    problems += check_path(trace, case["expected_nodes"], case["expected_status"])
    if case["expected_status"] == "no_context":
        problems += check_no_context(trace)
    if case.get("grounding"):
        problems += check_grounding(trace, case["grounding"], documents[case["grounding"]["source_document"]])
    return problems
