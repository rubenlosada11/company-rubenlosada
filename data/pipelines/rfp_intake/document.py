"""PDF → Markdown y su división en bloques que se pueden citar.

MarkItDown extrae el texto. Con las tablas no basta: en la RFP formal de muestra devuelve primero una columna entera y después
la otra, así que «Propuestas» queda lejos de «28 ago 2026». Por eso las tablas se leen con pdfplumber (que MarkItDown ya usa) y
se recolocan en su sitio como tablas de Markdown.

Sin OCR: un PDF escaneado no tiene texto y el análisis se detiene con un error claro, en lugar de seguir con un Markdown vacío.
"""

import io
import re
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

import pdfplumber
from markitdown import MarkItDown, StreamInfo
from pdfminer.pdfdocument import PDFPasswordIncorrect

from app.rfp.contracts import DocumentConversion, Extract
from app.rfp.failures import RfpError
from data.pipelines.rfp_intake.metrics import measure

CONVERTER = "markitdown+pdfplumber"
MAX_PAGES = 100
# Unos 30.000 tokens: cabe de sobra en el contexto del modelo y evita que un documento enorme dispare el coste.
MAX_CHARACTERS = 120_000
# Menos letras que una frase corta en todo el documento: no hay texto real que analizar.
MIN_LETTERS = 40

_HEADING = re.compile(r"(?:\d{1,2}(?:\.\d{1,2})*\.?)\s+[^\W\d_].{0,78}")
_BULLET = re.compile(r"^[ \t]*(?:\(cid:\d+\)|[•▪●◦‣·])[ \t]*", re.MULTILINE)


@dataclass(frozen=True)
class ConvertedDocument:
    markdown: str
    conversion: DocumentConversion


@dataclass(frozen=True)
class _Layout:
    """Lo que pdfplumber sabe del PDF: las tablas y qué páginas no tienen texto."""

    pages: int
    tables: list[list[list[str]]]
    pages_without_text: list[int]


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _read_layout(content: bytes) -> _Layout:
    tables, empty = [], []
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        if len(pdf.pages) > MAX_PAGES:
            raise RfpError("document_too_long", f"{len(pdf.pages)} páginas")
        for number, page in enumerate(pdf.pages, start=1):
            if not (page.extract_text() or "").strip():
                empty.append(number)
            for table in page.extract_tables():
                rows = [[_clean(cell or "") for cell in row] for row in table]
                # Una sola columna o fila no es una tabla: suele ser un recuadro.
                if len(rows) > 1 and max(len(row) for row in rows) > 1:
                    tables.append(rows)
            page.close()
        return _Layout(len(pdf.pages), tables, empty)


def _markdown_table(rows: Sequence[Sequence[str]]) -> str:
    width = max(len(row) for row in rows)
    lines = ["| " + " | ".join([cell.replace("|", "\\|") for cell in row] + [""] * (width - len(row))) + " |" for row in rows]
    return "\n".join([lines[0], "|" + " --- |" * width, *lines[1:]])


def _place_table(paragraphs: list[str], rows: Sequence[Sequence[str]]) -> tuple[list[str], bool]:
    """Sustituye las celdas sueltas por la tabla, en el sitio de la primera.

    Solo si están todas: si falta alguna, el texto original no se toca y la tabla va al final. Nunca se pierde nada.
    """
    pending = Counter(cell for row in rows for cell in row if cell)
    header = next(cell for row in rows for cell in row if cell)
    start = next((index for index, paragraph in enumerate(paragraphs) if _clean(paragraph) == header), None)
    if start is None:
        return [*paragraphs, _markdown_table(rows)], False
    kept = paragraphs[:start] + [_markdown_table(rows)]
    for paragraph in paragraphs[start:]:
        text = _clean(paragraph)
        if pending[text] > 0:
            pending[text] -= 1
        else:
            kept.append(paragraph)
    if +pending:
        return [*paragraphs, _markdown_table(rows)], False
    return kept, True


def _normalize(text: str, tables: Sequence[Sequence[Sequence[str]]]) -> tuple[str, int]:
    """Viñetas, encabezados numerados y tablas en Markdown. No cambia ninguna palabra. Devuelve también las no recolocadas."""
    text = _BULLET.sub("- ", text.replace("\r\n", "\n").replace("\f", "\n\n").replace("\x00", ""))
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    misplaced = 0
    for rows in tables:
        paragraphs, placed = _place_table(paragraphs, rows)
        misplaced += not placed
    paragraphs = [f"## {part}" if _HEADING.fullmatch(part) and part[-1] not in ".;:,?!" else part for part in paragraphs]
    return "\n\n".join(paragraphs) + "\n", misplaced


def convert_pdf(content: bytes) -> ConvertedDocument:
    """Convierte el PDF. `RfpError` permanente si está protegido, dañado, sin texto o es demasiado largo."""
    started = time.perf_counter()
    try:
        layout = _read_layout(content)
        text = (
            MarkItDown(enable_plugins=False)
            .convert_stream(io.BytesIO(content), stream_info=StreamInfo(extension=".pdf", mimetype="application/pdf"))
            .text_content
        )
    except RfpError:
        raise
    except Exception as error:
        # Los analizadores de PDF lanzan de todo ante un fichero dañado. Solo se conserva el tipo.
        encrypted = _is_password_error(error)
        raise RfpError("pdf_encrypted" if encrypted else "pdf_unreadable", type(error).__name__) from None
    markdown, misplaced = _normalize(text, layout.tables)
    if sum(character.isalpha() for character in markdown) < MIN_LETTERS:
        raise RfpError("pdf_without_text", f"{layout.pages} páginas")
    if len(markdown) > MAX_CHARACTERS:
        raise RfpError("document_too_long", f"{len(markdown)} caracteres")

    warnings = []
    if layout.pages_without_text:
        pages = ", ".join(map(str, layout.pages_without_text))
        warnings.append(f"Páginas sin texto que se pueda extraer (¿imágenes o escaneos?): {pages}. Revísalas en el PDF.")
    if misplaced:
        warnings.append("Alguna tabla no se pudo recolocar en su sitio y está al final del documento convertido.")
    metrics = measure(
        markdown,
        pages=layout.pages,
        tables=len(layout.tables),
        sections=sum(line.startswith("#") for line in markdown.splitlines()),
        pdf_bytes=len(content),
        conversion_ms=round((time.perf_counter() - started) * 1000),
    )
    return ConvertedDocument(
        markdown,
        DocumentConversion(converter=CONVERTER, converted_at=datetime.now(UTC), warnings=warnings, metrics=metrics),
    )


def _is_password_error(error: BaseException | None) -> bool:
    """pdfplumber envuelve la excepción de pdfminer: se mira la cadena y los argumentos."""
    while error is not None:
        if any(isinstance(item, PDFPasswordIncorrect) for item in (error, *error.args)):
            return True
        error = error.__cause__ or error.__context__
    return False


def split_blocks(markdown: str) -> list[Extract]:
    """Un bloque por párrafo, lista o tabla, con un identificador estable (`B01`…) y la sección a la que pertenece.

    Los agentes reciben y citan bloques: así cada departamento lee solo lo suyo y cada dato se puede localizar.
    """
    blocks: list[Extract] = []
    section: str | None = None
    for part in re.split(r"\n\s*\n", markdown):
        text = part.strip()
        if not text:
            continue
        if text.startswith("#"):
            section = text.lstrip("# ").strip()
        blocks.append(Extract(block_id=f"B{len(blocks) + 1:02d}", section=section, text=text))
    return blocks
