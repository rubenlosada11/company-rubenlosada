"""Evaluación del modelo de predicción de ventas: errores por pliegue, agregación y curva de aprendizaje temporal.

No entrena con ningún algoritmo concreto: recibe `make_model`, una función sin argumentos que devuelve un modelo nuevo
con `fit`/`predict` (en el script, el `RandomForestRegressor` original con sus hiperparámetros y `random_state=42`). Así
se evalúa **el mismo modelo** del proyecto anterior sin duplicar su construcción y los tests pueden usar uno pequeño.

Unidades: el modelo predice `target_ratio` y los errores se miden **en euros**, reconstruyendo `ratio × rolling_mean_12`
(`features.ratio_to_revenue`), igual que en `scripts/train_sales_forecast.py`.

- **Error de entrenamiento:** el del modelo sobre las mismas filas con las que se ajustó (dentro de muestra).
- **Error de validación:** el del pliegue siguiente, a un paso (cada mes con los ingresos reales hasta el anterior).
- **Desviación estándar entre pliegues:** muestral (`ddof=1`, la de `pandas.Series.std`): los pliegues son una
  muestra de los periodos posibles, no la población. Con un solo pliegue no está definida y se devuelve `NaN`.
"""

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pandas as pd

from data.process.sales_forecast import metrics
from data.process.sales_forecast.cross_validation import Fold, InsufficientWindowError, recent_window
from data.process.sales_forecast.dataset import DATE_COLUMN, TARGET
from data.process.sales_forecast.features import (
    LEVEL,
    MODEL_FEATURES,
    TARGET_RATIO,
    build_features,
    complete_rows,
    ratio_to_revenue,
)
from data.process.sales_forecast.forecast import recursive_forecast

STD_DDOF = 1
ERROR_COLUMNS = ("mae_train", "mae_val", "rmse_train", "rmse_val")


class EvaluationError(ValueError):
    """Datos de evaluación inválidos (filas incompletas, columnas que faltan, agregados sin valores)."""


@dataclass(frozen=True)
class CrossValidationResult:
    folds: pd.DataFrame  # una fila por pliegue: errores, sesgo, recursivo y referencias
    predictions: pd.DataFrame  # una fila por mes de validación: real, predicción a un paso y recursiva


# --- Métricas y agregación --------------------------------------------------------------------------------------------


def error_metrics(y_true, y_pred) -> dict:
    """MAE y RMSE en euros (definiciones de `metrics`; rechazan longitudes distintas, vacíos y NaN)."""
    return {"mae": metrics.mae(y_true, y_pred), "rmse": metrics.rmse(y_true, y_pred)}


def summarize(values, ddof: int = STD_DDOF) -> dict:
    """Media y desviación estándar (muestral por defecto) de los valores de los pliegues."""
    arr = np.asarray(values, dtype=float)
    if arr.ndim != 1 or arr.size == 0:
        raise EvaluationError("No hay valores que agregar.")
    if not np.all(np.isfinite(arr)):
        raise EvaluationError("Hay valores no finitos entre los resultados de los pliegues.")
    std = float(np.std(arr, ddof=ddof)) if arr.size > ddof else float("nan")
    return {"mean": float(arr.mean()), "std": std, "n": int(arr.size), "ddof": ddof}


def format_mean_std(summary: dict, unit: str = "€") -> str:
    """`media ± desviación` con separador de miles español, p. ej. «35.196 ± 2.406 €»."""

    def fmt(v: float) -> str:
        return f"{v:,.0f}".replace(",", ".")

    std = "n/d" if np.isnan(summary["std"]) else fmt(summary["std"])
    return f"{fmt(summary['mean'])} ± {std} {unit}".rstrip()


def summarize_folds(results: pd.DataFrame, columns=ERROR_COLUMNS) -> dict:
    """Resumen `{columna: summarize(...)}` de la tabla de `cross_validate`."""
    missing = [c for c in columns if c not in results.columns]
    if missing:
        raise EvaluationError(f"Faltan columnas en los resultados: {missing}")
    return {c: summarize(results[c]) for c in columns}


# --- Comprobaciones de fuga -------------------------------------------------------------------------------------------


def _model_inputs(rows: pd.DataFrame) -> pd.DataFrame:
    needed = [DATE_COLUMN, TARGET, *MODEL_FEATURES, LEVEL, TARGET_RATIO]
    missing = [c for c in needed if c not in rows.columns]
    if missing:
        raise EvaluationError(f"Faltan columnas de `build_features`: {missing}")
    if not complete_rows(rows).all():
        raise EvaluationError("Hay filas sin historia suficiente para las features: fíltralas con `complete_rows`.")
    if not rows[DATE_COLUMN].is_monotonic_increasing or rows[DATE_COLUMN].duplicated().any():
        raise EvaluationError("Las filas deben estar en orden cronológico estricto.")
    return rows.reset_index(drop=True)


