"""Métricas del documento convertido. Sirven para estimar lo que cuesta procesarlo, no para juzgar cómo está escrito.

`py-readability-metrics` implementa Flesch, Flesch-Kincaid y Gunning Fog, que están calibradas con textos en **inglés**: cuentan
sílabas con las reglas del inglés y su escala es la de los cursos escolares de EE. UU. Aplicadas a un texto en español dan un
número, pero no significa nada. Por eso solo se calculan con documentos en inglés de 100 palabras o más (el mínimo de la
librería); en los demás casos quedan en `None` con el motivo.
"""

import re

from readability.scorers import Flesch, FleschKincaid, GunningFog
from readability.text import Analyzer

from app.rfp.contracts import DocumentMetrics, Readability

MIN_WORDS = 100
_CHARACTERS_PER_TOKEN = 4

_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?")
# Palabras frecuentes que existen en un idioma y no en el otro.
_SPANISH = frozenset("el la los las un una unos unas de del y en que por para con se su sus es son nuestro más está como al".split())
_ENGLISH = frozenset("the an of and to in that for with is are our we you your this be will must have has on at by from".split())


class _OfflineAnalyzer(Analyzer):
    """Cuenta las frases sin el modelo `punkt` de NLTK, que habría que descargar de Internet en cada despliegue."""

    def _tokenize_sentences(self, text: str) -> list[str]:
        return [part for part in re.split(r"(?<=[.!?])\s+|\n\s*\n|\n(?=[-|#])", text) if _WORD.search(part)]


def detect_language(text: str) -> str:
    """`es`, `en`, `mixed` (ninguno llega al 80 % de las palabras reconocidas) o `unknown`."""
    words = [word.casefold() for word in _WORD.findall(text)]
    spanish = sum(word in _SPANISH for word in words)
    english = sum(word in _ENGLISH for word in words)
    recognized = spanish + english
    if recognized < 5:
        return "unknown"
    if spanish >= 0.8 * recognized:
        return "es"
    return "en" if english >= 0.8 * recognized else "mixed"


def _readability(text: str, language: str) -> Readability:
    if language != "en":
        return Readability(
            applicable=False, reason="Estas escalas solo son válidas para textos en inglés y el documento no lo está."
        )
    statistics = _OfflineAnalyzer().analyze(text)
    if statistics.num_words < MIN_WORDS:
        return Readability(applicable=False, reason=f"El documento tiene menos de {MIN_WORDS} palabras.")
    return Readability(
        applicable=True,
        flesch_reading_ease=round(Flesch(statistics).score().score, 1),
        flesch_kincaid_grade=round(FleschKincaid(statistics).score().score, 1),
        gunning_fog=round(GunningFog(statistics).score().score, 1),
    )


def measure(
    markdown: str, *, pages: int, tables: int, sections: int, pdf_bytes: int, conversion_ms: int
) -> DocumentMetrics:
    language = detect_language(markdown)
    return DocumentMetrics(
        characters=len(markdown),
        words=len(_WORD.findall(markdown)),
        sections=sections,
        pages=pages,
        tables=tables,
        estimated_tokens=round(len(markdown) / _CHARACTERS_PER_TOKEN),
        pdf_bytes=pdf_bytes,
        markdown_bytes=len(markdown.encode("utf-8")),
        conversion_ms=conversion_ms,
        language=language,
        readability=_readability(markdown, language),
    )
