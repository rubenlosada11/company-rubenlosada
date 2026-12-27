"""Carga perezosa del pipeline RAG (`data/pipelines/rag.py`), compartida por `/knowledge` y el agente (`app/agent/`).

La API arranca aunque `data/` no esté en el despliegue (la imagen de producción solo lleva `services/api/`): entonces
`load_rag_pipeline()` devuelve `None` y quien lo llama responde 503.
"""

import importlib
import logging
import sys
from pathlib import Path
from types import ModuleType

logger = logging.getLogger("trackflow.api")

# services/api/app/rag_pipeline.py → raíz del monorepo.
REPO_ROOT = Path(__file__).resolve().parents[3]
PIPELINE_MODULE = "data.pipelines.rag"


def load_rag_pipeline() -> ModuleType | None:
    """Módulo `data.pipelines.rag`, o `None` si no está en este despliegue (falta `data/` o una dependencia)."""
    if str(REPO_ROOT) not in sys.path:
        sys.path.append(str(REPO_ROOT))
    try:
        return importlib.import_module(PIPELINE_MODULE)
    except ModuleNotFoundError as error:
        logger.error("Base de conocimiento no disponible: no se encuentra el módulo %s", error.name)
        return None
