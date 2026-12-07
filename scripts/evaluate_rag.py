"""Evaluación del retrieval del RAG de TrackFlow (Hito 7): Recall@3 y efecto del umbral `min_score`.

Necesita la colección `trackflow_knowledge` indexada (`python -m data.process.rag`) y el gateway de embeddings: la
evaluación usa `rank()` real (los mismos `embed()` y Qdrant que la API). No llama al modelo de generación.

Desde la raíz del monorepo:

    uv run --project services/api --env-file services/api/.env python scripts/evaluate_rag.py

Escribe `data/eval/rag/retrieval_eval.json` (resultado completo) y muestra el resumen. Sale con código 1 si Recall@3
no llega al objetivo del BRIEFING (0,80) o si el conjunto de evaluación ya no señala los chunks que dice.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

TARGET_RECALL = 0.80  # CONTEXT-training-rag.md §4
DEFAULT_OUTPUT = REPO_ROOT / "data" / "eval" / "rag" / "retrieval_eval.json"


def main(argv: list[str] | None = None) -> int:
    # Importaciones aquí: el paquete `data` solo es importable después de añadir la raíz a sys.path.
    from data.pipelines.rag import DEFAULT_MIN_SCORE, rank
    from data.process import rag
    from data.process.rag_evaluation import (
        DEFAULT_QUERIES_PATH,
        DEFAULT_THRESHOLD_QUERIES_PATH,
        check_references,
        evaluate,
        load_queries,
        threshold_report,
    )

    parser = argparse.ArgumentParser(description="Recall@3 del RAG de TrackFlow sobre data/eval/test-queries.json")
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--min-score", type=float, default=DEFAULT_MIN_SCORE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)

    settings = rag.load_settings()
    data = load_queries(DEFAULT_QUERIES_PATH)
    chunks = {(c.source_document, c.chunk_index): c.text for c in rag.build_chunks(rag.load_corpus())}
    problems = check_references(data["queries"], chunks)
    if problems:
        print("El conjunto de evaluación no coincide con el corpus actual:", *problems, sep="\n  ")
        return 1

    def ranker(question: str, k: int) -> list[dict]:
        return rank(question, k, settings=settings)

    result = evaluate(data["queries"], ranker, k=args.k, min_score=args.min_score)
    calibration = threshold_report(
        json.loads(DEFAULT_THRESHOLD_QUERIES_PATH.read_text(encoding="utf-8")), ranker, min_score=args.min_score
    )
    documents = sorted({ref["source_document"] for q in data["queries"] for ref in q["relevant"]})
    report = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "collection": rag.COLLECTION_NAME,
        "embedding_model": settings.embedding_model,
        "chunks_in_corpus": len(chunks),
        "documents_covered": documents,
        "target_recall": TARGET_RECALL,
        "passed": result["recall_at_k"] >= TARGET_RECALL,
        "retrieval": result,
        "threshold": calibration,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    k = result["k"]
    print(f"Consultas: {result['total']} | documentos cubiertos: {', '.join(documents)}")
    print(f"Recall@{k} (ranking, sin umbral): {result['hits']}/{result['total']} = {result['recall_at_k']:.3f}")
    print(
        f"Recall@{k} tras min_score={args.min_score:.2f}: {result['hits_after_threshold']}/{result['total']}"
        f" = {result['recall_at_k_after_threshold']:.3f}"
    )
    for item in result["per_query"]:
        mark = "OK " if item["hit"] else "FALLO"
        print(f"  {mark} {item['id']} rank={item['rank']} score={item['relevant_score']} top={item['top']}")
    print(
        f"Umbral: dominio conservado {calibration['in_domain_kept']}/{len(calibration['in_domain'])} | ajenas sin "
        f"contexto {calibration['out_of_domain_rejected']}/{len(calibration['out_of_domain'])} | no documentadas sin "
        f"contexto {calibration['undocumented_rejected']}/{len(calibration['undocumented'])}"
    )
    print(f"Objetivo Recall@{k} >= {TARGET_RECALL:.2f}: {'CUMPLIDO' if report['passed'] else 'NO CUMPLIDO'}")
    print(f"Resultado completo: {args.output.relative_to(REPO_ROOT).as_posix()}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
