"""Predicción de ventas de TrackFlow: funciones puras del experimento (CONTEXT-sales-forecasting.es.md).

- `dataset`: carga de solo lectura y validación del histórico `data/raw/trackflow_sales.csv`.
- `split`: separación cronológica 8 años de entrenamiento / 2 años de prueba.
- `features`: features causales (lags, estadísticas rodantes y calendario) y objetivo relativo al nivel reciente.
- `forecast`: predicción a un paso y recursiva con un modelo ya entrenado, con la dispersión entre árboles.
- `metrics`: MSE, RMSE, MAE, MAPE, R², PSI, Gini normalizado y K² de D'Agostino-Pearson.

Sin E/S salvo la lectura del CSV, sin scikit-learn y sin gráficos: el entrenamiento, la evaluación y las figuras están en
`scripts/train_sales_forecast.py`. Entorno: `data/pipelines/sales_forecast/` (proyecto uv propio).
"""
