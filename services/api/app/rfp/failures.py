"""Fallos técnicos del análisis de una RFP. Ninguno es un rechazo de negocio: el documento sigue sin clasificar o a medias.

El ticket guarda el código y un mensaje fijo en español. El error original, sin datos del documento, queda en el log y en la
DLQ de Celery (`app/tasks/dead_letters.py`).
"""

MESSAGES = {
    "queue_unavailable": "No se pudo poner en cola el análisis porque la cola de tareas no respondía. Vuelve a intentarlo.",
    "pipeline_unavailable": "El análisis de RFP no está disponible en este despliegue.",
    "pdf_missing": "No se encuentra el PDF guardado. Vuelve a subir el documento.",
    "pdf_encrypted": "El PDF está protegido con contraseña. Pide al cliente una versión sin proteger.",
    "pdf_unreadable": "El PDF está dañado o no se puede leer. Pide al cliente que lo envíe de nuevo.",
    "pdf_without_text": (
        "El PDF no contiene texto que se pueda extraer; probablemente es un escaneo. Pide al cliente el documento original."
    ),
    "document_too_long": "El documento supera el tamaño que se puede analizar de una vez.",
    "model_not_configured": "El modelo de IA no está configurado en el servidor.",
    "model_unavailable": "El modelo de IA no respondió. Se puede reintentar: se conserva lo ya analizado.",
    "invalid_model_output": (
        "El modelo de IA devolvió un resultado que no supera las comprobaciones. Se puede reintentar: se conserva lo ya "
        "analizado."
    ),
    "storage_unavailable": "La base de datos no respondió durante el análisis. Se puede reintentar.",
    "time_limit": "El análisis superó su tiempo máximo. Se puede reintentar: se conserva lo ya analizado.",
    "expired": "Ningún proceso recogió el análisis a tiempo. Vuelve a intentarlo.",
    "unexpected_error": "El análisis falló por un error inesperado. Si se repite al reintentar, avisa al equipo técnico.",
}

# Repetir el análisis del mismo fichero daría el mismo error: hay que subir otro documento.
NOT_RETRYABLE = frozenset({"pdf_missing", "pdf_encrypted", "pdf_unreadable", "pdf_without_text", "document_too_long"})


class RfpError(Exception):
    """Fallo técnico con su código. `transient`: merece la pena que Celery lo reintente (`app/tasks/base.py`)."""

    def __init__(self, code: str, detail: str = "", *, transient: bool = False) -> None:
        if code not in MESSAGES:
            raise ValueError(f"Código de fallo desconocido: {code}")
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.transient = transient


class RfpStorageError(RfpError):
    """No se ha podido leer o escribir en la base. El mensaje es solo el tipo de error."""

    def __init__(self, detail: str, *, transient: bool = False) -> None:
        super().__init__("storage_unavailable", detail, transient=transient)


class TicketSuperseded(Exception):
    """El ticket ya no es de esta tarea: ha terminado o se ha reencolado con otra. No es un fallo; no hay nada que hacer."""


def error_code(error: BaseException | None) -> str:
    """Código del primer `RfpError` de la cadena de causas."""
    while error is not None:
        if isinstance(error, RfpError):
            return error.code
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return "unexpected_error"
