"""Entrena y evalúa el modelo de predicción de ingresos mensuales de TrackFlow (CONTEXT-sales-forecasting.es.md).

Pasos (documentación completa en `data/pipelines/sales_forecast/README.md`):

1. Lee `data/raw/trackflow_sales.csv` en solo lectura, comprueba su huella y valida el contrato del BRIEFING.
2. Análisis exploratorio (figuras `eda_*.png`) y descomposición multiplicativa de los 8 años de entrenamiento.
3. Separa los primeros 8 años naturales (2016–2023, entrenamiento) de los 2 últimos (2024–2025, prueba).
4. Features causales (lags, medias/desviaciones rodantes, calendario) y objetivo relativo al nivel de 12 meses.
5. Elige hiperparámetros con validación temporal progresiva (`TimeSeriesSplit`, 4 años de validación) **solo dentro
   del entrenamiento** y entrena el Random Forest final con los 8 años (`random_state=42`).
6. Predice la prueba a un paso y de forma recursiva a 24 meses; intervalo empírico del 80 % calibrado con residuos
   fuera de muestra del entrenamiento y dispersión entre árboles.
7. Calcula MSE, RMSE, MAE, MAPE, R², sesgo, PSI, Gini normalizado y K² sobre la prueba, y los mismos errores de tres
   predicciones de referencia sin modelo.
8. Escribe `metrics.json`, `predictions.csv`, `cv_results.csv` y las figuras en `data/eval/sales_forecast/`, y
   comprueba que el CSV original no ha cambiado.

Ejecución, desde la raíz del monorepo:

    uv run --project data/pipelines/sales_forecast python scripts/train_sales_forecast.py

Códigos de salida: 0 correcto; 1 datos que incumplen el BRIEFING o el dataset no es el original.
"""

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # paquete `data` importable desde la raíz, como data/pipelines/pipeline.py

import matplotlib

matplotlib.use("Agg")  # sin ventana: solo ficheros PNG
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.ticker import FuncFormatter
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import ParameterGrid, TimeSeriesSplit
from statsmodels.tsa.seasonal import seasonal_decompose

from data.process.sales_forecast import dataset, metrics
from data.process.sales_forecast.dataset import DATE_COLUMN, TARGET
from data.process.sales_forecast.features import (
    LEVEL,
    MODEL_FEATURES,
    TARGET_RATIO,
    build_features,
    complete_rows,
)
from data.process.sales_forecast.forecast import predict_one_step, recursive_forecast
from data.process.sales_forecast.split import temporal_train_test_split

SEED = 42
N_ESTIMATORS = 500
CV_SPLITS = 4  # 4 pliegues de validación de 12 meses: 2020, 2021, 2022 y 2023 (todos dentro del entrenamiento)
CV_TEST_SIZE = 12
PARAM_GRID = {
    "max_depth": [3, 5, None],
    "min_samples_leaf": [1, 3, 5],
    "max_features": [1.0, 0.5, "sqrt"],
}
INTERVAL_QUANTILES = (0.10, 0.90)  # intervalo del 80 % nominal
DEFAULT_OUTPUT = ROOT / "data" / "eval" / "sales_forecast"

# Paleta de referencia (skill dataviz): azul = real, naranja = predicción; texto y ejes en tintas neutras.
REAL = "#257de0"
PRED = "#f47230"
CONTEXT_GRAY = "#9c9c9c"
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"


# --- Utilidades --------------------------------------------------------------------------------------------------------


def _style() -> None:
    plt.rcParams.update(
        {
            "figure.dpi": 110,
            "savefig.dpi": 150,
            "font.size": 10,
            "axes.titlesize": 12,
            "axes.titleweight": "bold",
            "axes.titlelocation": "left",
            "axes.edgecolor": GRID,
            "axes.labelcolor": TEXT_2,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "axes.axisbelow": True,
            "grid.color": GRID,
            "grid.linewidth": 0.8,
            "xtick.color": TEXT_2,
            "ytick.color": TEXT_2,
            "text.color": TEXT,
            "legend.frameon": False,
            "lines.linewidth": 2,
        }
    )