def check_point_in_time_features(series: pd.DataFrame, rows: pd.DataFrame) -> None:
    """Las features de cada fila son las que se habrían calculado al cierre del mes anterior.

    Para cada mes `t` se recalculan con la serie hasta `t-1` y el ingreso de `t` desconocido (NaN), como en
    `forecast.recursive_forecast`. Detecta un lag o una ventana rodante que incluya el propio mes (p. ej.
    `revenue.rolling(3).mean()` sin `shift`) aunque su nombre diga «lag».
    """
    columns = [*MODEL_FEATURES, LEVEL]
    for position, month in enumerate(rows[DATE_COLUMN]):
        past = series.loc[series[DATE_COLUMN] < month, [DATE_COLUMN, TARGET]]
        frame = pd.concat([past, pd.DataFrame({DATE_COLUMN: [month], TARGET: [np.nan]})], ignore_index=True)
        recomputed = build_features(frame).iloc[-1][columns].to_numpy(dtype=float)
        if not np.array_equal(recomputed, rows.iloc[position][columns].to_numpy(dtype=float), equal_nan=True):
            raise EvaluationError(f"{month:%Y-%m}: alguna feature usa el ingreso del propio mes o posterior.")


def check_training_features_causal(series: pd.DataFrame, rows: pd.DataFrame, fold: Fold) -> None:
    """Las features y el objetivo de las filas de entrenamiento no cambian si se borra todo lo posterior al pliegue.

    Se recalculan las features con la serie cortada en el último mes de entrenamiento: si algún valor de
    entrenamiento usara un mes de validación (o posterior), no coincidiría.
    """
    history = series[series[DATE_COLUMN] <= fold.train_end]
    recomputed = build_features(history).set_index(DATE_COLUMN)
    train = rows.iloc[fold.train_idx].set_index(DATE_COLUMN)
    columns = [*MODEL_FEATURES, LEVEL, TARGET_RATIO]
    if not train.index.isin(recomputed.index).all():
        raise EvaluationError(f"Pliegue {fold.number}: hay meses de entrenamiento que no están en la serie.")
    if not np.allclose(
        train[columns].to_numpy(dtype=float),
        recomputed.loc[train.index, columns].to_numpy(dtype=float),
        rtol=0,
        atol=0,
        equal_nan=True,
    ):
        raise EvaluationError(f"Pliegue {fold.number}: features de entrenamiento con información posterior.")


# --- Entrenamiento y predicción de un pliegue -------------------------------------------------------------------------


def fit_on(make_model: Callable, rows: pd.DataFrame, idx: np.ndarray):
    """Modelo nuevo ajustado **solo** con las filas `idx` (features del modelo → `target_ratio`)."""
    part = rows.iloc[idx]
    model = make_model()
    model.fit(part[MODEL_FEATURES], part[TARGET_RATIO])
    return model


def predict_eur(model, rows: pd.DataFrame, idx: np.ndarray) -> np.ndarray:
    part = rows.iloc[idx]
    return ratio_to_revenue(model.predict(part[MODEL_FEATURES]), part[LEVEL])


def cross_validate(
    series: pd.DataFrame, rows: pd.DataFrame, folds: list[Fold], make_model: Callable
) -> CrossValidationResult:
    """Errores de entrenamiento y validación de cada pliegue, con dos referencias sin modelo y el escenario recursivo.

    - `series`: serie mensual (`month`, `revenue_eur`) de la que salen `rows`; solo años de entrenamiento.
    - `rows`: salida de `build_features(series)` filtrada con `complete_rows`, en orden cronológico.
    - Recursivo: desde el último mes de entrenamiento se predicen los meses de validación sin ver ninguno real
      (`forecast.recursive_forecast`), para medir cuánto empeora el error con el horizonte.
    """
    rows = _model_inputs(rows)
    actual = rows[TARGET].to_numpy()
    seasonal_naive = rows["lag_12"].to_numpy()
    level_prev_year = rows[LEVEL].shift(12).to_numpy()  # filas contiguas (meses consecutivos): 12 filas = 12 meses
    gaps = pd.date_range(rows[DATE_COLUMN].iloc[0], rows[DATE_COLUMN].iloc[-1], freq="MS").difference(rows[DATE_COLUMN])
    if len(gaps):
        raise EvaluationError(f"Las filas no son meses consecutivos: faltan {[f'{m:%Y-%m}' for m in gaps]}.")

    check_point_in_time_features(series, rows)
    records, predictions = [], []
    for fold in folds:
        check_training_features_causal(series, rows, fold)
        tr, va = fold.train_idx, fold.val_idx
        model = fit_on(make_model, rows, tr)
        train_err = error_metrics(actual[tr], predict_eur(model, rows, tr))
        val_pred = predict_eur(model, rows, va)
        val_err = error_metrics(actual[va], val_pred)

        history = series[series[DATE_COLUMN] <= fold.train_end]
        rec = recursive_forecast(model, history, horizon=len(va))
        if not rec[DATE_COLUMN].reset_index(drop=True).equals(rows[DATE_COLUMN].iloc[va].reset_index(drop=True)):
            raise EvaluationError(f"Pliegue {fold.number}: el recursivo no cubre los meses de validación.")
        rec_pred = rec["pred_revenue"].to_numpy()
        if np.isnan(level_prev_year[va]).any():
            raise EvaluationError(f"Pliegue {fold.number}: falta el nivel del año anterior para la referencia.")
        naive_growth = seasonal_naive[va] * rows[LEVEL].to_numpy()[va] / level_prev_year[va]
        predictions.append(
            pd.DataFrame(
                {
                    "fold": fold.number,
                    DATE_COLUMN: rows[DATE_COLUMN].iloc[va].dt.strftime("%Y-%m-%d").to_numpy(),
                    "actual_eur": actual[va],
                    "pred_one_step_eur": val_pred,
                    "pred_recursive_eur": rec_pred,
                    "error_one_step_eur": val_pred - actual[va],
                    "error_recursive_eur": rec_pred - actual[va],
                }
            )
        )

        records.append(
            {
                **fold.describe(),
                "mae_train": train_err["mae"],
                "mae_val": val_err["mae"],
                "rmse_train": train_err["rmse"],
                "rmse_val": val_err["rmse"],
                "mean_revenue_val": float(actual[va].mean()),
                "mape_val_pct": 100 * metrics.mape(actual[va], val_pred),
                "bias_val": metrics.bias(actual[va], val_pred),
                "max_abs_error_val": float(np.max(np.abs(val_pred - actual[va]))),
                "mae_val_recursive": metrics.mae(actual[va], rec_pred),
                "rmse_val_recursive": metrics.rmse(actual[va], rec_pred),
                "bias_val_recursive": metrics.bias(actual[va], rec_pred),
                "mae_val_seasonal_naive": metrics.mae(actual[va], seasonal_naive[va]),
                "mae_val_seasonal_naive_growth": metrics.mae(actual[va], naive_growth),
            }
        )
    return CrossValidationResult(
        folds=pd.DataFrame.from_records(records), predictions=pd.concat(predictions, ignore_index=True)
    )


