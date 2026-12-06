"""Predicción con un modelo ya entrenado (no entrena nada): a un paso y recursiva a varios meses.

- **A un paso** (`predict_one_step`): para cada mes `t` de prueba se usan los ingresos reales hasta `t-1`, que en la
  vida real ya se conocen al cerrar el mes anterior. El modelo **no** se reentrena con ellos: sigue siendo el ajustado
  solo con los 8 años de entrenamiento. Responde a «¿cuánto facturaremos el mes que viene?».
- **Recursiva** (`recursive_forecast`): desde el último mes de entrenamiento se predicen los 24 meses seguidos sin ver
  ningún ingreso real de la prueba; cada predicción alimenta los lags del mes siguiente. Responde a «¿cuánto
  facturaremos los próximos dos años?» y muestra cómo crece el error con el horizonte.

`tree_predictions` devuelve la predicción de cada árbol del bosque: su dispersión es una medida de la variabilidad del
**conjunto** de árboles, no un intervalo predictivo calibrado (no incluye el ruido propio de cada mes).
"""

import numpy as np
import pandas as pd

from data.process.sales_forecast.dataset import DATE_COLUMN, TARGET
from data.process.sales_forecast.features import LEVEL, MODEL_FEATURES, build_features, complete_rows, ratio_to_revenue


def tree_predictions(model, features: pd.DataFrame) -> np.ndarray:
    """Predicción del ratio por cada árbol, forma `(n_árboles, n_filas)`. Exige un bosque ajustado (`estimators_`)."""
    estimators = getattr(model, "estimators_", None)
    if estimators is None:
        raise TypeError("El modelo no expone `estimators_`: la dispersión entre árboles solo existe en un bosque.")
    matrix = features[MODEL_FEATURES].to_numpy(dtype=float)  # los árboles se ajustaron sin nombres de columna
    return np.stack([tree.predict(matrix) for tree in estimators])


def _frame(months, ratio, level, per_tree, quantiles) -> pd.DataFrame:
    low_q, high_q = quantiles
    return pd.DataFrame(
        {
            DATE_COLUMN: pd.to_datetime(months),
            "level_rolling_mean_12": np.asarray(level, dtype=float),
            "pred_ratio": np.asarray(ratio, dtype=float),
            "pred_revenue": ratio_to_revenue(ratio, level),
            "tree_low": ratio_to_revenue(np.quantile(per_tree, low_q, axis=0), level),
            "tree_high": ratio_to_revenue(np.quantile(per_tree, high_q, axis=0), level),
        }
    )


def predict_one_step(model, features: pd.DataFrame, quantiles=(0.10, 0.90)) -> pd.DataFrame:
    """Predicción a un paso para cada fila de `features` (salida de `build_features`, filas completas)."""
    if not complete_rows(features).all():
        raise ValueError("Hay filas sin historia suficiente para calcular las features (ver MIN_HISTORY_MONTHS).")
    ratio = model.predict(features[MODEL_FEATURES])
    per_tree = tree_predictions(model, features)
    return _frame(features[DATE_COLUMN], ratio, features[LEVEL], per_tree, quantiles)


def recursive_forecast(model, history: pd.DataFrame, horizon: int, quantiles=(0.10, 0.90)) -> pd.DataFrame:
    """Predice `horizon` meses seguidos tras el último mes de `history` usando solo `history` y sus propias predicciones."""
    if horizon < 1:
        raise ValueError("El horizonte debe ser de al menos un mes.")
    path = history[[DATE_COLUMN, TARGET]].copy().reset_index(drop=True)
    months, ratios, levels, trees = [], [], [], []
    for _ in range(horizon):
        next_month = path[DATE_COLUMN].iloc[-1] + pd.offsets.MonthBegin(1)
        extended = pd.concat([path, pd.DataFrame({DATE_COLUMN: [next_month], TARGET: [np.nan]})], ignore_index=True)
        row = build_features(extended).iloc[[-1]]  # sus features solo miran meses anteriores (sin el NaN)
        if not complete_rows(row).all():
            raise ValueError("La historia es demasiado corta para calcular las features del primer mes.")
        ratio = float(model.predict(row[MODEL_FEATURES])[0])
        level = float(row[LEVEL].iloc[0])
        months.append(next_month)
        ratios.append(ratio)
        levels.append(level)
        trees.append(tree_predictions(model, row)[:, 0])
        path.loc[len(path)] = [next_month, ratio * level]  # la predicción pasa a ser el «pasado» del mes siguiente
    return _frame(months, ratios, levels, np.stack(trees, axis=1), quantiles)