EUR_M = FuncFormatter(lambda v, _: f"{v / 1e6:,.2f} M€".replace(",", "X").replace(".", ",").replace("X", "."))


def _save(fig, path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, bbox_inches="tight", metadata={"Software": None})  # sin versión: PNG reproducible
    plt.close(fig)
    return _display_path(path)


def _display_path(path: Path) -> str:
    """Ruta relativa a la raíz del monorepo si está dentro; si no (otra --output-dir), absoluta."""
    resolved = path.resolve()
    return resolved.relative_to(ROOT).as_posix() if resolved.is_relative_to(ROOT) else resolved.as_posix()


def _r(value: float, digits: int = 4) -> float:
    return float(round(float(value), digits))


def _error_block(y_true, y_pred) -> dict:
    mean_revenue = float(np.mean(y_true))
    mse = metrics.mse(y_true, y_pred)
    rmse = metrics.rmse(y_true, y_pred)
    return {
        "mse_eur2": _r(mse, 0),
        "mse_pct_of_mean_revenue_squared": _r(100 * mse / mean_revenue**2, 4),
        "rmse_eur": _r(rmse, 2),
        "rmse_pct_of_mean_monthly_revenue": _r(100 * rmse / mean_revenue, 2),
        "mae_eur": _r(metrics.mae(y_true, y_pred), 2),
        "mape_pct": _r(100 * metrics.mape(y_true, y_pred), 2),
        "r2": _r(metrics.r2(y_true, y_pred), 4),
        "bias_eur": _r(metrics.bias(y_true, y_pred), 2),
        "normalized_gini": _r(metrics.normalized_gini(y_true, y_pred), 4),
    }


# --- 2. Análisis exploratorio ------------------------------------------------------------------------------------------


