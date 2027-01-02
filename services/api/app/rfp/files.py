"""Ficheros de una RFP en disco: validación de la subida, PDF original y Markdown convertido.

    data/raw/rfps/<ticket_id>.pdf                original, tal como se recibió; nunca se sobrescribe
    data/process/rfps/<ticket_id>/document.md    artefacto convertido

El nombre en disco es el identificador aleatorio del ticket. El que puso el usuario solo se guarda, saneado, para mostrarlo:
nunca forma parte de una ruta. Las dos carpetas están ignoradas en git.
"""

import hashlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath

from app.rfp.failures import RfpError

# services/api/app/rfp/files.py → raíz del monorepo.
STORAGE_ROOT = Path(__file__).resolve().parents[4]
RAW_DIR = PurePosixPath("data/raw/rfps")
PROCESSED_DIR = PurePosixPath("data/process/rfps")

# Las RFP de muestra ocupan 2–4 KB; 10 MB admite documentos largos con imágenes sin llenar la memoria del proceso.
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_FILENAME_LENGTH = 120
# La especificación admite algún byte antes de la cabecera; los lectores la buscan en el primer KB.
_HEADER_WINDOW = 1024


class InvalidUpload(Exception):
    """El fichero no se puede aceptar. `status`: código HTTP; el mensaje está escrito para el usuario."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class StoredPdf:
    path: str
    sha256: str
    size: int


def safe_filename(name: str) -> str:
    """Nombre para mostrar: sin carpetas ni caracteres de control, y recortado sin perder la extensión."""
    base = PurePath(name.replace("\\", "/")).name
    clean = "".join(character for character in base if character.isprintable()).strip()
    if len(clean) <= MAX_FILENAME_LENGTH:
        return clean
    suffix = PurePath(clean).suffix[:10]
    return clean[: MAX_FILENAME_LENGTH - len(suffix) - 1] + "…" + suffix


def check_filename(name: str | None) -> str:
    clean = safe_filename(name or "")
    if not clean:
        raise InvalidUpload(400, "No se ha enviado ningún fichero. Adjunta un PDF en el campo 'file'.")
    if not clean.lower().endswith(".pdf"):
        raise InvalidUpload(415, f"Formato no admitido: '{clean}'. El documento debe ser un PDF.")
    return clean


def check_content(content: bytes) -> None:
    """Comprueba el contenido, no lo que declara el navegador. `content`: como mucho, `MAX_PDF_BYTES + 1` bytes."""
    if not content:
        raise InvalidUpload(422, "El fichero está vacío.")
    if len(content) > MAX_PDF_BYTES:
        raise InvalidUpload(413, f"El fichero supera el tamaño máximo de {MAX_PDF_BYTES // (1024 * 1024)} MB.")
    if b"%PDF-" not in content[:_HEADER_WINDOW]:
        raise InvalidUpload(415, "El contenido del fichero no es un PDF, aunque su nombre termine en .pdf.")


def resolve(relative: str) -> Path:
    """Ruta en disco de una ruta guardada. Solo admite las dos carpetas de RFP.

    Se comprueba la ruta escrita, sin consultar el disco: `Path.resolve()` da resultados distintos en Windows si otra subida está
    creando la carpeta en ese momento.
    """
    path = Path(relative)
    if ".." in path.parts or not any(path.is_relative_to(Path(folder)) for folder in (RAW_DIR, PROCESSED_DIR)):
        raise RfpError("pdf_missing", "ruta fuera de las carpetas de RFP")
    return STORAGE_ROOT / path


def _write(path: Path, content: bytes, mode: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode) as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())


def save_pdf(ticket_id: uuid.UUID, content: bytes) -> StoredPdf:
    """Guarda el original. Falla si ya existe (`x`) y no deja un fichero a medias."""
    relative = str(RAW_DIR / f"{ticket_id}.pdf")
    path = resolve(relative)
    try:
        _write(path, content, "xb")
    except FileExistsError:
        raise
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return StoredPdf(path=relative, sha256=hashlib.sha256(content).hexdigest(), size=len(content))


def delete_pdf(stored: StoredPdf) -> None:
    """Deshace `save_pdf` cuando no se ha podido crear el ticket."""
    resolve(stored.path).unlink(missing_ok=True)


def save_markdown(ticket_id: str, markdown: str) -> str:
    """Guarda el artefacto convertido y devuelve su ruta relativa. Repetir la conversión lo sustituye de una vez."""
    relative = str(PROCESSED_DIR / str(uuid.UUID(ticket_id)) / "document.md")
    path = resolve(relative)
    temporary = path.with_suffix(".tmp")
    _write(temporary, markdown.encode("utf-8"), "wb")
    temporary.replace(path)
    return relative
