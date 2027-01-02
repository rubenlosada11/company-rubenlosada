"""Puente entre el worker y el grafo de `data/pipelines/rfp_intake/`.

La importación es perezosa, como en `app/reporting/runner.py`: la API arranca aunque `data/` no esté en el despliegue.
"""

import importlib
import sys
from types import ModuleType

from app.rfp.failures import RfpError
from app.rfp.files import STORAGE_ROOT

PIPELINE_MODULE = "data.pipelines.rfp_intake.graph"


def load_pipeline() -> ModuleType:
    """Módulo del grafo. `RfpError` permanente si falta en este despliegue."""
    root = str(STORAGE_ROOT)
    if root not in sys.path:
        sys.path.append(root)
    try:
        return importlib.import_module(PIPELINE_MODULE)
    except ModuleNotFoundError as error:
        raise RfpError("pipeline_unavailable", f"no se encuentra {error.name}") from None
