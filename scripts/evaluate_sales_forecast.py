"""Evaluación formal del modelo de predicción de ventas de TrackFlow: validación cruzada temporal y curva de
aprendizaje.

Evalúa **el mismo modelo** del proyecto anterior (`scripts/train_sales_forecast.py`), sin reajustarlo:
`RandomForestRegressor` con su `random_state`, su número de árboles y los hiperparámetros que eligió su validación
(`data/eval/sales_forecast/metrics.json`), sobre las mismas features causales y el mismo objetivo relativo.

Pasos (informe en `data/eval/evaluation_report.md`):

1. Comprueba la huella del CSV original y carga solo los **8 años de entrenamiento** (2016–2023): los 2 años de prueba
   (2024–2025) no se leen para nada en esta evaluación.
2. Reconstruye el modelo final y comprueba que coincide con el original (error dentro de muestra e importancias).
3. Validación cruzada temporal: 5 pliegues de 12 meses con ventana expansiva y sin hueco (2019–2023), comprobados con
   `cross_validation.check_folds`; MAE y RMSE de entrenamiento y validación, sesgo, escenario recursivo y dos
   referencias sin modelo por pliegue; media ± desviación estándar muestral.
4. Curva de aprendizaje temporal (12 a 66 meses de entrenamiento, los más recientes antes de cada año de validación).
5. Escribe `data/eval/learning_curve.png` y los resultados en `data/eval/sales_forecast/evaluation/`, y comprueba que
   el CSV original no ha cambiado.

Ejecución, desde la raíz del monorepo (~30 s):

    uv run --project data/pipelines/sales_forecast python scripts/evaluate_sales_forecast.py

Códigos de salida: 0 correcto; 1 datos que incumplen el BRIEFING, dataset alterado o modelo no reproducible.
"""

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # paquete `data` y `scripts` importables desde la raíz

import matplotlib

matplotlib.use("Agg")  # sin ventana: solo ficheros PNG
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.ticker import FuncFormatter
from sklearn.ensemble import RandomForestRegressor
from statsmodels.tsa.seasonal import seasonal_decompose

from data.process.sales_forecast import dataset, evaluation
from data.process.sales_forecast.cross_validation import GAP, N_SPLITS, VALIDATION_MONTHS, temporal_folds
from data.process.sales_forecast.dataset import DATE_COLUMN, TARGET
from data.process.sales_forecast.features import LEVEL, MODEL_FEATURES, TARGET_RATIO, build_features, complete_rows
from data.process.sales_forecast.split import temporal_train_test_split
from scripts.train_sales_forecast import N_ESTIMATORS, SEED  # misma configuración que el modelo original

ORIGINAL_METRICS = ROOT / "data" / "eval" / "sales_forecast" / "metrics.json"
ORIGINAL_CV_RESULTS = ROOT / "data" / "eval" / "sales_forecast" / "cv_results.csv"
DEFAULT_OUTPUT = ROOT / "data" / "eval"
RESULTS_SUBDIR = Path("sales_forecast") / "evaluation"
LEARNING_CURVE_SIZES = list(range(12, 67, 6))  # de un ciclo estacional (12) a 66 meses, en pasos de medio año
FIXED_COMPOSITION_FOLDS = (3, 4, 5)  # pliegues con historia para 12–42 meses: misma mezcla de años en cada punto

# Paleta validada con la skill dataviz (validate_palette.js, modo claro): azul = entrenamiento, naranja = validación.
# El naranja queda por debajo de 3:1 de contraste: por eso cada línea lleva etiqueta directa, marcador distinto y tabla.
TRAIN = "#257de0"
VAL = "#f47230"
REFERENCE = "#9c9c9c"
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"


class ReproducibilityError(RuntimeError):
    """El modelo reconstruido no coincide con el original."""


# --- Utilidades -------------------------------------------------------------------------------------------------------