def exploratory_analysis(series: pd.DataFrame, boundary: pd.Timestamp, out: Path) -> dict:
    """Figuras y cifras del EDA. La estacionalidad y la descomposición se miden solo con los años de entrenamiento."""
    s = series.assign(year=series[DATE_COLUMN].dt.year, m=series[DATE_COLUMN].dt.month)
    train = s[s[DATE_COLUMN] < boundary]
    figures = {}

    # Evolución histórica
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.axvspan(boundary, s[DATE_COLUMN].max() + pd.offsets.MonthEnd(1), color=REAL, alpha=0.07, lw=0)
    ax.plot(s[DATE_COLUMN], s[TARGET], color=REAL)
    ax.axvline(boundary, color=TEXT_2, lw=1, ls="--")
    ax.text(boundary, ax.get_ylim()[1], "  prueba (2024–2025)", va="top", color=TEXT_2)
    ax.text(s[DATE_COLUMN].min(), ax.get_ylim()[1], "entrenamiento (2016–2023)", va="top", color=TEXT_2)
    ax.yaxis.set_major_formatter(EUR_M)
    ax.set_title("TrackFlow — ingresos mensuales consolidados, 2016–2025 (EUR)")
    figures["history"] = _save(fig, out / "figures" / "eda_history.png")

    # Totales anuales y crecimiento
    annual = s.groupby("year")[TARGET].sum()
    growth = annual.pct_change() * 100
    fig, ax = plt.subplots(figsize=(10, 4))
    colors = [REAL if y < boundary.year else "#84b9f3" for y in annual.index]
    ax.bar(annual.index, annual.values, color=colors, width=0.7)
    for year, total in annual.items():
        label = f"{total / 1e6:.1f} M€".replace(".", ",")
        if not np.isnan(growth[year]):
            label += f"\n{growth[year]:+.1f} %".replace(".", ",")
        ax.text(year, total, label, ha="center", va="bottom", fontsize=8, color=TEXT_2)
    ax.yaxis.set_major_formatter(EUR_M)
    ax.set_xticks(annual.index)
    ax.set_ylim(0, annual.max() * 1.18)
    ax.set_title("Ingresos anuales y crecimiento interanual (azul claro = años de prueba)")
    figures["annual"] = _save(fig, out / "figures" / "eda_annual.png")

    # Estacionalidad: índice mensual = ingreso / media de su año (solo entrenamiento)
    index = train[TARGET] / train.groupby("year")[TARGET].transform("mean") - 1
    by_month = [100 * index[train["m"] == m].to_numpy() for m in range(1, 13)]
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.boxplot(
        by_month,
        tick_labels=list("EFMAMJJASOND"),
        widths=0.5,
        patch_artist=True,
        boxprops={"facecolor": "#cce3fd", "edgecolor": REAL},
        medianprops={"color": REAL, "lw": 2},
        whiskerprops={"color": REAL},
        capprops={"color": REAL},
        flierprops={"markeredgecolor": REAL},
    )
    ax.axhline(0, color=TEXT_2, lw=1)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:+.0f} %"))
    ax.set_title("Estacionalidad: desviación de cada mes frente a la media de su año (2016–2023)")
    figures["seasonality"] = _save(fig, out / "figures" / "eda_seasonality.png")

    # Distribución: entrenamiento frente a prueba (muestra el cambio de nivel que mide el PSI)
    test = s[s[DATE_COLUMN] >= boundary]
    fig, ax = plt.subplots(figsize=(10, 4))
    bins = np.linspace(s[TARGET].min(), s[TARGET].max(), 21)
    ax.hist(train[TARGET], bins=bins, color=REAL, alpha=0.75, label="Entrenamiento 2016–2023 (96 meses)")
    ax.hist(test[TARGET], bins=bins, color=PRED, alpha=0.75, label="Prueba 2024–2025 (24 meses)")
    ax.xaxis.set_major_formatter(EUR_M)
    ax.set_ylabel("meses")
    ax.legend(loc="upper right")
    ax.set_title("Distribución de los ingresos mensuales por periodo")
    figures["distribution"] = _save(fig, out / "figures" / "eda_distribution.png")

    # Descomposición multiplicativa (tendencia × estacionalidad × residuo), solo entrenamiento
    decomposition = seasonal_decompose(
        train.set_index(DATE_COLUMN)[TARGET].asfreq("MS"), model="multiplicative", period=12
    )
    fig, axes = plt.subplots(4, 1, figsize=(10, 8), sharex=True)
    parts = [
        ("Serie observada", decomposition.observed),
        ("Tendencia", decomposition.trend),
        ("Estacionalidad (factor)", decomposition.seasonal),
        ("Residuo (factor)", decomposition.resid),
    ]
    for ax, (name, values) in zip(axes, parts, strict=True):
        ax.plot(values.index, values.values, color=REAL, lw=1.6)
        ax.set_title(name, fontsize=10)
        if name in ("Serie observada", "Tendencia"):
            ax.yaxis.set_major_formatter(EUR_M)
        else:
            ax.axhline(1, color=TEXT_2, lw=0.8)
    fig.suptitle(
        "Descomposición multiplicativa de los ingresos, periodo de entrenamiento 2016–2023",
        x=0.01,
        ha="left",
        fontweight="bold",
    )
    fig.tight_layout()
    figures["decomposition"] = _save(fig, out / "figures" / "eda_decomposition.png")

    seasonal_factor = decomposition.seasonal.groupby(decomposition.seasonal.index.month).first()
    normal_months = [m for m in range(1, 13) if m not in (2, 11, 12)]
    base = seasonal_factor[normal_months].mean()
    resid = decomposition.resid.dropna()
    z = (resid - resid.mean()) / resid.std()
    return {
        "annual_revenue_eur": {int(y): _r(v, 2) for y, v in annual.items()},
        "annual_growth_pct": {int(y): _r(v, 2) for y, v in growth.dropna().items()},
        "seasonal_index_vs_annual_mean_pct_train": {
            int(m): _r(100 * index[train["m"] == m].mean(), 2) for m in range(1, 13)
        },
        "decomposition_seasonal_factor_train": {int(m): _r(v, 4) for m, v in seasonal_factor.items()},
        "peak_vs_normal_months_pct": {
            "november": _r(100 * (seasonal_factor[11] / base - 1), 2),
            "december": _r(100 * (seasonal_factor[12] / base - 1), 2),
            "february": _r(100 * (seasonal_factor[2] / base - 1), 2),
        },
        "decomposition_residual_std": _r(resid.std(), 4),
        "decomposition_residual_outliers_abs_z_gt_3": [d.strftime("%Y-%m") for d in z.index[z.abs() > 3]],
        "figures": figures,
    }