# --- Curva de aprendizaje temporal ------------------------------------------------------------------------------------


def learning_curve(rows: pd.DataFrame, folds: list[Fold], sizes, make_model: Callable) -> pd.DataFrame:
    """Errores de entrenamiento y validación con entrenamientos cronológicos de tamaño creciente.

    Para cada pliegue y cada tamaño `n` que quepa en su historia, se entrena con los `n` meses **inmediatamente
    anteriores** a su año de validación (`cross_validation.recent_window`) y se valida en ese año. Así el tamaño cambia
    sin acercar ni alejar la validación, y ningún entrenamiento ve meses posteriores a los que valida. Las features de
    esas filas siguen usando el historial previo a la ventana (lags de 12 meses), que en producción ya se conoce.
    `learning_curve` de scikit-learn no se usa: parte el conjunto con un validador fijo y toma los primeros `n` del
    entrenamiento, alejándolos de la validación.
    """
    rows = _model_inputs(rows)
    sizes = sorted({int(s) for s in sizes})
    if not sizes or sizes[0] < 1:
        raise EvaluationError("Los tamaños de entrenamiento deben ser enteros positivos.")
    actual = rows[TARGET].to_numpy()
    records = []
    for fold in folds:
        for size in sizes:
            try:
                tr = recent_window(fold, size)
            except InsufficientWindowError:
                continue  # este pliegue no tiene tanta historia: el tamaño se mide con los demás
            model = fit_on(make_model, rows, tr)
            train_err = error_metrics(actual[tr], predict_eur(model, rows, tr))
            val_err = error_metrics(actual[fold.val_idx], predict_eur(model, rows, fold.val_idx))
            records.append(
                {
                    "fold": fold.number,
                    "validation_period": fold.validation_period,
                    "train_rows": size,
                    "train_period": f"{rows[DATE_COLUMN].iloc[tr[0]]:%Y-%m}–{rows[DATE_COLUMN].iloc[tr[-1]]:%Y-%m}",
                    "mae_train": train_err["mae"],
                    "mae_val": val_err["mae"],
                    "rmse_train": train_err["rmse"],
                    "rmse_val": val_err["rmse"],
                }
            )
    if not records:
        raise InsufficientWindowError("Ningún pliegue tiene historia suficiente para los tamaños pedidos.")
    return pd.DataFrame.from_records(records)


def aggregate_learning_curve(curve: pd.DataFrame, folds_subset=None) -> pd.DataFrame:
    """Media, desviación estándar muestral y nº de pliegues de cada métrica por tamaño de entrenamiento."""
    data = curve if folds_subset is None else curve[curve["fold"].isin(folds_subset)]
    if data.empty:
        raise EvaluationError("No hay puntos de la curva que agregar.")
    grouped = data.groupby("train_rows")
    out = pd.DataFrame({"n_folds": grouped["fold"].nunique()})
    for column in ERROR_COLUMNS:
        out[f"{column}_mean"] = grouped[column].mean()
        out[f"{column}_std"] = grouped[column].std(ddof=STD_DDOF)  # NaN con un solo pliegue
    return out.reset_index()
