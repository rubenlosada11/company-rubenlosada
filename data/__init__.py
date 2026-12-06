"""Código de datos de TrackFlow importable desde la raíz del monorepo (`data.pipelines`, `data.process`).

- `data/pipelines/`: pipelines orquestados con Prefect 3 (punto de entrada `data/pipelines/pipeline.py`).
- `data/process/`: transformaciones reutilizables, puras (Pandas, sin base de datos ni Prefect).
- `data/raw/` y `data/eval/`: datos de origen y resultados de evaluación. Las salidas de ejecución de los pipelines se
  ignoran en git; se versionan el dataset de ventas (`data/raw/trackflow_sales.csv`) y los resultados del modelo de
  predicción de ventas (`data/eval/sales_forecast/`), ver sus README.
"""