# --- 5. Ajuste temporal de hiperparámetros -----------------------------------------------------------------------------


def tune(train_rows: pd.DataFrame) -> tuple[dict, pd.DataFrame, np.ndarray, list[dict]]:
    """Rejilla de hiperparámetros evaluada con TimeSeriesSplit dentro del entrenamiento (MAE en EUR, a un paso)."""
    x = train_rows[MODEL_FEATURES]
    y = train_rows[TARGET_RATIO]
    level = train_rows[LEVEL].to_numpy()
    actual = train_rows[TARGET].to_numpy()
    splitter = TimeSeriesSplit(n_splits=CV_SPLITS, test_size=CV_TEST_SIZE)
    folds = list(splitter.split(x))
    fold_info = [
        {
            "fold": i + 1,
            "train": f"{train_rows[DATE_COLUMN].iloc[tr[0]]:%Y-%m}–{train_rows[DATE_COLUMN].iloc[tr[-1]]:%Y-%m}",
            "validation": f"{train_rows[DATE_COLUMN].iloc[va[0]]:%Y-%m}–{train_rows[DATE_COLUMN].iloc[va[-1]]:%Y-%m}",
            "train_rows": len(tr),
            # referencia sin modelo en el mismo pliegue: el mismo mes del año anterior
            "seasonal_naive_mae_eur": _r(metrics.mae(actual[va], train_rows["lag_12"].to_numpy()[va]), 2),
        }
        for i, (tr, va) in enumerate(folds)
    ]
    results, oof_by_config = [], {}
    for params in ParameterGrid(PARAM_GRID):
        oof = np.full(len(train_rows), np.nan)
        fold_mae = []
        for tr, va in folds:
            model = RandomForestRegressor(n_estimators=N_ESTIMATORS, random_state=SEED, n_jobs=-1, **params)
            model.fit(x.iloc[tr], y.iloc[tr])
            oof[va] = model.predict(x.iloc[va]) * level[va]
            fold_mae.append(metrics.mae(actual[va], oof[va]))
        key = json.dumps(params, sort_keys=True)
        oof_by_config[key] = oof
        results.append(
            {
                **{k: str(v) for k, v in params.items()},
                "params": key,
                "cv_mae_eur": float(np.mean(fold_mae)),
                "cv_mae_std_eur": float(np.std(fold_mae)),
                **{f"fold_{i + 1}_mae_eur": float(v) for i, v in enumerate(fold_mae)},
            }
        )
    table = pd.DataFrame(results).sort_values(["cv_mae_eur", "params"], kind="stable").reset_index(drop=True)
    best = json.loads(table.loc[0, "params"])
    return best, table, oof_by_config[table.loc[0, "params"]], fold_info


# --- 7–8. Figuras de resultados ----------------------------------------------------------------------------------------


