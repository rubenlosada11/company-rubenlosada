"""Conversión de una RFP: PDF → Markdown, bloques, métricas y comprobación de citas.

Ejecución, desde la raíz del monorepo:

    uv run --project services/api python -m pytest tests/pipelines/test_rfp_document.py
"""

import pytest

pytest.importorskip("markitdown", reason="necesita el entorno de services/api")

from app.rfp.contracts import Extract
from app.rfp.failures import RfpError
from rfp_double import LUNA, MODAVIVA, RAPIDSHIP, make_pdf

from data.pipelines.rfp_intake import document
from data.pipelines.rfp_intake.evidence import amount_in, find_evidence, grounded, numbers

LINES = ["We are a small brand looking for a logistics partner in the US.", "Please send us a proposal this month."]


@pytest.fixture(scope="module")
def modaviva():
    return document.convert_pdf(MODAVIVA.read_bytes())


def test_the_formal_rfp_keeps_its_sections_lists_and_tables(modaviva):
    metrics = modaviva.conversion.metrics
    assert (metrics.pages, metrics.sections, metrics.tables, metrics.language) == (2, 6, 2, "es")
    assert modaviva.conversion.warnings == []
    assert "| Propuestas | 28 ago 2026 |" in modaviva.markdown
    assert "## 2. Scope of Work / Services Requested\n\n- Almacenamiento de aproximadamente 15.000 SKUs" in modaviva.markdown
    assert "(cid:" not in modaviva.markdown


def test_blocks_are_citable_and_know_their_section(modaviva):
    blocks = document.split_blocks(modaviva.markdown)
    assert [block.block_id for block in blocks] == [f"B{number:02d}" for number in range(1, len(blocks) + 1)]
    returns = next(block for block in blocks if "Gestión de devoluciones: inspección" in block.text)
    assert returns.section == "2. Scope of Work / Services Requested"
    assert blocks == document.split_blocks(modaviva.markdown)


def test_readability_is_only_computed_where_it_means_something(modaviva):
    spanish = modaviva.conversion.metrics.readability
    assert not spanish.applicable and "inglés" in spanish.reason and spanish.flesch_reading_ease is None
    english = document.convert_pdf(LUNA.read_bytes()).conversion.metrics
    assert english.language == "en" and english.readability.applicable and english.readability.reason is None
    assert (english.readability.flesch_reading_ease, english.readability.flesch_kincaid_grade) == (64.5, 7.5)
    short = document.convert_pdf(RAPIDSHIP.read_bytes()).conversion.metrics.readability
    assert not short.applicable and "100 palabras" in short.reason


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (b"%PDF-1.4\nesto no es un PDF de verdad", "pdf_unreadable"),
        (MODAVIVA.read_bytes()[:900], "pdf_unreadable"),
        (make_pdf(LINES, encrypted=True), "pdf_encrypted"),
        (make_pdf([]), "pdf_without_text"),
        (make_pdf(["Hola"]), "pdf_without_text"),
    ],
    ids=["basura", "truncado", "con contraseña", "sin texto", "casi sin texto"],
)
def test_a_document_that_cannot_be_read_is_a_permanent_error(content, code):
    with pytest.raises(RfpError) as caught:
        document.convert_pdf(content)
    assert caught.value.code == code and not caught.value.transient


def test_a_document_that_is_too_long_is_rejected_before_any_model_call(monkeypatch):
    monkeypatch.setattr(document, "MAX_CHARACTERS", 60)
    with pytest.raises(RfpError, match="document_too_long"):
        document.convert_pdf(make_pdf(LINES))
    monkeypatch.setattr(document, "MAX_PAGES", 0)
    with pytest.raises(RfpError, match="páginas"):
        document.convert_pdf(make_pdf(LINES))


def test_a_table_that_cannot_be_placed_is_kept_at_the_end_without_losing_text():
    rows = [["Hito", "Fecha"], ["Entrega", "28 ago"]]
    markdown, misplaced = document._normalize("Hito\n\nFecha\n\nEntrega\n\nOtra cosa", [rows])
    assert misplaced == 1 and "Otra cosa" in markdown and markdown.strip().endswith("| Entrega | 28 ago |")


# --- Citas y cifras ----------------------------------------------------------------------------------------------------

BLOCKS = [
    Extract(block_id="B01", section=None, text="We ship **5,000 orders** a\nmonth — across the US."),
    Extract(block_id="B02", section="2. Alcance", text="- Almacenamiento de 15.000 SKUs"),
]


def test_a_quote_is_located_despite_line_breaks_and_markdown():
    found = find_evidence("5,000 orders a month - across the US", "B01", BLOCKS)
    assert found.block_id == "B01"


def test_the_wrong_block_is_corrected_and_an_invented_quote_is_not_found():
    found = find_evidence("- Almacenamiento de 15.000 SKUs", "B01", BLOCKS)
    assert (found.block_id, found.section) == ("B02", "2. Alcance")
    assert found.quote == "Almacenamiento de 15.000 SKUs"
    for quote in ("8,000 orders a month", "", "a", None):
        assert find_evidence(quote, "B01", BLOCKS) is None


def test_numbers_ignore_separators_and_catch_invented_ones():
    assert numbers("15.000 o 15,000 o 15000") == {"15000"}
    assert grounded("Unos 5.000 pedidos", ["5,000 orders"]) and not grounded("Unos 6.000 pedidos", ["5,000 orders"])
    assert amount_in(5000, "5,000 orders") and not amount_in(60000, "5,000 orders a month")
