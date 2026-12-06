"""Tests del modelo de predicción de ventas (CONTEXT-sales-forecasting.es.md): split 8/2 años, fuga de datos,
causalidad de las features, integridad del CSV original, métricas y predicción.

Ejecución, desde la raíz del monorepo (entorno propio del experimento):

    uv run --project data/pipelines/sales_forecast python -m pytest tests/pipelines/test_sales_forecast.py -v

Datos: los tests del dataset real leen `data/raw/trackflow_sales.csv` (solo lectura). El resto usa series **artificiales
de prueba** construidas en memoria con `_synthetic_series` (tendencia + estacionalidad, semilla fija); nunca se usan
para entrenar el modelo real.
"""

import numpy as np
import pandas as pd
import pytest

# Con otro entorno (p. ej. el de services/api, que no tiene scikit-learn) el módulo se omite en lugar de romper la
# recogida de `pytest tests/pipelines`.
_REASON = "usa el entorno del experimento: uv run --project data/pipelines/sales_forecast python -m pytest …"
pytest.importorskip("sklearn", reason=_REASON)
pytest.importorskip("scipy", reason=_REASON)

from sklearn.ensemble import RandomForestRegressor

from data.process.sales_forecast import dataset, features, forecast, metrics, split
from data.process.sales_forecast.dataset import DATE_COLUMN, TARGET
from data.process.sales_forecast.features import MODEL_FEATURES

# --- Datos de prueba ---------------------------------------------------------------------------------------------------