def plot_one_step(pred: pd.DataFrame, context: pd.DataFrame, summary: dict, out: Path) -> str:
    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(
        context[DATE_COLUMN],
        context[TARGET],
        color=CONTEXT_GRAY,
        lw=1.5,
        label="Real, último año de entrenamiento (2023)",
    )
    ax.fill_between(
        pred[DATE_COLUMN],
        pred["interval_low"],
        pred["interval_high"],
        color=PRED,
        alpha=0.16,
        lw=0,
        label="Intervalo empírico del 80 % (residuos fuera de muestra del entrenamiento)",
    )
    ax.fill_between(
        pred[DATE_COLUMN],
        pred["tree_low"],
        pred["tree_high"],
        color=PRED,
        alpha=0.35,
        lw=0,
        label="Dispersión entre árboles P10–P90 (no calibrada)",
    )
    ax.plot(
        pred[DATE_COLUMN],
        pred["pred_revenue"],
        color=PRED,
        marker="o",
        ms=4,
        label="Predicción (Random Forest, a un paso)",
    )
    ax.plot(pred[DATE_COLUMN], pred["actual"], color=REAL, marker="o", ms=4, label="Ingreso real (prueba)")
    ax.axvline(pred[DATE_COLUMN].min() - pd.Timedelta(days=15), color=TEXT_2, lw=1, ls="--")
    ax.yaxis.set_major_formatter(EUR_M)
    ax.set_ylabel("Ingresos mensuales (EUR)")
    ax.set_title("TrackFlow — ingresos reales frente a la predicción en los 2 años de prueba (2024–2025)", pad=22)
    text = (
        f"MAE {summary['mae_eur'] / 1e3:,.1f} mil € · MAPE {summary['mape_pct']:.2f} % · "
        f"R² {summary['r2']:.3f} · cobertura del intervalo {summary['interval_coverage_pct']:.0f} %"
    )
    ax.text(
        0.0,
        1.01,
        text.replace(".", "X").replace(",", ".").replace("X", ","),
        transform=ax.transAxes,
        color=TEXT_2,
        fontsize=9,
        va="bottom",
    )
    ax.legend(loc="upper left", fontsize=8.5)
    return _save(fig, out / "figures" / "forecast_test.png")


def plot_recursive(rec: pd.DataFrame, context: pd.DataFrame, out: Path) -> str:
    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(
        context[DATE_COLUMN],
        context[TARGET],
        color=CONTEXT_GRAY,
        lw=1.5,
        label="Real, último año de entrenamiento (2023)",
    )
    ax.fill_between(
        rec[DATE_COLUMN],
        rec["tree_low"],
        rec["tree_high"],
        color=PRED,
        alpha=0.25,
        lw=0,
        label="Dispersión entre árboles P10–P90 (no calibrada)",
    )
    ax.plot(
        rec[DATE_COLUMN],
        rec["pred_revenue"],
        color=PRED,
        marker="o",
        ms=4,
        label="Predicción recursiva a 24 meses (solo con datos hasta 2023-12)",
    )
    ax.plot(rec[DATE_COLUMN], rec["actual"], color=REAL, marker="o", ms=4, label="Ingreso real (prueba)")
    ax.axvline(rec[DATE_COLUMN].min() - pd.Timedelta(days=15), color=TEXT_2, lw=1, ls="--")
    ax.yaxis.set_major_formatter(EUR_M)
    ax.set_ylabel("Ingresos mensuales (EUR)")
    ax.set_title("Escenario de planificación: predicción de 2024–2025 hecha a 31-12-2023, sin datos posteriores")
    ax.legend(loc="upper left", fontsize=8.5)
    return _save(fig, out / "figures" / "forecast_recursive.png")


def plot_errors(pred: pd.DataFrame, out: Path) -> str:
    pct = 100 * (pred["pred_revenue"] - pred["actual"]) / pred["actual"]
    fig, ax = plt.subplots(figsize=(11, 3.8))
    ax.bar(pred[DATE_COLUMN], pct, width=20, color=PRED)
    ax.axhline(0, color=TEXT_2, lw=1)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:+.0f} %"))
    ax.set_ylabel("(predicción − real) / real")
    ax.set_title("Error porcentual de cada mes de prueba (> 0: el modelo sobreestima)")
    return _save(fig, out / "figures" / "errors_by_month.png")


def plot_importance(importance: pd.Series, out: Path) -> str:
    ordered = importance.sort_values()
    fig, ax = plt.subplots(figsize=(8, 3.8))
    ax.barh(ordered.index, ordered.values, color=REAL, height=0.6)
    for name, value in ordered.items():
        ax.text(value, name, f" {value:.2f}".replace(".", ","), va="center", color=TEXT_2, fontsize=9)
    ax.set_xlim(0, ordered.max() * 1.15)
    ax.set_title("Importancia de cada feature (reducción media de impureza, modelo final)")
    return _save(fig, out / "figures" / "feature_importance.png")


# --- Programa ----------------------------------------------------------------------------------------------------------


