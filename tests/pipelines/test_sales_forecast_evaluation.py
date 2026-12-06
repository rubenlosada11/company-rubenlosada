"""Tests de la evaluación del modelo de predicción de ventas: validación cruzada temporal, fuga y métricas.

Ejecución, desde la raíz del monorepo (entorno propio del experimento):

    uv run --project data/pipelines/sales_forecast python -m pytest tests/pipelines/test_sales_forecast_evaluation.py -v

Datos: los tests marcados como «reales» leen `data/raw/trackflow_sales.csv` (solo lectura, solo 2016–2023). El resto usa
series **artificiales de prueba** construidas en memoria (`_synthetic_series`, semilla fija) para probar la lógica;
nunca sustituyen a los datos reales de la evaluación.
"""

import dataclasses

import numpy as np
import pandas as pd
import pytest

_REASON = "usa el entorno del experimento: uv run --project data/pipelines/sales_forecast python -m pytest …"
pytest.importorskip("sklearn", reason=_REASON)
pytest.importorskip("statsmodels", reason=_REASON)

from sklearn.ensemble import RandomForestRegressor

from data.process.sales_forecast import cross_validation as tcv
from data.process.sales_forecast import dataset, evaluation, features, split
from data.process.sales_forecast.dataset import DATE_COLUMN, TARGET

# --- Datos de prueba --------------------------------------------------------------------------------------------------