def _r(value: float, digits: int = 2) -> float | None:
    value = float(value)
    return None if np.isnan(value) else float(round(value, digits))


def _eur(v: float) -> str:
    return f"{v / 1e3:,.0f} mil €".replace(",", ".")


def _display_path(path: Path) -> str:
    resolved = path.resolve()
    return resolved.relative_to(ROOT).as_posix() if resolved.is_relative_to(ROOT) else resolved.as_posix()


def _write_csv(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Finales de línea de la plataforma, como los CSV del proyecto anterior (sin «modificados» falsos en git status).
    frame.to_csv(path, index=False, lineterminator=os.linesep)


# --- Modelo original --------------------------------------------------------------------------------------------------


def original_configuration(path: Path = ORIGINAL_METRICS) -> dict:
    report = json.loads(path.read_text(encoding="utf-8"))
    model = report["model"]
    if model["random_state"] != SEED or model["n_estimators"] != N_ESTIMATORS:
        raise ReproducibilityError("metrics.json y scripts/train_sales_forecast.py no describen el mismo modelo.")
    return {
        "best_params": model["best_params"],
        "train_in_sample_mae_eur": model["train_in_sample"]["mae_eur"],
        "feature_importance_mdi": model["feature_importance_mdi"],
        "train_rows_used": report["features"]["train_rows_used"],
        "tuning_validation_years": [int(f["validation"][:4]) for f in model["cv"]["folds"]],
    }


def model_factory(params: dict):
    def make_model() -> RandomForestRegressor:
        return RandomForestRegressor(n_estimators=N_ESTIMATORS, random_state=SEED, n_jobs=-1, **params)

    return make_model


def verify_reconstruction(rows: pd.DataFrame, make_model, original: dict) -> dict:
    """Reentrena el modelo final con las 81 filas de entrenamiento y lo compara con lo que registró el original."""
    model = make_model()
    model.fit(rows[MODEL_FEATURES], rows[TARGET_RATIO])
    fitted = model.predict(rows[MODEL_FEATURES]) * rows[LEVEL]
    mae = _r(np.mean(np.abs(rows[TARGET] - fitted)), 2)
    importance = {k: _r(v, 4) for k, v in zip(MODEL_FEATURES, model.feature_importances_, strict=True)}
    checks = {
        "train_rows": len(rows) == original["train_rows_used"],
        "train_in_sample_mae": mae == original["train_in_sample_mae_eur"],
        "feature_importance": importance == original["feature_importance_mdi"],
    }
    if not all(checks.values()):
        raise ReproducibilityError(f"El modelo reconstruido no coincide con el original: {checks}")
    return {"checks": checks, "train_in_sample_mae_eur": mae}


# --- Referencias ------------------------------------------------------------------------------------------------------


def irregular_component_floor(train_series: pd.DataFrame, years: list[int]) -> dict:
    """Error del componente irregular de una descomposición multiplicativa (solo años de entrenamiento).

    Es el error que cometería quien conociera exactamente la tendencia y la estacionalidad: una referencia
    **orientativa** del ruido mensual que ningún modelo de la serie puede predecir. No es causal (la tendencia es una
    media centrada que mira 6 meses adelante): no se usa para entrenar ni para elegir nada, solo para leer la curva.
    """
    s = train_series.set_index(DATE_COLUMN)[TARGET].asfreq("MS")
    dec = seasonal_decompose(s, model="multiplicative", period=12)
    error = (dec.observed - dec.trend * dec.seasonal).dropna()
    error = error[error.index.year.isin(years)]
    return {
        "mae_eur": _r(error.abs().mean()),
        "rmse_eur": _r(np.sqrt((error**2).mean())),
        "months": len(error),
        "period": f"{error.index.min():%Y-%m}–{error.index.max():%Y-%m}",
    }


def original_selection_spread(tuning_years: list[int], path: Path = ORIGINAL_CV_RESULTS) -> dict:
    """Cuánto se separó el ganador de la rejilla original del resto (riesgo de optimismo por selección)."""
    table = pd.read_csv(path)
    best = table["cv_mae_eur"].min()
    return {
        "grid_size": len(table),
        "best_cv_mae_eur": _r(best),
        "second_cv_mae_eur": _r(table["cv_mae_eur"].nsmallest(2).iloc[-1]),
        "median_cv_mae_eur": _r(table["cv_mae_eur"].median()),
        "configs_within_2pct_of_best": int((table["cv_mae_eur"] <= best * 1.02).sum()),
        "validation_years_used_for_selection": tuning_years,
    }


def bias_diagnostics(cv: pd.DataFrame, predictions: pd.DataFrame) -> dict:
    """De dónde sale el error de validación: sesgo por pliegue frente al ritmo de crecimiento, por trimestre y en picos.

    Solo lee las predicciones ya hechas (no entrena nada). «Sin el sesgo del pliegue» es un cálculo de diagnóstico: el
    MAE que quedaría si a cada año se le restara su error medio, que en la realidad no se conoce de antemano.
    """
    p = predictions.assign(month=pd.to_datetime(predictions[DATE_COLUMN]))
    p["quarter"] = p["month"].dt.quarter
    p["month_of_year"] = p["month"].dt.month
    p["error_pct"] = 100 * p["error_one_step_eur"] / p["actual_eur"]
    by_fold = p.groupby("fold")["error_one_step_eur"]
    bias, mse = by_fold.mean(), by_fold.apply(lambda e: float((e**2).mean()))
    debiased_mae = by_fold.apply(lambda e: float((e - e.mean()).abs().mean()))
    growth_change = cv["val_year_growth_pct"] - cv["prev_year_growth_pct"]
    peak = p[p["month_of_year"].isin([11, 12])]
    quarter = p.groupby(["fold", "quarter"])
    quarter_pct = 100 * quarter["error_one_step_eur"].mean() / quarter["actual_eur"].mean()
    return {
        "bias_pct_of_mean_revenue_by_fold": [_r(v) for v in 100 * cv["bias_val"] / cv["mean_revenue_val"]],
        "recursive_bias_pct_by_fold": [_r(v) for v in 100 * cv["bias_val_recursive"] / cv["mean_revenue_val"]],
        "corr_bias_vs_val_year_growth": _r(np.corrcoef(cv["bias_val"], cv["val_year_growth_pct"])[0, 1], 3),
        "corr_bias_vs_growth_change": _r(np.corrcoef(cv["bias_val"], growth_change)[0, 1], 3),
        "folds_bias_sign_opposite_to_growth_change": int((np.sign(cv["bias_val"]) == -np.sign(growth_change)).sum()),
        "bias_share_of_mse_by_fold": [_r(v, 3) for v in (bias**2 / mse)],
        "bias_share_of_mse_pooled": _r((bias**2).mean() / mse.mean(), 3),
        "mae_val_without_fold_bias_by_fold": [_r(v) for v in debiased_mae],
        "mae_val_without_fold_bias_mean": _r(debiased_mae.mean()),
        "bias_pct_by_fold_and_quarter": {
            int(f): {f"T{int(q)}": _r(v) for q, v in quarter_pct.loc[f].items()} for f in sorted(p["fold"].unique())
        },
        "nov_dec": {
            "months": len(peak),
            "months_underestimated": int((peak["error_one_step_eur"] < 0).sum()),
            "mean_error_pct": _r(peak["error_pct"].mean()),
            "mae_eur": _r(peak["error_one_step_eur"].abs().mean()),
            "mae_other_months_eur": _r(p.loc[~p.index.isin(peak.index), "error_one_step_eur"].abs().mean()),
            "share_of_squared_error": _r(
                (peak["error_one_step_eur"] ** 2).sum() / (p["error_one_step_eur"] ** 2).sum(), 3
            ),
        },
    }


# --- Figura -----------------------------------------------------------------------------------------------------------


def _style() -> None:
    plt.rcParams.update(
        {
            "figure.dpi": 110,
            "savefig.dpi": 150,
            "font.size": 10,
            "axes.titlesize": 11,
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


def plot_learning_curve(agg: pd.DataFrame, floor: dict, naive_growth_mae: float, out: Path) -> str:
    """MAE (métrica principal) y RMSE frente al nº de meses de entrenamiento, con ±1 desviación entre pliegues."""
    _style()
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.2), sharex=True)
    eur_k = FuncFormatter(lambda v, _: f"{v / 1e3:,.0f} mil €".replace(",", "."))
    x = agg["train_rows"].to_numpy()
    band = agg["n_folds"].to_numpy() >= 2
    for ax, metric, name in ((axes[0], "mae", "MAE"), (axes[1], "rmse", "RMSE")):
        for split, color, marker, label in (("train", TRAIN, "s", "Entrenamiento"), ("val", VAL, "o", "Validación")):
            mean = agg[f"{metric}_{split}_mean"].to_numpy()
            std = agg[f"{metric}_{split}_std"].to_numpy()
            ax.fill_between(x[band], (mean - std)[band], (mean + std)[band], color=color, alpha=0.15, lw=0)
            ax.plot(x, mean, color=color, marker=marker, ms=6, label=f"{label} (media de los pliegues)")
            ax.annotate(
                label,
                (x[-1], mean[-1]),
                xytext=(8, 0),
                textcoords="offset points",
                va="center",
                color=TEXT,
                fontsize=9,
            )
        if metric == "mae":  # referencias en la leyenda: un texto sobre la línea pisaría las curvas
            ax.axhline(
                naive_growth_mae,
                color=REFERENCE,
                lw=1.2,
                ls=":",
                label=f"Sin modelo: mismo mes del año anterior × crecimiento ({_eur(naive_growth_mae)}, 5 pliegues)",
            )
            ax.axhline(
                floor["mae_eur"],
                color=REFERENCE,
                lw=1.2,
                ls="--",
                label=f"Ruido mensual estimado, orientativo ({_eur(floor['mae_eur'])}, descomposición no causal)",
            )
        ax.yaxis.set_major_formatter(eur_k)
        top = np.nanmax(agg[f"{metric}_val_mean"] + agg[f"{metric}_val_std"].fillna(0))
        ax.set_ylim(0, top * (1.4 if metric == "mae" else 1.1))  # en MAE, hueco para la leyenda sobre los datos
        ax.set_xlim(x[0] - 3, x[-1] + 12)
        ax.set_xticks(x)
        ax.set_xticklabels([f"{n}\n({k})" for n, k in zip(x, agg["n_folds"], strict=True)], fontsize=8.5)
        ax.set_xlabel("Meses de entrenamiento (entre paréntesis: nº de pliegues que lo miden)")
        ax.set_ylabel(f"{name} por mes (EUR)")
        ax.set_title(f"{name}{' — métrica principal' if metric == 'mae' else ''}")
    axes[0].legend(loc="upper right", fontsize=8)
    fig.suptitle(
        "Curva de aprendizaje temporal del Random Forest de ventas (validación a un paso, años 2019–2023)",
        x=0.01,
        ha="left",
        fontweight="bold",
    )
    fig.text(
        0.01,
        0.005,
        "Cada punto entrena con los N meses inmediatamente anteriores al año que valida. "
        "Banda = ±1 desviación estándar muestral entre pliegues (solo con 2 o más).",
        color=TEXT_2,
        fontsize=8,
    )
    fig.tight_layout(rect=(0, 0.03, 1, 0.97))
    path = out / "learning_curve.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, bbox_inches="tight", metadata={"Software": None})  # sin versión: PNG reproducible
    plt.close(fig)
    return _display_path(path)


# --- Programa ---------------------------------------------------------------------------------------------------------


def run(data_path: Path, out: Path) -> dict:
    hash_before = dataset.content_sha256(data_path)
    if hash_before != dataset.EXPECTED_SHA256_LF:
        raise dataset.SalesDataError("El CSV no es el dataset original provisto (huella distinta): no se evalúa.")

    series = dataset.prepare_consolidated(dataset.load_raw(data_path))
    split = temporal_train_test_split(series)
    train_series = split.train  # 2016–2023: los años de prueba no intervienen en ningún cálculo de aquí en adelante
    feats = build_features(train_series)
    rows = feats[complete_rows(feats)].reset_index(drop=True)
    assert rows[DATE_COLUMN].max() < split.boundary

    original = original_configuration()
    make_model = model_factory(original["best_params"])
    reconstruction = verify_reconstruction(rows, make_model, original)

    folds = temporal_folds(rows[DATE_COLUMN], n_splits=N_SPLITS, test_size=VALIDATION_MONTHS, gap=GAP)
    validation_years = [f.val_start.year for f in folds]
    for f in folds:  # con los datos reales cada pliegue es un año natural completo
        assert f.val_start.month == 1 and f.val_end.month == 12 and f.val_start.year == f.val_end.year

    cv_result = evaluation.cross_validate(train_series, rows, folds, make_model)
    cv = cv_result.folds
    annual = train_series.groupby(train_series[DATE_COLUMN].dt.year)[TARGET].sum()
    growth = annual.pct_change() * 100
    cv["val_year_growth_pct"] = [growth[y] for y in validation_years]
    cv["prev_year_growth_pct"] = [growth[y - 1] for y in validation_years]
    cv["used_in_original_tuning"] = [y in original["tuning_validation_years"] for y in validation_years]
    summary = evaluation.summarize_folds(cv)
    summary_extra = evaluation.summarize_folds(
        cv, columns=("mape_val_pct", "bias_val", "mae_val_recursive", "mae_val_seasonal_naive_growth")
    )

    curve = evaluation.learning_curve(rows, folds, LEARNING_CURVE_SIZES, make_model)
    agg = evaluation.aggregate_learning_curve(curve)
    fixed = evaluation.aggregate_learning_curve(curve, folds_subset=FIXED_COMPOSITION_FOLDS)
    fixed = fixed[fixed["n_folds"] == len(FIXED_COMPOSITION_FOLDS)]

    floor = irregular_component_floor(train_series, validation_years)
    figure = plot_learning_curve(agg, floor, summary_extra["mae_val_seasonal_naive_growth"]["mean"], out)

    results_dir = out / RESULTS_SUBDIR
    _write_csv(cv.round(2), results_dir / "cv_folds.csv")
    _write_csv(cv_result.predictions.round(2), results_dir / "cv_predictions.csv")
    _write_csv(curve.round(2), results_dir / "learning_curve_points.csv")
    _write_csv(agg.round(2), results_dir / "learning_curve_summary.csv")

    hash_after = dataset.content_sha256(data_path)
    if hash_after != hash_before:
        raise RuntimeError("El CSV original ha cambiado durante la ejecución.")

    report = {
        "dataset": {
            "path": _display_path(data_path),
            "sha256_lf_normalized": hash_before,
            "unchanged_after_run": hash_after == hash_before,
            "years_loaded_for_evaluation": f"{split.train_years[0]}–{split.train_years[-1]}",
            "test_years_not_used": f"{split.test_years[0]}–{split.test_years[-1]}",
            "rows_with_complete_features": len(rows),
            "first_row": f"{rows[DATE_COLUMN].iloc[0]:%Y-%m}",
        },
        "model": {
            "algorithm": "RandomForestRegressor (scikit-learn)",
            "n_estimators": N_ESTIMATORS,
            "random_state": SEED,
            "params": original["best_params"],
            "features": MODEL_FEATURES,
            "target": f"{TARGET_RATIO} = {TARGET} / {LEVEL}",
            "reconstruction": reconstruction,
        },
        "cross_validation": {
            "method": (
                f"TimeSeriesSplit(n_splits={N_SPLITS}, test_size={VALIDATION_MONTHS}, gap={GAP}), ventana expansiva"
            ),
            "horizon": "un mes (a un paso), como el modelo original",
            "std_convention": "desviación estándar muestral (ddof=1) entre los 5 pliegues",
            "folds": [f.describe() for f in folds],
            "per_fold": json.loads(cv.round(2).to_json(orient="records")),
            "summary": {k: {**v, "mean": _r(v["mean"]), "std": _r(v["std"])} for k, v in summary.items()},
            "summary_extra": {k: {**v, "mean": _r(v["mean"]), "std": _r(v["std"])} for k, v in summary_extra.items()},
            "formatted_validation": {
                "mae": evaluation.format_mean_std(summary["mae_val"]),
                "rmse": evaluation.format_mean_std(summary["rmse_val"]),
            },
            "ratios": {
                "mae_val_over_train": _r(summary["mae_val"]["mean"] / summary["mae_train"]["mean"], 3),
                "rmse_val_over_train": _r(summary["rmse_val"]["mean"] / summary["rmse_train"]["mean"], 3),
                "rmse_over_mae_val": _r(summary["rmse_val"]["mean"] / summary["mae_val"]["mean"], 3),
                "mae_val_coefficient_of_variation": _r(summary["mae_val"]["std"] / summary["mae_val"]["mean"], 3),
                "mae_val_vs_naive_growth": _r(
                    summary["mae_val"]["mean"] / summary_extra["mae_val_seasonal_naive_growth"]["mean"], 3
                ),
            },
            "original_selection_spread": original_selection_spread(original["tuning_validation_years"]),
            "bias_diagnostics": bias_diagnostics(cv, cv_result.predictions),
        },
        "learning_curve": {
            "sizes": LEARNING_CURVE_SIZES,
            "method": "N meses inmediatamente anteriores a cada año de validación; validación a un paso",
            "summary": json.loads(agg.round(2).to_json(orient="records")),
            "fixed_composition_folds": list(FIXED_COMPOSITION_FOLDS),
            "fixed_composition_summary": json.loads(fixed.round(2).to_json(orient="records")),
            "irregular_component_floor": floor,
            "figure": figure,
        },
        "outputs": {
            "cv_folds": _display_path(results_dir / "cv_folds.csv"),
            "cv_predictions": _display_path(results_dir / "cv_predictions.csv"),
            "learning_curve_points": _display_path(results_dir / "learning_curve_points.csv"),
            "learning_curve_summary": _display_path(results_dir / "learning_curve_summary.csv"),
        },
    }
    path = results_dir / "evaluation.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evalúa el modelo de predicción de ventas de TrackFlow.")
    parser.add_argument(
        "--data", type=Path, default=dataset.DEFAULT_CSV, help="CSV de ventas (por defecto el de data/raw)"
    )
    parser.add_argument(
        "--output-dir", type=Path, default=DEFAULT_OUTPUT, help="carpeta base de resultados (data/eval)"
    )
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        report = run(args.data, args.output_dir)
    except (dataset.SalesDataError, ReproducibilityError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    cv = report["cross_validation"]
    print(f"Modelo reconstruido igual que el original: {report['model']['reconstruction']['checks']}")
    for fold in cv["per_fold"]:
        print(
            f"  Pliegue {fold['fold']} · validación {fold['validation_period']} · {fold['train_rows']} meses · "
            f"MAE train {fold['mae_train']:,.0f} / val {fold['mae_val']:,.0f} · "
            f"RMSE train {fold['rmse_train']:,.0f} / val {fold['rmse_val']:,.0f}"
        )
    print(f"Validación: MAE {cv['formatted_validation']['mae']} · RMSE {cv['formatted_validation']['rmse']}")
    print(f"Curva de aprendizaje: {report['learning_curve']['figure']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