def run(data_path: Path, out: Path) -> dict:
    _style()
    hash_before = dataset.content_sha256(data_path)
    if hash_before != dataset.EXPECTED_SHA256_LF:
        raise dataset.SalesDataError(
            "El CSV no es el dataset original provisto (huella distinta): no se entrena con datos alterados."
        )

    raw = dataset.load_raw(data_path)
    quality = dataset.quality_report(raw)
    series = dataset.prepare_consolidated(raw)
    split = temporal_train_test_split(series)

    eda = exploratory_analysis(series, split.boundary, out)

    feats = build_features(series)
    is_train = feats[DATE_COLUMN] < split.boundary
    train_rows = feats[is_train & complete_rows(feats)].reset_index(drop=True)
    test_rows = feats[~is_train].reset_index(drop=True)
    if not complete_rows(test_rows).all():
        raise RuntimeError("Hay meses de prueba sin historia suficiente para las features.")
    # Fuga: el entrenamiento solo contiene objetivos y features de meses anteriores a la frontera.
    assert train_rows[DATE_COLUMN].max() < split.boundary <= test_rows[DATE_COLUMN].min()

    best, cv_table, oof, folds = tune(train_rows)
    model = RandomForestRegressor(n_estimators=N_ESTIMATORS, random_state=SEED, n_jobs=-1, **best)
    model.fit(train_rows[MODEL_FEATURES], train_rows[TARGET_RATIO])
    train_fit = model.predict(train_rows[MODEL_FEATURES]) * train_rows[LEVEL]

    # Intervalo empírico: cuantiles de log(real / predicho) de las predicciones fuera de muestra del entrenamiento.
    has_oof = ~np.isnan(oof)
    log_resid = np.log(train_rows[TARGET].to_numpy()[has_oof] / oof[has_oof])
    q_low, q_high = np.quantile(log_resid, INTERVAL_QUANTILES)

    one = predict_one_step(model, test_rows)
    one["actual"] = test_rows[TARGET].to_numpy()
    one["interval_low"] = one["pred_revenue"] * np.exp(q_low)
    one["interval_high"] = one["pred_revenue"] * np.exp(q_high)
    rec = recursive_forecast(model, split.train, horizon=len(split.test))
    rec["actual"] = split.test[TARGET].to_numpy()

    y_true = one["actual"].to_numpy()
    y_pred = one["pred_revenue"].to_numpy()
    residuals = y_true - y_pred
    k2, k2_p = metrics.dagostino_k2(residuals)
    inside = (y_true >= one["interval_low"]) & (y_true <= one["interval_high"])
    inside_trees = (y_true >= one["tree_low"]) & (y_true <= one["tree_high"])
    inside_rec = (y_true >= rec["tree_low"]) & (y_true <= rec["tree_high"])

    # Referencias sin modelo, todas con información disponible antes de cada mes.
    level_prev_year = feats[LEVEL].shift(12)[~is_train].to_numpy()
    last_train_year = split.train[split.train[DATE_COLUMN].dt.year == split.train_years[-1]][TARGET].to_numpy()
    prev_train_year = split.train[split.train[DATE_COLUMN].dt.year == split.train_years[-2]][TARGET].to_numpy()
    last_growth = last_train_year.sum() / prev_train_year.sum()
    baselines_one = {
        "naive_last_month": test_rows["lag_1"].to_numpy(),
        "seasonal_naive_same_month_last_year": test_rows["lag_12"].to_numpy(),
        "seasonal_naive_with_growth": test_rows["lag_12"].to_numpy() * test_rows[LEVEL].to_numpy() / level_prev_year,
    }
    baselines_rec = {
        "repeat_2023": np.tile(last_train_year, 2),
        "2023_times_last_annual_growth": np.concatenate(
            [last_train_year * last_growth, last_train_year * last_growth**2]
        ),
    }

    one_step = _error_block(y_true, y_pred)
    one_step.update(
        {
            "interval_nominal_pct": 80,
            "interval_log_residual_quantiles": [_r(q_low, 5), _r(q_high, 5)],
            "interval_coverage_pct": _r(100 * inside.mean(), 2),
            "interval_mean_width_eur": _r((one["interval_high"] - one["interval_low"]).mean(), 2),
            "tree_band_coverage_pct": _r(100 * inside_trees.mean(), 2),
            "tree_band_mean_width_eur": _r((one["tree_high"] - one["tree_low"]).mean(), 2),
            "k2_dagostino_pearson_residuals": _r(k2, 4),
            "k2_pvalue": _r(k2_p, 4),
            "residual_std_eur": _r(residuals.std(ddof=1), 2),
        }
    )
    recursive = _error_block(y_true, rec["pred_revenue"].to_numpy())
    recursive.update(
        {
            "tree_band_coverage_pct": _r(100 * inside_rec.mean(), 2),
            "mape_2024_pct": _r(100 * metrics.mape(y_true[:12], rec["pred_revenue"].to_numpy()[:12]), 2),
            "mape_2025_pct": _r(100 * metrics.mape(y_true[12:], rec["pred_revenue"].to_numpy()[12:]), 2),
            "k2_dagostino_pearson_residuals": _r(metrics.dagostino_k2(y_true - rec["pred_revenue"].to_numpy())[0], 4),
        }
    )

    psi = {
        "revenue_train_vs_test": _r(metrics.psi(split.train[TARGET], split.test[TARGET])),
        "target_ratio_train_vs_test": _r(metrics.psi(train_rows[TARGET_RATIO], test_rows[TARGET_RATIO])),
        "prediction_vs_actual_test": _r(metrics.psi(y_true, y_pred)),
        "bins": metrics.PSI_BINS,
        "epsilon": metrics.PSI_EPSILON,
        "market_mix_los_angeles_vs_zaragoza": None,
        "market_mix_note": "No calculable: el CSV solo trae filas `consolidated` (BRIEFING §5); no se inventa el reparto.",
    }

    importance = pd.Series(model.feature_importances_, index=MODEL_FEATURES)
    figures = {
        "forecast_test": plot_one_step(
            one, split.train[split.train[DATE_COLUMN].dt.year == split.train_years[-1]], one_step, out
        ),
        "forecast_recursive": plot_recursive(
            rec, split.train[split.train[DATE_COLUMN].dt.year == split.train_years[-1]], out
        ),
        "errors_by_month": plot_errors(one, out),
        "feature_importance": plot_importance(importance, out),
    }

    predictions = pd.DataFrame(
        {
            "month": one[DATE_COLUMN].dt.strftime("%Y-%m-%d"),
            "actual_revenue_eur": y_true,
            "pred_one_step_eur": y_pred,
            "interval80_low_eur": one["interval_low"],
            "interval80_high_eur": one["interval_high"],
            "tree_p10_eur": one["tree_low"],
            "tree_p90_eur": one["tree_high"],
            "error_eur": y_pred - y_true,
            "error_pct": 100 * (y_pred - y_true) / y_true,
            "pred_recursive_eur": rec["pred_revenue"],
            "recursive_tree_p10_eur": rec["tree_low"],
            "recursive_tree_p90_eur": rec["tree_high"],
            **{f"baseline_{k}_eur": v for k, v in baselines_one.items()},
        }
    ).round(2)
    out.mkdir(parents=True, exist_ok=True)
    # Finales de línea de la plataforma (como metrics.json y como el checkout de git con core.autocrlf): volver a
    # ejecutar el script no deja ficheros «modificados» en `git status` si el contenido no cambia.
    predictions.to_csv(out / "predictions.csv", index=False, lineterminator=os.linesep)
    cv_table.drop(columns="params").round(2).to_csv(out / "cv_results.csv", index=False, lineterminator=os.linesep)

    hash_after = dataset.content_sha256(data_path)
    if hash_after != hash_before:
        raise RuntimeError("El CSV original ha cambiado durante la ejecución.")

    report = {
        "dataset": {
            "path": _display_path(data_path),
            "sha256_lf_normalized": hash_before,
            "unchanged_after_run": hash_after == hash_before,
            "quality": quality,
        },
        "split": {"boundary": split.boundary.strftime("%Y-%m-%d"), "sets": split.summary()},
        "features": {
            "model_features": MODEL_FEATURES,
            "target": f"{TARGET_RATIO} = {TARGET} / {LEVEL} (predicción en EUR = ratio × {LEVEL})",
            "train_rows_used": len(train_rows),
            "train_rows_first_month": train_rows[DATE_COLUMN].min().strftime("%Y-%m"),
            "test_rows": len(test_rows),
        },
        "model": {
            "algorithm": "RandomForestRegressor (scikit-learn)",
            "random_state": SEED,
            "n_estimators": N_ESTIMATORS,
            "best_params": best,
            "cv": {
                "method": f"TimeSeriesSplit(n_splits={CV_SPLITS}, test_size={CV_TEST_SIZE})",
                "folds": folds,
                "best_cv_mae_eur": _r(cv_table.loc[0, "cv_mae_eur"], 2),
                "best_cv_mae_std_eur": _r(cv_table.loc[0, "cv_mae_std_eur"], 2),
                "grid_size": len(cv_table),
            },
            "train_in_sample": {
                "mae_eur": _r(metrics.mae(train_rows[TARGET], train_fit), 2),
                "mape_pct": _r(100 * metrics.mape(train_rows[TARGET], train_fit), 2),
            },
            "feature_importance_mdi": {k: _r(v, 4) for k, v in importance.sort_values(ascending=False).items()},
        },
        "evaluation_test": {
            "mean_monthly_revenue_test_eur": _r(y_true.mean(), 2),
            "one_step": one_step,
            "recursive_24_months": recursive,
            "psi": psi,
            "k2_score_note": (
                "Sin definición oficial de «K2 Score». Se reporta el K² de D'Agostino-Pearson de los residuos "
                "(scipy.stats.normaltest) y el R² con su nombre; ver data/process/sales_forecast/metrics.py."
            ),
            "baselines_one_step": {k: _error_block(y_true, v) for k, v in baselines_one.items()},
            "baselines_recursive": {k: _error_block(y_true, v) for k, v in baselines_rec.items()},
            "largest_abs_errors_one_step": [
                {"month": r.month, "error_pct": _r(r.error_pct, 2)}
                for r in predictions.reindex(predictions["error_pct"].abs().sort_values(ascending=False).index)
                .head(5)
                .itertuples()
            ],
            "mape_by_month_of_year_pct": {
                int(m): _r(100 * np.mean(np.abs(g["error_pct"]) / 100), 2)
                for m, g in predictions.assign(m=pd.to_datetime(predictions["month"]).dt.month).groupby("m")
            },
        },
        "eda": eda,
        "figures": figures,
    }
    (out / "metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Entrena y evalúa el modelo de predicción de ventas de TrackFlow.")
    parser.add_argument(
        "--data", type=Path, default=dataset.DEFAULT_CSV, help="CSV de ventas (por defecto el de data/raw)"
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT, help="carpeta de resultados")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # en tuberías de Windows la salida es cp1252 y rompe los acentos
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        report = run(args.data, args.output_dir)
    except dataset.SalesDataError as exc:
        print(f"Error en los datos: {exc}", file=sys.stderr)
        return 1
    ev = report["evaluation_test"]["one_step"]
    print(f"Split: {report['split']['sets']}")
    print(
        f"Mejores hiperparámetros: {report['model']['best_params']} (MAE CV {report['model']['cv']['best_cv_mae_eur']:,.0f} €)"
    )
    print(
        f"Prueba a un paso: MAE {ev['mae_eur']:,.0f} € · RMSE {ev['rmse_eur']:,.0f} € · MAPE {ev['mape_pct']} % · "
        f"R² {ev['r2']} · Gini {ev['normalized_gini']} · K² {ev['k2_dagostino_pearson_residuals']} "
        f"(p={ev['k2_pvalue']}) · cobertura 80 %: {ev['interval_coverage_pct']} %"
    )
    print(f"PSI: {report['evaluation_test']['psi']}")
    print(f"Resultados en {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
