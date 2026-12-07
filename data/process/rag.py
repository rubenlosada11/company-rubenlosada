"""Base de conocimiento RAG de TrackFlow (Hito 7): corpus, chunking semántico, `embed()` e indexación (`setup()`).

Fuente de verdad: `CONTEXT-training-rag.md`. Diseño completo: `docs/rag/rag-design.md`.

Responsabilidades de este módulo (preparación de datos, sin recuperación ni generación):

- `load_settings()`: configuración desde variables de entorno (gateway LLM de 4Geeks y Qdrant). Nunca en el código.
- `load_corpus()`: localiza los cuatro documentos fuente del BRIEFING en `docs/company-knowledge-base/`.
- `chunk_document()`: divide un documento Markdown en unidades semánticas autocontenidas.
- `embed()`: texto → vector con el modelo de **embeddings** dedicado (nunca el de generación). Lo usan la indexación
  y la consulta (`data/pipelines/rag.py`), así ambos lados comparten modelo y preprocesado.
- `setup()`: crea o actualiza la colección `trackflow_knowledge` de forma idempotente y devuelve un resumen.

Indexación explícita, desde la raíz del monorepo:

    uv run --project services/api --env-file services/api/.env python -m data.process.rag
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import re
import sys
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import openai
from openai import OpenAI
from qdrant_client import QdrantClient, models
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

logger = logging.getLogger("trackflow.rag")

# --- Constantes del dominio (CONTEXT-training-rag.md) ------------------------------------------------------------------

# data/process/rag.py → raíz del monorepo.
REPO_ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE_BASE_DIR = REPO_ROOT / "docs" / "company-knowledge-base"

# Nombre exacto exigido por el BRIEFING (§2).
COLLECTION_NAME = "trackflow_knowledge"
COMPANY = "trackflow"
LANGUAGE = "es"

# Documento fuente (nombre de fichero, BRIEFING §2) → valor de `source_document` (BRIEFING §3).
SOURCE_DOCUMENTS: dict[str, str] = {
    "trackflow-sla-delivery.es.md": "sla-delivery",
    "trackflow-returns-policy.es.md": "returns-policy",
    "trackflow-carrier-coverage.es.md": "carrier-coverage",
    "trackflow-storage-pricing.es.md": "storage-pricing",
}

# Formatos que el parser entiende. Cualquier otro fichero se omite y se informa (nunca se convierte en silencio).
SUPPORTED_SUFFIXES = {".md"}

# Distancia coseno: Qdrant devuelve la similitud (mayor = mejor, 1 = idéntico) y normaliza los vectores él mismo, así
# que da igual que el modelo no los devuelva normalizados (pplx-embed-v1: norma ≈ 7–9, comprobado).
DISTANCE = models.Distance.COSINE

# Tamaño máximo orientativo de un chunk (caracteres del cuerpo). Los documentos actuales quedan muy por debajo (cada
# unidad semántica ocupa 150–500 caracteres); solo una sección más larga se partiría, por elementos de lista o frases.
MAX_CHUNK_CHARS = 1200

# Espacio de nombres de los IDs deterministas (UUIDv5). Fijo: cambiarlo reindexaría todo con IDs nuevos.
POINT_ID_NAMESPACE = uuid.UUID("6f0c7a52-3c1e-5b9a-9d55-7a1d3f6e2b10")

DEFAULT_LLM_TIMEOUT_SECONDS = 60.0
DEFAULT_QDRANT_TIMEOUT_SECONDS = 10


# --- Errores -----------------------------------------------------------------------------------------------------------


class RagError(RuntimeError):
    """Error del sistema RAG. Los mensajes nunca incluyen claves ni el texto completo de la consulta."""


class RagConfigError(RagError):
    """Falta configuración (variables de entorno) o es incoherente."""


class CorpusError(RagError):
    """Falta un documento fuente o no se puede interpretar."""


class EmbeddingError(RagError):
    """El modelo de embeddings falló o devolvió un vector no válido."""


class VectorStoreError(RagError):
    """Qdrant no está disponible o la colección no es compatible."""


# --- Configuración -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RagSettings:
    """Configuración del RAG. `repr` oculta la clave para que nunca acabe en un log o una traza."""

    llm_api_key: str = field(repr=False)
    llm_base_url: str
    embedding_model: str
    generation_model: str
    embedding_dimension: int
    qdrant_url: str
    qdrant_api_key: str | None = field(default=None, repr=False)
    llm_timeout_seconds: float = DEFAULT_LLM_TIMEOUT_SECONDS


def _env(name: str, environ: dict[str, str]) -> str:
    return environ.get(name, "").strip().strip('"').strip("'")


def load_settings(environ: dict[str, str] | None = None) -> RagSettings:
    """Lee la configuración de las variables de entorno (`services/api/.env.example` documenta cada una)."""
    env = dict(os.environ if environ is None else environ)
    missing = [
        name
        for name in ("GEEKS_LLM_API_KEY", "GEEKS_LLM_BASE_URL", "RAG_EMBEDDING_MODEL", "RAG_GENERATION_MODEL")
        if not _env(name, env)
    ]
    if missing:
        raise RagConfigError(f"Faltan variables de entorno del RAG: {', '.join(missing)}")
    embedding_model = _env("RAG_EMBEDDING_MODEL", env)
    generation_model = _env("RAG_GENERATION_MODEL", env)
    if embedding_model == generation_model:
        # Requisito del hito: dos modelos con dos trabajos distintos.
        raise RagConfigError("RAG_EMBEDDING_MODEL y RAG_GENERATION_MODEL deben ser modelos distintos")
    try:
        dimension = int(_env("RAG_EMBEDDING_DIMENSION", env) or 1024)
    except ValueError:
        raise RagConfigError("RAG_EMBEDDING_DIMENSION debe ser un número entero") from None
    if dimension <= 0:
        raise RagConfigError("RAG_EMBEDDING_DIMENSION debe ser positiva")
    return RagSettings(
        llm_api_key=_env("GEEKS_LLM_API_KEY", env),
        llm_base_url=_env("GEEKS_LLM_BASE_URL", env),
        embedding_model=embedding_model,
        generation_model=generation_model,
        embedding_dimension=dimension,
        qdrant_url=_env("QDRANT_URL", env) or "http://127.0.0.1:6333",
        qdrant_api_key=_env("QDRANT_API_KEY", env) or None,
    )


@lru_cache(maxsize=4)
def get_llm_client(settings: RagSettings) -> OpenAI:
    """Cliente del gateway de 4Geeks (API compatible con OpenAI). Uno por configuración, reutilizado entre llamadas."""
    return OpenAI(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        timeout=settings.llm_timeout_seconds,
        max_retries=2,
    )


@lru_cache(maxsize=4)
def get_qdrant_client(settings: RagSettings) -> QdrantClient:
    """Cliente REST de Qdrant. Uno por configuración, reutilizado entre llamadas."""
    return QdrantClient(
        url=settings.qdrant_url, api_key=settings.qdrant_api_key, timeout=DEFAULT_QDRANT_TIMEOUT_SECONDS
    )


# --- embed() -----------------------------------------------------------------------------------------------------------


def embed(text: str, *, settings: RagSettings | None = None) -> list[float]:
    """Vector de `text` con el modelo de embeddings dedicado (`RAG_EMBEDDING_MODEL`).

    Se usa igual al indexar los chunks y al consultar: el único preprocesado es quitar espacios en los extremos. No se
    normaliza el vector (la distancia coseno de Qdrant ya lo hace). Errores: `TypeError`/`ValueError` si no es texto o está vacío,
    `EmbeddingError` si el proveedor falla o el vector no es válido (dimensión, valores no finitos).
    """
    if not isinstance(text, str):
        raise TypeError("El texto a vectorizar debe ser un string")
    clean = text.strip()
    if not clean:
        raise ValueError("El texto a vectorizar está vacío")
    settings = settings or load_settings()
    client = get_llm_client(settings)
    try:
        response = client.embeddings.create(model=settings.embedding_model, input=clean)
    except openai.APITimeoutError:
        raise EmbeddingError("El modelo de embeddings no respondió a tiempo") from None
    except openai.APIConnectionError:
        raise EmbeddingError("No se pudo conectar con el gateway de embeddings") from None
    except openai.APIStatusError as error:
        # Solo el código HTTP: el cuerpo del error del proveedor puede repetir datos de la petición.
        raise EmbeddingError(f"El modelo de embeddings respondió con error HTTP {error.status_code}") from None
    data = getattr(response, "data", None) or []
    if len(data) != 1:
        raise EmbeddingError(f"Respuesta de embeddings inesperada: {len(data)} vectores en lugar de 1")
    vector = data[0].embedding
    if not isinstance(vector, list) or not vector:
        raise EmbeddingError("El modelo de embeddings devolvió un vector vacío o con formato inesperado")
    if len(vector) != settings.embedding_dimension:
        raise EmbeddingError(
            f"Dimensión inesperada: {len(vector)} (se esperaba {settings.embedding_dimension}, RAG_EMBEDDING_DIMENSION)"
        )
    if not all(isinstance(x, int | float) and math.isfinite(x) for x in vector):
        raise EmbeddingError("El vector contiene valores no numéricos o no finitos")
    if not any(vector):
        raise EmbeddingError("El modelo de embeddings devolvió un vector nulo")
    return [float(x) for x in vector]


# --- Corpus y chunking -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceDocument:
    source_document: str
    path: Path
    text: str


@dataclass(frozen=True)
class Chunk:
    source_document: str
    section: str
    chunk_index: int
    text: str
    source_path: str

    @property
    def point_id(self) -> str:
        """ID determinista: mismo documento y posición → mismo punto. Volver a indexar sobrescribe, no duplica."""
        return str(uuid.uuid5(POINT_ID_NAMESPACE, f"{COMPANY}:{self.source_document}:{self.chunk_index}"))

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def payload(self, embedding_model: str) -> dict[str, Any]:
        """Payload del punto en Qdrant: campos del BRIEFING §3 más trazabilidad (fichero, hash y modelo)."""
        return {
            "company": COMPANY,
            "source_document": self.source_document,
            "section": self.section,
            "language": LANGUAGE,
            "chunk_index": self.chunk_index,
            "text": self.text,
            "source_path": self.source_path,
            "content_hash": self.content_hash,
            "embedding_model": embedding_model,
        }


@dataclass
class CorpusScan:
    documents: list[SourceDocument]
    skipped: list[dict[str, str]]


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def load_corpus(knowledge_base_dir: Path = KNOWLEDGE_BASE_DIR) -> CorpusScan:
    """Los cuatro documentos fuente del BRIEFING, buscados en `knowledge_base_dir` y sus subcarpetas.

    Cualquier otro fichero se omite con su motivo. Si falta un documento fuente, está duplicado, vacío o no es UTF-8,
    `CorpusError`: indexar un corpus incompleto daría respuestas incompletas sin avisar.
    """
    if not knowledge_base_dir.is_dir():
        raise CorpusError(f"No existe la carpeta de la base de conocimiento: {knowledge_base_dir}")
    found: dict[str, list[Path]] = {name: [] for name in SOURCE_DOCUMENTS}
    skipped: list[dict[str, str]] = []
    for path in sorted(p for p in knowledge_base_dir.rglob("*") if p.is_file()):
        rel = _relative(path, knowledge_base_dir)
        if path.name in SOURCE_DOCUMENTS:
            found[path.name].append(path)
        elif path.suffix.lower() not in SUPPORTED_SUFFIXES:
            skipped.append({"file": rel, "reason": f"formato no soportado ({path.suffix or 'sin extensión'})"})
        else:
            skipped.append(
                {"file": rel, "reason": "no es un documento fuente del BRIEFING (CONTEXT-training-rag.md §2)"}
            )
    missing = [name for name, paths in found.items() if not paths]
    if missing:
        raise CorpusError(f"Faltan documentos fuente en {knowledge_base_dir}: {', '.join(missing)}")
    duplicated = [name for name, paths in found.items() if len(paths) > 1]
    if duplicated:
        raise CorpusError(f"Documentos fuente duplicados (¿cuál es el bueno?): {', '.join(duplicated)}")
    documents = []
    for name, slug in SOURCE_DOCUMENTS.items():
        path = found[name][0]
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise CorpusError(f"{name} no es texto UTF-8: no se indexa a ciegas") from None
        if not text.strip():
            raise CorpusError(f"{name} está vacío")
        documents.append(SourceDocument(source_document=slug, path=path, text=text))
    return CorpusScan(documents=documents, skipped=skipped)


_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


def _unwrap(lines: Sequence[str]) -> str:
    """Une las líneas cortadas a mano de un bloque; cada elemento de lista empieza línea nueva."""
    out: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if not out or _LIST_ITEM.match(raw):
            out.append(line)
        else:
            out[-1] = f"{out[-1]} {line}"
    return "\n".join(out)


def _blocks(lines: Sequence[str]) -> list[str]:
    """Bloques separados por líneas en blanco, ya desenvueltos."""
    blocks: list[str] = []
    current: list[str] = []
    for line in [*lines, ""]:
        if line.strip():
            current.append(line)
        elif current:
            blocks.append(_unwrap(current))
            current = []
    return blocks


def _semantic_units(blocks: Sequence[str]) -> list[str]:
    """Agrupa bloques que solo tienen sentido juntos.

    Un bloque que termina en «:» («funciona así:», «según el país:») introduce lo que sigue: se une al bloque
    siguiente para que la lista nunca quede separada de la regla que la encabeza.
    """
    units: list[str] = []
    pending_intro: str | None = None
    for block in blocks:
        if pending_intro is not None:
            block = f"{pending_intro}\n{block}"
            pending_intro = None
        if block.rstrip().endswith(":"):
            pending_intro = block
            continue
        units.append(block)
    if pending_intro is not None:
        units.append(pending_intro)
    return units


def _split_long(unit: str, max_chars: int) -> list[str]:
    """Parte una unidad demasiado larga por elementos de lista (o frases), repitiendo su encabezado en cada parte.

    El solapamiento es solo la frase introductoria: sin ella, una parte de la lista no se entendería sola.
    """
    if len(unit) <= max_chars:
        return [unit]
    lines = unit.split("\n")
    intro = lines[0] if lines[0].rstrip().endswith(":") else ""
    items = lines[1:] if intro else lines
    separator = "\n"  # elementos de lista: uno por línea
    if len(items) <= 1:
        items = re.split(r"(?<=[.;])\s+", items[0] if items else unit)
        separator = " "  # frases de un mismo párrafo

    def render(group: list[str]) -> str:
        body = separator.join(group)
        return f"{intro}\n{body}" if intro else body

    parts: list[str] = []
    current: list[str] = []
    for item in items:
        if current and len(render([*current, item])) > max_chars:
            parts.append(render(current))
            current = [item]
        else:
            current.append(item)
    if current:
        parts.append(render(current))
    return parts


def chunk_document(
    text: str, *, source_document: str, source_path: str = "", max_chars: int = MAX_CHUNK_CHARS
) -> list[Chunk]:
    """Chunks semánticos de un documento Markdown.

    1. Secciones por encabezados (`#`…`######`); `section` es la ruta de encabezados («Título › Subtítulo»).
    2. Dentro de cada sección, bloques por líneas en blanco; un párrafo = una regla con sus condiciones y excepciones.
    3. Una introducción terminada en «:» va siempre con su lista (pasos, servicios, tarifas, transportistas).
    4. Solo si una unidad supera `max_chars` se parte por elementos de lista o frases (nunca a mitad de frase).
    5. Cada chunk empieza por el título de su sección, para entenderse sin el resto del documento.
    """
    headings: list[tuple[int, str]] = []  # (nivel, título) de los encabezados abiertos
    sections: list[tuple[str, list[str]]] = []
    body: list[str] = []

    def flush() -> None:
        if any(line.strip() for line in body):
            sections.append((" › ".join(title for _, title in headings) or source_document, list(body)))
        body.clear()

    for line in text.splitlines():
        match = _HEADING.match(line)
        if match:
            flush()
            level = len(match.group(1))
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, match.group(2).strip()))
        else:
            body.append(line)
    flush()

    chunks: list[Chunk] = []
    for section, lines in sections:
        for unit in _semantic_units(_blocks(lines)):
            for part in _split_long(unit, max_chars):
                chunks.append(
                    Chunk(
                        source_document=source_document,
                        section=section,
                        chunk_index=len(chunks),
                        text=f"{section}\n\n{part}",
                        source_path=source_path,
                    )
                )
    return chunks


def build_chunks(scan: CorpusScan) -> list[Chunk]:
    chunks: list[Chunk] = []
    for document in scan.documents:
        chunks.extend(
            chunk_document(
                document.text,
                source_document=document.source_document,
                source_path=_relative(document.path, REPO_ROOT),
            )
        )
    return chunks


# --- setup() -----------------------------------------------------------------------------------------------------------


def _company_filter() -> models.Filter:
    return models.Filter(must=[models.FieldCondition(key="company", match=models.MatchValue(value=COMPANY))])


def _is_local(client: QdrantClient) -> bool:
    """`True` con el modo embebido de qdrant-client (`:memory:` o `path=`), sin servidor."""
    return type(getattr(client, "_client", None)).__name__ == "QdrantLocal"


def ensure_collection(client: QdrantClient, dimension: int, *, recreate: bool = False) -> bool:
    """Crea la colección si no existe; si existe, comprueba que su vector es compatible. Devuelve si la ha creado.

    Con `recreate=True` borra **solo** `trackflow_knowledge` y la crea de nuevo (p. ej. al cambiar de modelo de
    embeddings y de dimensión). Nunca toca otras colecciones.
    """
    exists = client.collection_exists(COLLECTION_NAME)
    if exists and recreate:
        client.delete_collection(COLLECTION_NAME)
        exists = False
    if exists:
        vectors = client.get_collection(COLLECTION_NAME).config.params.vectors
        if not isinstance(vectors, models.VectorParams) or vectors.size != dimension or vectors.distance != DISTANCE:
            raise VectorStoreError(
                f"La colección {COLLECTION_NAME} existe con otra configuración de vector "
                f"({getattr(vectors, 'size', '?')}, {getattr(vectors, 'distance', '?')}); se esperaba "
                f"({dimension}, {DISTANCE}). Reindexa con --recreate si has cambiado de modelo de embeddings."
            )
        return False
    client.create_collection(COLLECTION_NAME, vectors_config=models.VectorParams(size=dimension, distance=DISTANCE))
    # Índices de payload para filtrar por empresa y documento sin recorrer toda la colección. El modo local de
    # qdrant-client (tests) no los usa y avisa: con un servidor Qdrant sí se crean.
    if not _is_local(client):
        for key in ("company", "source_document"):
            client.create_payload_index(COLLECTION_NAME, field_name=key, field_schema=models.PayloadSchemaType.KEYWORD)
    return True


def _existing_points(client: QdrantClient) -> dict[str, dict[str, Any]]:
    """Puntos de TrackFlow ya indexados: id → payload (sin vectores)."""
    existing: dict[str, dict[str, Any]] = {}
    offset = None
    while True:
        points, offset = client.scroll(
            COLLECTION_NAME,
            scroll_filter=_company_filter(),
            limit=256,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        for point in points:
            existing[str(point.id)] = dict(point.payload or {})
        if offset is None:
            return existing


@dataclass
class IndexSummary:
    collection: str
    created_collection: bool
    vector_size: int
    distance: str
    embedding_model: str
    documents: list[dict[str, Any]]
    skipped: list[dict[str, str]]
    total_chunks: int
    embedded: int
    unchanged: int
    deleted: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def setup(
    *,
    knowledge_base_dir: Path = KNOWLEDGE_BASE_DIR,
    settings: RagSettings | None = None,
    client: QdrantClient | None = None,
    embedder: Callable[[str], list[float]] | None = None,
    recreate: bool = False,
) -> IndexSummary:
    """Localiza, parsea, fragmenta, vectoriza e indexa el corpus en `trackflow_knowledge`. Idempotente.

    Estrategia: **IDs deterministas + sincronización**. Cada chunk tiene un UUIDv5 de (empresa, documento, posición):
    un `upsert` repetido sobrescribe el mismo punto en lugar de duplicarlo. Los chunks cuyo texto y modelo de
    embeddings no han cambiado (`content_hash`, `embedding_model`) no se vuelven a vectorizar (ni a gastar
    presupuesto); los modificados se re-vectorizan y sobrescriben; los que ya no existen (un documento que se acorta)
    se borran. Solo se tocan puntos con `company = trackflow` de esta colección.
    """
    settings = settings or load_settings()
    client = client or get_qdrant_client(settings)
    embedder = embedder or (lambda text: embed(text, settings=settings))

    scan = load_corpus(knowledge_base_dir)
    chunks = build_chunks(scan)
    try:
        created = ensure_collection(client, settings.embedding_dimension, recreate=recreate)
        existing = _existing_points(client)
    except (UnexpectedResponse, ResponseHandlingException) as error:
        raise VectorStoreError(f"Qdrant no disponible en {settings.qdrant_url}: {type(error).__name__}") from None

    points: list[models.PointStruct] = []
    unchanged = 0
    for chunk in chunks:
        payload = chunk.payload(settings.embedding_model)
        previous = existing.get(chunk.point_id)
        if previous == payload:
            unchanged += 1
            continue
        points.append(models.PointStruct(id=chunk.point_id, vector=embedder(chunk.text), payload=payload))

    stale = sorted(set(existing) - {chunk.point_id for chunk in chunks})
    try:
        if points:
            client.upsert(COLLECTION_NAME, points=points, wait=True)
        if stale:
            client.delete(COLLECTION_NAME, points_selector=models.PointIdsList(points=list(stale)), wait=True)
    except (UnexpectedResponse, ResponseHandlingException) as error:
        raise VectorStoreError(f"No se pudo escribir en Qdrant: {type(error).__name__}") from None

    per_document = [
        {
            "source_document": document.source_document,
            "file": _relative(document.path, REPO_ROOT),
            "chunks": sum(1 for c in chunks if c.source_document == document.source_document),
        }
        for document in scan.documents
    ]
    summary = IndexSummary(
        collection=COLLECTION_NAME,
        created_collection=created,
        vector_size=settings.embedding_dimension,
        distance=str(DISTANCE.value),
        embedding_model=settings.embedding_model,
        documents=per_document,
        skipped=scan.skipped,
        total_chunks=len(chunks),
        embedded=len(points),
        unchanged=unchanged,
        deleted=len(stale),
    )
    logger.info(
        "Indexación RAG: %d chunks (%d vectorizados, %d sin cambios, %d borrados) en %s",
        summary.total_chunks,
        summary.embedded,
        summary.unchanged,
        summary.deleted,
        COLLECTION_NAME,
    )
    return summary


def _print_summary(summary: IndexSummary, stream: Any = sys.stdout) -> None:
    print(f"Colección: {summary.collection} ({'creada' if summary.created_collection else 'existente'})", file=stream)
    print(f"Vector: {summary.vector_size} dimensiones, distancia {summary.distance}", file=stream)
    print(f"Modelo de embeddings: {summary.embedding_model}", file=stream)
    print("Documentos indexados:", file=stream)
    for doc in summary.documents:
        print(f"  - {doc['source_document']:<17} {doc['chunks']} chunks  ({doc['file']})", file=stream)
    if summary.skipped:
        print("Omitidos:", file=stream)
        for item in summary.skipped:
            print(f"  - {item['file']}: {item['reason']}", file=stream)
    print(
        f"Total: {summary.total_chunks} chunks · vectorizados {summary.embedded} · sin cambios {summary.unchanged}"
        f" · borrados {summary.deleted}",
        file=stream,
    )


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Indexa la base de conocimiento de TrackFlow en Qdrant (Hito 7).")
    parser.add_argument(
        "--recreate",
        action="store_true",
        help="Borra y crea de nuevo SOLO la colección trackflow_knowledge (p. ej. tras cambiar de modelo).",
    )
    parser.add_argument("--json", action="store_true", help="Imprime el resumen en JSON.")
    args = parser.parse_args(list(argv) if argv is not None else None)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(name)s: %(message)s")
    try:
        summary = setup(recreate=args.recreate)
    except RagError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(summary.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print_summary(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
