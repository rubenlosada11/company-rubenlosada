"""Comprobaciones por código de lo que dicen los modelos: la cita existe en el documento y las cifras salen de él.

Ningún dato entra en el resultado solo porque un modelo lo afirme. El que no supera la comprobación se descarta y queda un aviso.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence

from app.rfp.contracts import Alert, Evidence, Extract

_QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "«": '"', "»": '"', "–": "-", "—": "-", "\u00a0": " "})
_NUMBER = re.compile(r"\d+(?:[.,'\u00a0 ]\d{3})*(?:[.,]\d+)?")
MIN_QUOTE_LENGTH = 3


def _plain(text: str) -> str:
    """Sin mayúsculas, marcas de Markdown ni diferencias de espacios y comillas: el modelo las cambia al copiar."""
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES).casefold()
    return re.sub(r"\s+", " ", re.sub(r"[|*#`]|(?:^|\n)\s*-\s", " ", text)).strip()


def find_evidence(quote: str | None, block_id: str | None, blocks: Sequence[Extract]) -> Evidence | None:
    """La cita, localizada. Si el modelo se equivoca de bloque se corrige; si no está en ninguno, `None`."""
    wanted = _plain(quote or "").strip(" .\"'…")
    if len(wanted) < MIN_QUOTE_LENGTH:
        return None
    for block in sorted(blocks, key=lambda item: item.block_id != block_id):
        if wanted in _plain(block.text):
            # Sin la viñeta ni las almohadillas con las que empieza el bloque en Markdown.
            clean = quote.strip().lstrip("-# ")
            return Evidence(quote=clean, block_id=block.block_id, section=block.section)
    return None


def numbers(text: str) -> set[str]:
    """Cifras del texto, sin separadores: «15.000», «15,000» y «15000» son la misma."""
    return {re.sub(r"\D", "", found).lstrip("0") or "0" for found in _NUMBER.findall(text)}


def grounded(text: str, sources: Iterable[str]) -> bool:
    """Todas las cifras de `text` están en alguna de las fuentes."""
    return numbers(text) <= set().union(*(numbers(source) for source in sources))


def amount_in(amount: float, quote: str) -> bool:
    """La cantidad está escrita en la cita. Una calculada o deducida no lo está."""
    return numbers(f"{amount:f}".rstrip("0").rstrip(".")) <= numbers(quote)


def unverified_alert(count: int, source: str) -> Alert:
    return Alert(
        rule="unverified_claims",
        message=(
            f"{source}: se ha descartado {count} dato propuesto por la IA porque no se pudo comprobar en el documento."
            if count == 1
            else f"{source}: se han descartado {count} datos propuestos por la IA porque no se pudieron comprobar en el "
            "documento."
        ),
    )
