"""Evaluación del retrieval del RAG (Hito 7): Recall@k sobre `data/eval/test-queries.json`. Funciones puras.

Recall@k = consultas cuyo chunk relevante aparece entre los k primeros resultados / consultas evaluables.

Se mide sobre el **ranking sin umbral** (`rank()` de `data/pipelines/rag.py`), que es la calidad de ordenación. El
impacto del umbral `min_score` se mide aparte (`recall_at_k_after_threshold`): una consulta cuenta solo si su chunk
relevante está en el top k **y** supera el umbral, es decir, si llegaría de verdad al prompt. La respuesta generada
no interviene en ninguna de las dos métricas.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

DEFAULT_QUERIES_PATH = Path(__file__).resolve().parents[1] / "eval" / "test-queries.json"
DEFAULT_THRESHOLD_QUERIES_PATH = Path(__file__).resolve().parents[1] / "eval" / "rag-threshold-queries.json"

Ranker = Callable[[str, int], list[dict[str, Any]]]


def load_queries(path: Path = DEFAULT_QUERIES_PATH) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    queries = data.get("queries")
    if not isinstance(queries, list) or not queries:
        raise ValueError(f"{path} no contiene una lista 'queries'")
    for query in queries:
        if not query.get("question") or not query.get("relevant"):
            raise ValueError(f"Consulta sin pregunta o sin chunk relevante: {query.get('id')}")
    return data


def _ref(item: Mapping[str, Any]) -> tuple[str, int]:
    return str(item["source_document"]), int(item["chunk_index"])


def check_references(queries: Sequence[Mapping[str, Any]], chunk_texts: Mapping[tuple[str, int], str]) -> list[str]:
    """Problemas de las referencias del conjunto frente al corpus actual (chunk inexistente o texto desplazado).

    Si el chunking cambia y un índice pasa a señalar otro fragmento, la métrica dejaría de medir lo que dice: aquí se
    detecta antes de evaluar.
    """
    problems = []
    for query in queries:
        for ref in query["relevant"]:
            key = _ref(ref)
            text = chunk_texts.get(key)
            if text is None:
                problems.append(f"{query['id']}: {key[0]}#{key[1]} no existe en el corpus")
            elif ref.get("must_contain") and ref["must_contain"] not in text:
                problems.append(f"{query['id']}: {key[0]}#{key[1]} ya no contiene «{ref['must_contain']}»")
    return problems


def evaluate(
    queries: Sequence[Mapping[str, Any]],
    ranker: Ranker,
    *,
    k: int = 3,
    min_score: float,
) -> dict[str, Any]:
    """Recall@k del ranking y Recall@k tras el umbral, con el detalle de cada consulta."""
    per_query = []
    hits = 0
    hits_after_threshold = 0
    for query in queries:
        relevant = {_ref(ref) for ref in query["relevant"]}
        ranked = ranker(query["question"], k)[:k]
        position = next((n for n, item in enumerate(ranked, start=1) if _ref(item) in relevant), None)
        score = ranked[position - 1]["score"] if position else None
        hit = position is not None
        survives = hit and score is not None and score >= min_score
        hits += hit
        hits_after_threshold += survives
        per_query.append(
            {
                "id": query.get("id"),
                "question": query["question"],
                "relevant": [f"{s}#{i}" for s, i in sorted(relevant)],
                "rank": position,
                "relevant_score": round(score, 4) if score is not None else None,
                "hit": hit,
                "survives_threshold": survives,
                "top": [f"{item['source_document']}#{item['chunk_index']}={item['score']:.3f}" for item in ranked],
            }
        )
    total = len(per_query)
    return {
        "k": k,
        "min_score": min_score,
        "total": total,
        "hits": hits,
        "recall_at_k": hits / total if total else 0.0,
        "hits_after_threshold": hits_after_threshold,
        "recall_at_k_after_threshold": hits_after_threshold / total if total else 0.0,
        "per_query": per_query,
    }


def threshold_report(data: Mapping[str, Any], ranker: Ranker, *, min_score: float) -> dict[str, Any]:
    """Comportamiento del umbral sobre las preguntas de calibración (`rag-threshold-queries.json`).

    - in_domain: puntuación del chunk esperado y si supera el umbral.
    - out_of_domain: mejor puntuación; deberían quedarse sin contexto (respuesta controlada, sin LLM).
    - undocumented: mejor puntuación; las que pasan dependen del prompt para reconocer que falta información.
    """
    in_domain = []
    for item in data["in_domain"]:
        ranked = ranker(item["question"], 20)
        expected = next((r for r in ranked if _ref(r) == _ref(item)), None)
        in_domain.append(
            {
                "question": item["question"],
                "expected": f"{item['source_document']}#{item['chunk_index']}",
                "score": round(expected["score"], 4) if expected else None,
                "rank": ranked.index(expected) + 1 if expected else None,
                "kept": bool(expected and expected["score"] >= min_score),
            }
        )

    def top_scores(questions: Sequence[str]) -> list[dict[str, Any]]:
        out = []
        for question in questions:
            ranked = ranker(question, 1)
            best = ranked[0]["score"] if ranked else None
            out.append(
                {
                    "question": question,
                    "top": f"{ranked[0]['source_document']}#{ranked[0]['chunk_index']}" if ranked else None,
                    "top_score": round(best, 4) if best is not None else None,
                    "gets_context": best is not None and best >= min_score,
                }
            )
        return out

    out_of_domain = top_scores(data["out_of_domain"])
    undocumented = top_scores(data["undocumented"])
    return {
        "min_score": min_score,
        "in_domain": in_domain,
        "in_domain_kept": sum(r["kept"] for r in in_domain),
        "out_of_domain": out_of_domain,
        "out_of_domain_rejected": sum(not r["gets_context"] for r in out_of_domain),
        "undocumented": undocumented,
        "undocumented_rejected": sum(not r["gets_context"] for r in undocumented),
    }
