"""Comparación de textos sin modelo: normalizar, extraer palabras y medir cuánto se parecen dos frases."""

import hashlib
import re
import unicodedata

# Distintas formas de decir lo mismo, ya sin acentos ni terminación (`_stem`).
_SYNONYMS = {
    "transportist": "carrier",
    "courier": "carrier",
    "mensajeri": "carrier",
    "informe": "report",
    "inform": "report",
    "demor": "retras",
}

# Palabras que no dicen de qué trata una frase. Las del negocio que salen en cualquier pregunta también sobran.
_STOPWORDS = frozenset(
    """a al algo ante antes asi aun aunque cada como con contra cual cuales cuando cuanto cuantas cuantos de del desde donde
    dos e el ella ellos en entre era eres es esa ese eso esos esas esta estan estas este esto estos fue ha han hasta hay la
    las le les lo los mas me mi mis mucho muy nada ni no nos nosotros o os otra otro para pero poco por porque pues que
    quien se sea ser si sin sobre solo son su sus tambien tan te tener tiene tienen todo todos tras tu tus un una uno unos
    unas usted ya yo realidad hace hacer hacen hemos he siempre ahora hoy ayer
    cliente clientes trackflow envio envios paquete paquetes zona zonas mes meses semana semanas dia dias ano anos""".split()
)

_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\u00ad]")


def normalize(text: str) -> str:
    """Una línea, sin caracteres invisibles ni variantes de ancho: lo que se ve es lo que se valida y se guarda."""
    visible = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    printable = "".join(" " if unicodedata.category(char).startswith("C") else char for char in visible)
    return re.sub(r"\s+", " ", printable).strip()


def plain(text: str) -> str:
    """Minúsculas y sin acentos, para comparar."""
    decomposed = unicodedata.normalize("NFKD", normalize(text).casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _stem(word: str) -> str:
    """Quita el plural y la vocal final: «retrasos» y «retraso» cuentan como la misma palabra."""
    if len(word) > 3 and not word.isdigit():
        word = word.removesuffix("s")
        if len(word) > 3 and word[-1] in "aeo":
            word = word[:-1]
    return _SYNONYMS.get(word, word)


def words(text: str) -> frozenset[str]:
    return frozenset(_stem(word) for word in re.findall(r"[a-z0-9]+", plain(text)))


def significant_words(text: str) -> frozenset[str]:
    return frozenset(
        _stem(word) for word in re.findall(r"[a-z0-9]+", plain(text)) if word not in _STOPWORDS and len(word) > 1
    )


def numbers(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"\d+(?:[.,]\d+)*", normalize(text)))


def contains(text: str, fragment: str) -> bool:
    """`fragment` está en `text`, palabra por palabra y en el mismo orden. No cuentan acentos, mayúsculas ni puntuación."""

    def flat(value: str) -> str:
        return " ".join(re.findall(r"[a-z0-9]+", plain(value)))

    return bool(flat(fragment)) and f" {flat(fragment)} " in f" {flat(text)} "


def fingerprint(text: str) -> str:
    """Huella de las palabras, en orden. La puntuación y las mayúsculas no la cambian."""
    return hashlib.sha256(" ".join(re.findall(r"[a-z0-9]+", plain(text))).encode()).hexdigest()


def same_meaning(first: str, second: str) -> bool:
    """Dicen lo mismo con otra forma: las mismas palabras significativas, las mismas cifras y la misma negación.

    Es estricto a propósito: cambiar o añadir una sola («Teruel» por «Zaragoza») es otro hecho. Ante la duda se pregunta al
    usuario, en vez de dar por sabido algo que no lo está.
    """
    a, b = significant_words(first), significant_words(second)
    return bool(a) and a == b and numbers(first) == numbers(second) and _denies(first) == _denies(second)


def repeats(content: str, evidence: str, known_content: str, known_evidence: str | None) -> bool:
    """El usuario ha vuelto a contar lo mismo, aunque el modelo lo haya redactado de otra forma.

    Se mira lo que ha escrito él (`evidence`): si no trae ninguna palabra ni cifra nueva, no es un hecho nuevo.
    """
    if same_meaning(content, known_content):
        return True
    known = f"{known_content} {known_evidence or ''}"
    return (
        bool(significant_words(evidence))
        and significant_words(evidence) <= significant_words(known)
        and numbers(evidence) <= numbers(known)
        and _denies(content) == _denies(known_content)
    )


def _denies(text: str) -> bool:
    return not {"no", "ni", "nunca", "tampoc"}.isdisjoint(words(text))