def _synthetic_series(start: str = "2016-01-01", months: int = 96, seed: int = 0) -> pd.DataFrame:
    """Serie mensual ARTIFICIAL de prueba (no es el dataset de TrackFlow): crecimiento ~6 %/año y pico en Nov–Dic."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range(start, periods=months, freq="MS")
    trend = 1_000_000 * 1.06 ** (np.arange(months) / 12)
    season = np.where(dates.month.isin([11, 12]), 1.3, np.where(dates.month == 2, 0.87, 1.0))
    return pd.DataFrame({DATE_COLUMN: dates, TARGET: trend * season * rng.normal(1, 0.02, months)})


def _rows(series: pd.DataFrame) -> pd.DataFrame:
    feats = features.build_features(series)
    return feats[features.complete_rows(feats)].reset_index(drop=True)


def _small_forest() -> RandomForestRegressor:
    return RandomForestRegressor(n_estimators=5, max_depth=3, random_state=0)


@pytest.fixture(scope="module")
def real_training():
    """Los 8 años de entrenamiento reales (2016–2023) y sus filas con features completas."""
    series = dataset.prepare_consolidated(dataset.load_raw())
    train = split.temporal_train_test_split(series).train
    return train, _rows(train)


@pytest.fixture(scope="module")
def real_folds(real_training):
    _, rows = real_training
    return tcv.temporal_folds(rows[DATE_COLUMN])


# --- Orden cronológico de los pliegues (casos obligatorios) -----------------------------------------------------------


def test_no_training_index_is_after_the_first_validation_index(real_training, real_folds):
    _, rows = real_training
    for fold in real_folds:
        assert fold.train_idx.max() < fold.val_idx.min()
        assert rows[DATE_COLUMN].iloc[fold.train_idx].max() < rows[DATE_COLUMN].iloc[fold.val_idx].min()


def test_training_and_validation_indices_keep_their_order(real_folds):
    for fold in real_folds:
        for idx in (fold.train_idx, fold.val_idx):
            assert np.all(np.diff(idx) == 1)  # crecientes y contiguos: el orden temporal no cambia


def test_no_fold_uses_indices_outside_its_allowed_set(real_training, real_folds):
    _, rows = real_training
    allowed = set(range(len(rows)))
    for fold in real_folds:
        assert set(fold.train_idx) <= allowed and set(fold.val_idx) <= allowed
        assert not set(fold.train_idx) & set(fold.val_idx)


def test_real_folds_follow_the_expected_temporal_scheme(real_training, real_folds):
    _, rows = real_training
    assert len(rows) == 81 and rows[DATE_COLUMN].iloc[0] == pd.Timestamp("2017-04-01")
    assert [f.validation_period for f in real_folds] == [f"{y}-01–{y}-12" for y in range(2019, 2024)]
    assert [len(f.train_idx) for f in real_folds] == [21, 33, 45, 57, 69]  # ventana expansiva
    assert all(f.train_idx[0] == 0 for f in real_folds)
    assert all(len(f.val_idx) == 12 for f in real_folds)
    assert all(f.val_end < pd.Timestamp("2024-01-01") for f in real_folds)  # nunca toca los años de prueba


def test_strategy_does_not_shuffle_observations():
    dates = pd.Series(pd.date_range("2017-01-01", periods=72, freq="MS"))
    folds = tcv.temporal_folds(dates)
    for fold in folds:
        assert np.array_equal(fold.train_idx, np.arange(fold.train_idx[0], fold.train_idx[-1] + 1))
    again = tcv.temporal_folds(dates)  # determinista: sin aleatoriedad
    assert all(
        np.array_equal(a.train_idx, b.train_idx) and np.array_equal(a.val_idx, b.val_idx)
        for a, b in zip(folds, again, strict=True)
    )
    shuffled = dataclasses.replace(folds[0], train_idx=np.random.default_rng(0).permutation(folds[0].train_idx))
    with pytest.raises(tcv.TemporalCVError, match="contiguo"):
        tcv.check_folds([shuffled, *folds[1:]], dates)


# --- Invariantes que check_folds detecta ------------------------------------------------------------------------------


@pytest.fixture
def synthetic_folds():
    dates = pd.Series(pd.date_range("2017-01-01", periods=72, freq="MS"))
    return dates, tcv.temporal_folds(dates)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda f: {"val_idx": f.val_idx - 1}, "compartidos"),  # solapa con el entrenamiento
        (lambda f: {"train_idx": np.arange(0, f.val_idx.max() + 1)}, "compartidos"),
        (lambda f: {"val_idx": f.val_idx + 1}, "hueco"),  # gap distinto del pedido
        (lambda f: {"val_idx": f.val_idx + 100}, "fuera"),
        (lambda f: {"train_idx": f.train_idx[:5]}, "entrenamiento de 5"),
    ],
)
def test_check_folds_rejects_leaky_or_malformed_folds(synthetic_folds, change, message):
    dates, folds = synthetic_folds
    broken = dataclasses.replace(folds[2], **change(folds[2]))
    with pytest.raises(tcv.TemporalCVError, match=message):
        tcv.check_folds([*folds[:2], broken, *folds[3:]], dates)


def test_check_folds_rejects_an_expanding_window_that_does_not_grow(synthetic_folds):
    dates, folds = synthetic_folds
    with pytest.raises(tcv.TemporalCVError, match="expansiva"):
        tcv.check_folds([folds[0], dataclasses.replace(folds[1], train_idx=folds[1].train_idx[3:])], dates)


def test_sliding_window_keeps_its_size_and_moves_forward():
    dates = pd.Series(pd.date_range("2017-01-01", periods=72, freq="MS"))
    folds = tcv.temporal_folds(dates, max_train_size=12)
    assert all(len(f.train_idx) == 12 for f in folds)
    assert all(b.train_idx[0] > a.train_idx[0] for a, b in zip(folds, folds[1:], strict=False))
    assert all(f.train_idx.max() == f.val_idx.min() - 1 for f in folds)


def test_gap_leaves_the_requested_months_between_sets():
    dates = pd.Series(pd.date_range("2017-01-01", periods=80, freq="MS"))  # 12 + 2 + 5×12 = 74 necesarias
    for fold in tcv.temporal_folds(dates, gap=2):
        assert fold.val_idx.min() - fold.train_idx.max() - 1 == 2


@pytest.mark.parametrize(
    ("dates", "message"),
    [
        (pd.Series(pd.date_range("2017-01-01", periods=72, freq="MS")[::-1]), "orden cronológico"),
        (pd.Series(list(pd.date_range("2017-01-01", periods=71, freq="MS")) + [pd.Timestamp("2022-11-01")]), "orden"),
        (pd.Series(pd.date_range("2017-01-01", periods=72, freq="MS")).where(lambda s: s.index != 3), "nulas"),
        (pd.Series(range(72)), "tipo fecha"),
    ],
)
def test_temporal_folds_rejects_invalid_dates(dates, message):
    with pytest.raises(tcv.TemporalCVError, match=message):
        tcv.temporal_folds(dates)


def test_insufficient_windows_are_rejected():
    short = pd.Series(pd.date_range("2017-01-01", periods=60, freq="MS"))  # 12 + 5×12 = 72 necesarias
    with pytest.raises(tcv.InsufficientWindowError, match="necesitan 72"):
        tcv.temporal_folds(short)
    fold = tcv.temporal_folds(pd.Series(pd.date_range("2017-01-01", periods=72, freq="MS")))[0]
    with pytest.raises(tcv.InsufficientWindowError):
        tcv.recent_window(fold, len(fold.train_idx) + 1)
    assert np.array_equal(tcv.recent_window(fold, 6), fold.train_idx[-6:])


# --- Fuga temporal en lags y rolling dentro de los pliegues -----------------------------------------------------------


def test_training_lags_and_rolling_of_each_real_fold_ignore_later_months(real_training, real_folds):
    train, rows = real_training
    for fold in real_folds:
        evaluation.check_training_features_causal(train, rows, fold)  # recalcula sin el futuro y compara


def test_real_features_are_known_at_the_close_of_the_previous_month(real_training):
    train, rows = real_training
    evaluation.check_point_in_time_features(train, rows)


def test_a_rolling_mean_without_shift_is_detected_even_if_used_consistently():
    """Una media rodante que incluye el mes actual (`rolling(3)` sin `shift`) se delata recalculando sin ese mes."""
    series = _synthetic_series()
    rows = _rows(series)
    leaky = rows.copy()
    leaky["lag_1_rel"] = (series[TARGET].rolling(3).mean() / features.build_features(series)["rolling_mean_12"])[
        features.complete_rows(features.build_features(series))
    ].to_numpy()
    evaluation.check_point_in_time_features(series, rows)  # las features reales pasan
    with pytest.raises(evaluation.EvaluationError, match="propio mes"):
        evaluation.check_point_in_time_features(series, leaky)


@pytest.mark.parametrize("leaky", ["lag_1_rel", "volatility_12"])
def test_a_leaky_lag_or_rolling_feature_is_detected(leaky):
    series = _synthetic_series()
    rows = _rows(series)
    revenue = series[TARGET]
    full = features.build_features(series)
    # Versiones con fuga: el «lag» del mes actual y una ventana rodante que incluye el mes actual (sin shift).
    if leaky == "lag_1_rel":
        bad = revenue / full["rolling_mean_12"]
    else:
        bad = revenue.rolling(12).std() / full["rolling_mean_12"]
    rows[leaky] = bad[features.complete_rows(full)].to_numpy()
    fold = tcv.temporal_folds(rows[DATE_COLUMN])[0]  # pliegue intacto: la fuga está en las features
    with pytest.raises(evaluation.EvaluationError, match="posterior"):
        evaluation.check_training_features_causal(series, rows, fold)


def test_validation_targets_do_not_change_the_fitted_model():
    """Lo aprendido (el bosque) solo depende del entrenamiento del pliegue, no de los meses de validación."""
    rows = _rows(_synthetic_series())
    fold = tcv.temporal_folds(rows[DATE_COLUMN])[1]
    altered = rows.copy()
    altered.loc[fold.val_idx, [TARGET, features.TARGET_RATIO]] *= 10
    a = evaluation.fit_on(_small_forest, rows, fold.train_idx)
    b = evaluation.fit_on(_small_forest, altered, fold.train_idx)
    probe = rows[features.MODEL_FEATURES]
    np.testing.assert_array_equal(a.predict(probe), b.predict(probe))


# --- Métricas y agregación --------------------------------------------------------------------------------------------


def test_mae_and_rmse_on_hand_computed_values():
    result = evaluation.error_metrics([100, 200, 300, 400], [110, 190, 330, 360])
    assert result["mae"] == pytest.approx((10 + 10 + 30 + 40) / 4)  # 22,5
    assert result["rmse"] == pytest.approx(np.sqrt((100 + 100 + 900 + 1600) / 4))  # 25,98
    assert result["rmse"] >= result["mae"]
    with pytest.raises(ValueError):
        evaluation.error_metrics([1, 2], [1])
    with pytest.raises(ValueError):
        evaluation.error_metrics([1, np.nan], [1, 2])


def test_mean_and_sample_standard_deviation():
    summary = evaluation.summarize([30_000, 32_000, 34_000, 36_000, 38_000])
    assert summary["mean"] == pytest.approx(34_000)
    assert summary["std"] == pytest.approx(np.sqrt(10_000_000))  # ddof=1: suma de cuadrados 40e6 / 4
    assert summary["n"] == 5 and summary["ddof"] == 1
    assert evaluation.format_mean_std(summary) == "34.000 ± 3.162 €"
    single = evaluation.summarize([35_000])
    assert np.isnan(single["std"])
    assert evaluation.format_mean_std(single) == "35.000 ± n/d €"
    with pytest.raises(evaluation.EvaluationError):
        evaluation.summarize([])
    with pytest.raises(evaluation.EvaluationError):
        evaluation.summarize([1.0, np.inf])


def test_summarize_folds_requires_the_error_columns():
    with pytest.raises(evaluation.EvaluationError, match="mae_val"):
        evaluation.summarize_folds(pd.DataFrame({"mae_train": [1.0, 2.0]}))


def test_evaluation_rejects_incomplete_or_unordered_rows():
    series = _synthetic_series()
    feats = features.build_features(series)
    fold = tcv.temporal_folds(_rows(series)[DATE_COLUMN])
    with pytest.raises(evaluation.EvaluationError, match="historia"):
        evaluation.cross_validate(series, feats, fold, _small_forest)  # sin filtrar las 15 primeras filas
    with pytest.raises(evaluation.EvaluationError, match="cronológico"):
        evaluation.learning_curve(_rows(series).iloc[::-1], fold, [12], _small_forest)


# --- Validación cruzada y curva de aprendizaje sobre una serie artificial ---------------------------------------------


def test_cross_validate_reports_train_and_validation_errors_per_fold():
    series = _synthetic_series()
    rows = _rows(series)
    folds = tcv.temporal_folds(rows[DATE_COLUMN])
    result = evaluation.cross_validate(series, rows, folds, _small_forest)
    assert list(result.folds["fold"]) == [1, 2, 3, 4, 5]
    for column in evaluation.ERROR_COLUMNS:
        assert (result.folds[column] > 0).all()
    assert len(result.predictions) == 5 * 12
    assert list(result.predictions[DATE_COLUMN]) == list(rows[DATE_COLUMN].iloc[12 + 9 :].dt.strftime("%Y-%m-%d"))
    # La primera predicción recursiva de cada pliegue es la misma que la de a un paso (misma historia real).
    first = result.predictions.groupby("fold").head(1)
    np.testing.assert_allclose(first["pred_recursive_eur"], first["pred_one_step_eur"])


def test_learning_curve_trains_only_on_months_just_before_each_validation_year():
    rows = _rows(_synthetic_series())
    folds = tcv.temporal_folds(rows[DATE_COLUMN])
    curve = evaluation.learning_curve(rows, folds, [12, 24, 60], _small_forest)
    for _, point in curve.iterrows():
        fold = folds[point["fold"] - 1]
        start, end = point["train_period"].split("–")
        assert pd.Timestamp(end) == fold.train_end  # la ventana acaba justo antes de validar
        assert pd.Timestamp(end) < fold.val_start
        assert len(pd.date_range(start, end, freq="MS")) == point["train_rows"]
    # 60 meses solo caben en el último pliegue (69 de historia); 12 y 24, en todos.
    agg = evaluation.aggregate_learning_curve(curve)
    assert dict(zip(agg["train_rows"], agg["n_folds"], strict=True)) == {12: 5, 24: 4, 60: 1}
    assert np.isnan(agg.loc[agg["train_rows"] == 60, "mae_val_std"]).all()
    with pytest.raises(tcv.InsufficientWindowError):
        evaluation.learning_curve(rows, folds, [500], _small_forest)


# --- Modelo original --------------------------------------------------------------------------------------------------


def test_original_model_is_rebuilt_exactly(real_training):
    pytest.importorskip("matplotlib", reason=_REASON)
    from scripts import evaluate_sales_forecast as script

    _, rows = real_training
    original = script.original_configuration()
    result = script.verify_reconstruction(rows, script.model_factory(original["best_params"]), original)
    assert all(result["checks"].values())
