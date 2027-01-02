"""Un agente por departamento. Cada módulo define qué datos busca el suyo, cómo se le instruye y qué reglas de TrackFlow revisa.

`base.py` solo tiene la mecánica común: preguntar, comprobar las citas y las cifras, y convertir lo que falta en preguntas.
"""

from data.pipelines.rfp_intake.workers import lastmile, reverse, warehouse
from data.pipelines.rfp_intake.workers.base import Worker, analyze

WORKERS: dict[str, Worker] = {
    worker.department_id: worker for worker in (warehouse.WORKER, lastmile.WORKER, reverse.WORKER)
}

__all__ = ["WORKERS", "Worker", "analyze"]
