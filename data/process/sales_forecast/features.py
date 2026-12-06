"""Features conscientes del tiempo, todas **causales**: para el mes `t` solo usan ingresos de meses anteriores a `t`.

Regla: cada lag y cada ventana rodante se calcula con `shift(k)` (k ≥ 1) **antes** de `rolling()`, así que la fila `t`
nunca ve `revenue_eur[t]` ni ningún mes posterior. Lo comprueban los tests de `tests/pipelines/test_sales_forecast.py`
(incluido uno que altera el futuro y verifica que las features del pasado no cambian).

**Por qué el objetivo es un ratio.** Un Random Forest predice promedios de valores vistos al entrenar: no puede
predecir un ingreso mayor que el máximo de 2016–2023, y los años de prueba crecen por encima de ese rango (BRIEFING §4:
crecimiento anual del 3 % al 9 %). Por eso el modelo aprende

    target_ratio[t] = revenue[t] / rolling_mean_12[t]       (rolling_mean_12[t] = media de revenue[t-12 … t-1])

que no tiene tendencia (vale ≈ 1 en un mes normal, ≈ 1,3 en noviembre y diciembre y ≈ 0,85 en febrero), y la predicción
en euros se reconstruye con un nivel que ya se conoce al predecir: `revenue_pred[t] = ratio_pred[t] × rolling_mean_12[t]`.
Los datos originales no se transforman: la normalización es una función invertible y causal de la propia serie.

Features del modelo (`MODEL_FEATURES`), todas sin unidades por la misma razón:

| Feature | Definición | Qué aporta |
| --- | --- | --- |
| `month_of_year`, `month_sin`, `month_cos` | mes del año (1–12) y su codificación cíclica | estacionalidad (pico Nov–Dic, valle de febrero) |
| `lag_1_rel` | `lag_1 / rolling_mean_12` | cómo fue el mes pasado frente al nivel reciente |
| `lag_12_rel` | `lag_12 / rolling_mean_12` | el mismo mes del año anterior (memoria estacional) |
| `volatility_12` | `rolling_std_12 / rolling_mean_12` | volatilidad de los últimos 12 meses |
| `growth_3m_yoy` | `rolling_mean_3 / rolling_mean_3_prev_year − 1` | velocidad reciente del crecimiento interanual |

No se usan `shipments_processed` ni `avg_revenue_per_shipment_eur` del mismo mes: su producto **es** el ingreso
(`dataset.quality_report`), así que serían fuga directa del objetivo y además no se conocen antes de cerrar el mes.
Tampoco `year` ni un índice de tiempo: los años de prueba quedan fuera del rango de entrenamiento y un árbol los
trataría como el último año visto. El trimestre no se añade: con el mes ya presente no aporta información a un árbol.
"""

import numpy as np
import pandas as pd

from data.process.sales_forecast.dataset import DATE_COLUMN, TARGET

# Columnas intermedias en euros (causales); el test de causalidad las compara con la serie original.
RAW_LAG_FEATURES = (
    "lag_1",
    "lag_2",
    "lag_12",
    "rolling_mean_3",
    "rolling_mean_3_prev_year",
    "rolling_mean_12",
    "rolling_std_12",
)
CALENDAR_FEATURES = ("month_of_year", "month_sin", "month_cos")
MODEL_FEATURES = [
    "month_of_year",
    "month_sin",
    "month_cos",
    "lag_1_rel",
    "lag_12_rel",
    "volatility_12",
    "growth_3m_yoy",
]
TARGET_RATIO = "target_ratio"
LEVEL = "rolling_mean_12"
# Meses de historia necesarios para que todas las features existan: growth_3m_yoy mira hasta t-15.
MIN_HISTORY_MONTHS = 15


def build_features(series: pd.DataFrame) -> pd.DataFrame:
    """Añade las features causales a una serie mensual ordenada con columnas `month` y `revenue_eur`.

    Las primeras `MIN_HISTORY_MONTHS` filas quedan con NaN en alguna feature (no hay pasado suficiente): no se
    imputan; quien entrena las descarta con `complete_rows`.
    """
    if not series[DATE_COLUMN].is_monotonic_increasing or series[DATE_COLUMN].duplicated().any():
        raise ValueError("La serie debe estar en orden cronológico estricto (usa dataset.prepare_consolidated).")
    out = series[[DATE_COLUMN, TARGET]].copy().reset_index(drop=True)
    revenue = out[TARGET]
    past = revenue.shift(1)  # todo lo rodante parte de t-1: nunca incluye el mes que se predice

    out["lag_1"] = revenue.shift(1)
    out["lag_2"] = revenue.shift(2)
    out["lag_12"] = revenue.shift(12)
    out["rolling_mean_3"] = past.rolling(3, min_periods=3).mean()
    out["rolling_mean_3_prev_year"] = revenue.shift(13).rolling(3, min_periods=3).mean()  # t-15 … t-13
    out["rolling_mean_12"] = past.rolling(12, min_periods=12).mean()  # t-12 … t-1
    out["rolling_std_12"] = past.rolling(12, min_periods=12).std()

    month = out[DATE_COLUMN].dt.month
    out["month_of_year"] = month
    out["month_sin"] = np.sin(2 * np.pi * month / 12)
    out["month_cos"] = np.cos(2 * np.pi * month / 12)

    level = out[LEVEL]
    out["lag_1_rel"] = out["lag_1"] / level
    out["lag_12_rel"] = out["lag_12"] / level
    out["volatility_12"] = out["rolling_std_12"] / level
    out["growth_3m_yoy"] = out["rolling_mean_3"] / out["rolling_mean_3_prev_year"] - 1
    out[TARGET_RATIO] = revenue / level  # objetivo del modelo (solo para entrenar y evaluar)
    return out


def complete_rows(features: pd.DataFrame) -> pd.Series:
    """Máscara de filas con todas las features del modelo y el nivel disponibles."""
    return features[[*MODEL_FEATURES, LEVEL]].notna().all(axis=1)


def ratio_to_revenue(ratio: np.ndarray | pd.Series, level: np.ndarray | pd.Series) -> np.ndarray:
    """Deshace la normalización: ingreso = ratio × nivel de los 12 meses anteriores."""
    return np.asarray(ratio, dtype=float) * np.asarray(level, dtype=float)