def _synthetic_series(start: str = "2016-01-01", months: int = 120, seed: int = 0) -> pd.DataFrame:
    """Serie mensual ARTIFICIAL de prueba (no es el dataset de TrackFlow): crecimiento ~6 %/año y pico en Nov–Dic."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range(start, periods=months, freq="MS")
    trend = 1_000_000 * 1.06 ** (np.arange(months) / 12)
    season = np.where(dates.month.isin([11, 12]), 1.3, np.where(dates.month == 2, 0.87, 1.0))
    revenue = trend * season * rng.normal(1, 0.02, months)
    return pd.DataFrame({DATE_COLUMN: dates, TARGET: revenue})


@pytest.fixture(scope="module")
def real_series() -> pd.DataFrame:
    return dataset.prepare_consolidated(dataset.load_raw())


# --- Dataset original --------------------------------------------------------------------------------------------------


def test_raw_csv_is_the_official_untouched_file():
    assert dataset.content_sha256() == dataset.EXPECTED_SHA256_LF


def test_altered_or_missing_csv_is_detected(tmp_path):
    original = dataset.DEFAULT_CSV.read_bytes()
    altered = tmp_path / "altered.csv"
    altered.write_bytes(original.replace(b"767735.34", b"767735.35", 1))  # un céntimo en 2016-03
    assert dataset.content_sha256(altered) != dataset.EXPECTED_SHA256_LF
    lf_only = tmp_path / "lf.csv"
    lf_only.write_bytes(original.replace(b"\r\n", b"\n"))  # mismo contenido con otros finales de línea
    assert dataset.content_sha256(lf_only) == dataset.EXPECTED_SHA256_LF
    with pytest.raises(dataset.SalesDataError, match="No existe"):
        dataset.content_sha256(tmp_path / "no-existe.csv")


def test_real_dataset_matches_briefing(real_series):
    raw = dataset.load_raw()
    assert tuple(raw.columns) == dataset.COLUMNS
    assert len(real_series) == 120
    assert real_series[DATE_COLUMN].min() == pd.Timestamp("2016-01-01")
    assert real_series[DATE_COLUMN].max() == pd.Timestamp("2025-12-01")
    assert (real_series[TARGET] > 0).all()
    report = dataset.quality_report(raw)
    assert report["missing_months"] == [] and report["duplicated_months_consolidated"] == 0
    assert all(v == 0 for v in report["nulls_by_column"].values())
    # ingreso = envíos × ingreso medio (redondeado a 2 decimales): por eso esas columnas serían fuga directa.
    assert report["max_relative_error_revenue_vs_shipments_x_avg"] < 1e-3


def test_prepare_consolidated_does_not_modify_the_input():
    raw = dataset.load_raw()
    before = raw.copy(deep=True)
    dataset.prepare_consolidated(raw)
    pd.testing.assert_frame_equal(raw, before)


def _raw_from(series: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "month": series[DATE_COLUMN].dt.strftime("%Y-%m-%d").astype("string"),
            "revenue_eur": series[TARGET],
            "shipments_processed": 1,
            "avg_revenue_per_shipment_eur": series[TARGET],
            "market": pd.Series(["consolidated"] * len(series), dtype="string"),
        }
    )


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda r: r.drop(index=30), "Faltan meses"),
        (lambda r: pd.concat([r, r.iloc[[5]]]), "Meses repetidos"),
        (lambda r: r.assign(revenue_eur=r["revenue_eur"].where(r.index != 7, -1.0)), "positivo"),
        (lambda r: r.assign(revenue_eur=r["revenue_eur"].where(r.index != 7, np.nan)), "nulos"),
        (lambda r: r.drop(columns="market"), "Columnas"),
        (lambda r: r.assign(month=r["month"].where(r.index != 3, "2016-04-15")), "primer día"),
    ],
)
def test_prepare_consolidated_rejects_invalid_data(mutate, message):
    with pytest.raises(dataset.SalesDataError, match=message):
        dataset.prepare_consolidated(mutate(_raw_from(_synthetic_series())))


# --- Split temporal 8 años / 2 años ------------------------------------------------------------------------------------


def test_real_dataset_split_is_first_8_years_and_last_2(real_series):
    result = split.temporal_train_test_split(real_series)
    train, test = result.train, result.test
    assert result.train_years == tuple(range(2016, 2024))
    assert result.test_years == (2024, 2025)
    assert (train[DATE_COLUMN].min(), train[DATE_COLUMN].max()) == (
        pd.Timestamp("2016-01-01"),
        pd.Timestamp("2023-12-01"),
    )
    assert (test[DATE_COLUMN].min(), test[DATE_COLUMN].max()) == (
        pd.Timestamp("2024-01-01"),
        pd.Timestamp("2025-12-01"),
    )
    assert len(train) == 96 and len(test) == 24
    assert train[DATE_COLUMN].max() < test[DATE_COLUMN].min()
    assert result.summary()[0]["rows"] == 96 and result.summary()[1]["rows"] == 24


def test_split_has_no_shared_dates_and_loses_no_rows():
    series = _synthetic_series()
    result = split.temporal_train_test_split(series)
    assert not set(result.train[DATE_COLUMN]) & set(result.test[DATE_COLUMN])
    assert len(result.train) + len(result.test) == len(series)
    joined = pd.concat([result.train, result.test], ignore_index=True)
    pd.testing.assert_frame_equal(joined, series)


def test_split_sorts_unordered_input_chronologically():
    series = _synthetic_series()
    shuffled = series.sample(frac=1, random_state=42)
    result = split.temporal_train_test_split(shuffled)
    assert result.train[DATE_COLUMN].is_monotonic_increasing
    assert result.test[DATE_COLUMN].is_monotonic_increasing
    assert result.train[DATE_COLUMN].max() < result.test[DATE_COLUMN].min()
    pd.testing.assert_frame_equal(pd.concat([result.train, result.test], ignore_index=True), series)


def test_split_rejects_insufficient_history():
    with pytest.raises(split.InsufficientHistoryError, match="10 años completos"):
        split.temporal_train_test_split(_synthetic_series(months=108))  # 9 años


def test_split_rejects_a_missing_month():
    series = _synthetic_series().drop(index=50)  # 2020-03 no existe
    with pytest.raises(split.TemporalSplitError, match="incompletos"):
        split.temporal_train_test_split(series)


def test_split_rejects_duplicated_dates():
    series = _synthetic_series()
    with pytest.raises(split.TemporalSplitError, match="repetidas"):
        split.temporal_train_test_split(pd.concat([series, series.iloc[[10]]]))


def test_split_rejects_more_years_than_the_rule():
    with pytest.raises(split.TemporalSplitError, match="exactamente 10"):
        split.temporal_train_test_split(_synthetic_series(months=132))


def test_split_rejects_a_series_that_does_not_start_in_january():
    with pytest.raises(split.TemporalSplitError):
        split.temporal_train_test_split(_synthetic_series(start="2016-03-01"))


def test_split_rejects_non_date_and_null_dates():
    series = _synthetic_series()
    with pytest.raises(split.TemporalSplitError, match="tipo fecha"):
        split.temporal_train_test_split(series.assign(month=series[DATE_COLUMN].astype(str)))
    with pytest.raises(split.TemporalSplitError, match="nulas"):
        split.temporal_train_test_split(series.assign(month=series[DATE_COLUMN].where(series.index != 4)))


# --- Features causales -------------------------------------------------------------------------------------------------


def test_lag_and_rolling_features_only_use_past_values():
    series = _synthetic_series()
    feats = features.build_features(series)
    revenue = series[TARGET].to_numpy()
    for t in range(15, len(series)):
        row = feats.iloc[t]
        assert row["lag_1"] == revenue[t - 1]
        assert row["lag_2"] == revenue[t - 2]
        assert row["lag_12"] == revenue[t - 12]
        assert row["rolling_mean_12"] == pytest.approx(revenue[t - 12 : t].mean())
        assert row["rolling_std_12"] == pytest.approx(revenue[t - 12 : t].std(ddof=1))
        assert row["rolling_mean_3"] == pytest.approx(revenue[t - 3 : t].mean())
        assert row["rolling_mean_3_prev_year"] == pytest.approx(revenue[t - 15 : t - 12].mean())
        assert row["target_ratio"] == pytest.approx(revenue[t] / revenue[t - 12 : t].mean())


def test_changing_the_future_does_not_change_past_features():
    series = _synthetic_series()
    k = 70
    altered = series.copy()
    altered.loc[k:, TARGET] = altered.loc[k:, TARGET] * 5  # el «futuro» desde el mes k es otro
    original = features.build_features(series)
    changed = features.build_features(altered)
    cols = [*features.RAW_LAG_FEATURES, *MODEL_FEATURES]
    # Las features del mes k (y anteriores) solo dependen de meses < k: son idénticas.
    pd.testing.assert_frame_equal(original.loc[:k, cols], changed.loc[:k, cols])
    assert not np.allclose(original.loc[k + 1 :, "lag_1"], changed.loc[k + 1 :, "lag_1"])


def test_features_on_full_series_equal_features_on_truncated_history():
    series = _synthetic_series()
    full = features.build_features(series)
    for t in (15, 60, 96, 119):
        truncated = features.build_features(series.iloc[: t + 1])
        pd.testing.assert_series_equal(full.loc[t, MODEL_FEATURES], truncated.loc[t, MODEL_FEATURES], check_names=False)


def test_first_rows_without_history_are_not_imputed():
    feats = features.build_features(_synthetic_series())
    mask = features.complete_rows(feats)
    assert not mask.iloc[: features.MIN_HISTORY_MONTHS].any()
    assert mask.iloc[features.MIN_HISTORY_MONTHS :].all()


def test_model_features_exclude_same_month_leaky_columns_and_absolute_time():
    for leaky in ("revenue_eur", "shipments_processed", "avg_revenue_per_shipment_eur", "target_ratio", "year"):
        assert leaky not in MODEL_FEATURES


def test_build_features_rejects_unordered_series():
    with pytest.raises(ValueError, match="cronológico"):
        features.build_features(_synthetic_series().iloc[::-1])


# --- Métricas ----------------------------------------------------------------------------------------------------------


def test_error_metrics_on_hand_computed_values():
    y, p = np.array([100.0, 200.0, 300.0, 400.0]), np.array([110.0, 190.0, 330.0, 400.0])
    assert metrics.mse(y, p) == pytest.approx((100 + 100 + 900 + 0) / 4)
    assert metrics.rmse(y, p) == pytest.approx(np.sqrt(275))
    assert metrics.mae(y, p) == pytest.approx(12.5)
    assert metrics.mape(y, p) == pytest.approx((0.1 + 0.05 + 0.1 + 0) / 4)
    assert metrics.r2(y, p) == pytest.approx(1 - 1100 / 50000)
    assert metrics.bias(y, p) == pytest.approx(7.5)


def test_metrics_reject_bad_input():
    with pytest.raises(ValueError):
        metrics.mse([1.0, 2.0], [1.0])
    with pytest.raises(ValueError):
        metrics.mae([1.0, np.nan], [1.0, 2.0])
    with pytest.raises(ValueError):
        metrics.mape([0.0, 1.0], [1.0, 1.0])
    with pytest.raises(ValueError):
        metrics.r2([5.0, 5.0], [4.0, 6.0])


def test_psi_is_zero_for_identical_distributions_and_large_after_a_shift():
    rng = np.random.default_rng(42)
    reference = rng.normal(100, 10, 500)
    assert metrics.psi(reference, reference) == pytest.approx(0.0, abs=1e-12)
    assert metrics.psi(reference, reference + 30) > 0.25
    # Todos los valores nuevos fuera del rango de referencia: intervalos vacíos tratados con epsilon (finito).
    assert np.isfinite(metrics.psi(reference, np.full(24, 1_000.0)))


def test_gini_on_a_hand_computed_case():
    # Orden de mayor a menor predicción: [3, 2, 1] → proporción acumulada [3/6, 5/6, 6/6]; suma/3 − (3+1)/(2·3) = 1/9.
    assert metrics.gini([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == pytest.approx(1 / 9)
    assert metrics.gini([1.0, 2.0, 3.0], [3.0, 2.0, 1.0]) == pytest.approx(-1 / 9)


def test_normalized_gini_measures_order_not_scale():
    y = np.array([10.0, 50.0, 20.0, 80.0, 40.0])
    assert metrics.normalized_gini(y, y) == pytest.approx(1.0)
    assert metrics.normalized_gini(y, y * 0.5) == pytest.approx(1.0)  # mitad de cada valor: mismo orden
    assert metrics.normalized_gini(y, -y) == pytest.approx(-1.0)
    assert metrics.normalized_gini(y, np.array([1.0, 2.0, 3.0, 4.0, 5.0])) < 1.0


def test_dagostino_k2_on_normal_residuals_and_minimum_size():
    residuals = np.random.default_rng(42).normal(0, 1, 200)
    statistic, pvalue = metrics.dagostino_k2(residuals)
    assert statistic >= 0 and pvalue > 0.05
    with pytest.raises(ValueError, match="8 residuos"):
        metrics.dagostino_k2(residuals[:7])


# --- Predicción --------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def fitted_forest():
    feats = features.build_features(_synthetic_series())
    train = feats[features.complete_rows(feats) & (feats[DATE_COLUMN] < "2024-01-01")]
    model = RandomForestRegressor(n_estimators=50, random_state=42)
    model.fit(train[MODEL_FEATURES], train[features.TARGET_RATIO])
    return model


def test_one_step_prediction_of_a_month_ignores_that_month_revenue(fitted_forest):
    series = _synthetic_series()
    t = 100
    altered = series.copy()
    altered.loc[t, TARGET] *= 3  # el ingreso real del mes que se predice no puede influir
    p1 = forecast.predict_one_step(fitted_forest, features.build_features(series).iloc[[t]])
    p2 = forecast.predict_one_step(fitted_forest, features.build_features(altered).iloc[[t]])
    pd.testing.assert_frame_equal(p1, p2)
    assert (p1["tree_low"] <= p1["tree_high"]).all()


def test_recursive_forecast_only_uses_history(fitted_forest):
    series = _synthetic_series()
    history = series[series[DATE_COLUMN] < "2024-01-01"]
    result = forecast.recursive_forecast(fitted_forest, history, horizon=24)
    assert list(result[DATE_COLUMN]) == list(pd.date_range("2024-01-01", periods=24, freq="MS"))
    assert (result["pred_revenue"] > 0).all()
    # Mismo resultado aunque los ingresos reales de la prueba fueran otros: la función nunca los recibe.
    again = forecast.recursive_forecast(fitted_forest, history.copy(), horizon=24)
    pd.testing.assert_frame_equal(result, again)
    # El primer mes recursivo coincide con la predicción a un paso (misma historia real).
    first = forecast.predict_one_step(fitted_forest, features.build_features(series).iloc[[96]])
    assert result["pred_revenue"].iloc[0] == pytest.approx(first["pred_revenue"].iloc[0])


def test_tree_predictions_require_a_forest():
    class Constant:
        def predict(self, x):
            return np.ones(len(x))

    feats = features.build_features(_synthetic_series()).iloc[[50]]
    with pytest.raises(TypeError, match="estimators_"):
        forecast.predict_one_step(Constant(), feats)
