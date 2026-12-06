"""Carga y validación del histórico mensual de ingresos de TrackFlow (CONTEXT-sales-forecasting.es.md §2, §4 y §5).

El CSV original se lee y nunca se escribe. `prepare_consolidated` devuelve una copia con la fecha parseada y ordenada, y
**rechaza** (no repara) los datos que incumplen el BRIEFING: un mes que falta, un mes repetido o un ingreso nulo o no
positivo no se imputan, porque inventarían ventas que no existen. Que el CSV provisto cumpla todo se comprueba en
`quality_report` y en los tests.

Política de nulos por columna (según su significado, sin imputación indiscriminada):

| Columna | Si falta | Por qué |
| --- | --- | --- |
| `month` | error | Sin fecha la fila no se puede colocar en la serie. |
| `revenue_eur` | error | Es la variable objetivo: imputarla sería fabricar ventas. |
| `market` | error | Sin mercado no se sabe si la fila es la `consolidated`. |
| `shipments_processed`, `avg_revenue_per_shipment_eur` | se admite y se cuenta | El modelo no las usa (ver `features`). |
"""

import hashlib
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CSV = REPO_ROOT / "data" / "raw" / "trackflow_sales.csv"

DATE_COLUMN = "month"
TARGET = "revenue_eur"
COLUMNS = ("month", "revenue_eur", "shipments_processed", "avg_revenue_per_shipment_eur", "market")
MARKETS = frozenset({"us", "spain", "consolidated"})
MAIN_MARKET = "consolidated"
REQUIRED_NON_NULL = ("month", "revenue_eur", "market")

# SHA-256 del CSV oficial del syllabus de 4Geeks con los finales de línea normalizados a LF. El fichero se distribuye con
# CRLF y git (core.autocrlf) puede cambiar esos bytes al hacer checkout: la huella normalizada es la misma en Windows,
# Linux y macOS, y cualquier cambio de un valor la rompe.
EXPECTED_SHA256_LF = "55702de2b06745b5aa810f4e0faa5ad6c49c49581c83dadc91a993771553348b"


class SalesDataError(ValueError):
    """El CSV incumple el contrato del BRIEFING (columnas, fechas, meses, ingresos)."""


def content_sha256(path: Path | str = DEFAULT_CSV) -> str:
    """Huella SHA-256 del fichero con CRLF normalizado a LF (ver `EXPECTED_SHA256_LF`)."""
    path = Path(path)
    if not path.is_file():
        raise SalesDataError(f"No existe el dataset de ventas: {path}")
    data = path.read_bytes()
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def load_raw(path: Path | str = DEFAULT_CSV) -> pd.DataFrame:
    """Lee el CSV tal cual (todas las filas y mercados), sin convertir ni modificar nada."""
    path = Path(path)
    if not path.is_file():
        raise SalesDataError(f"No existe el dataset de ventas: {path}")
    return pd.read_csv(path, dtype={"month": "string", "market": "string"})


def _check_columns(raw: pd.DataFrame) -> None:
    missing = [c for c in COLUMNS if c not in raw.columns]
    extra = [c for c in raw.columns if c not in COLUMNS]
    if missing or extra:
        raise SalesDataError(f"Columnas distintas de las del BRIEFING: faltan {missing}, sobran {extra}.")


def _parse_months(values: pd.Series) -> pd.Series:
    parsed = pd.to_datetime(values, format="%Y-%m-%d", errors="coerce")
    bad = values[parsed.isna() & values.notna()]
    if not bad.empty:
        raise SalesDataError(f"Fechas que no siguen el formato YYYY-MM-DD: {sorted(bad.unique().tolist())[:5]}")
    not_first = parsed[parsed.dt.day != 1]
    if not not_first.empty:
        raise SalesDataError(f"`month` debe ser el primer día del mes: {not_first.dt.date.astype(str).tolist()[:5]}")
    return parsed


def missing_months(months: pd.Series) -> list[str]:
    """Meses del rango [min, max] que no aparecen en la serie (YYYY-MM)."""
    if months.empty:
        return []
    full = pd.date_range(months.min(), months.max(), freq="MS")
    return [m.strftime("%Y-%m") for m in full.difference(pd.DatetimeIndex(months))]


def prepare_consolidated(raw: pd.DataFrame) -> pd.DataFrame:
    """Filas `consolidated` validadas, con `month` como fecha y orden cronológico (copia: `raw` no cambia)."""
    _check_columns(raw)
    nulls = {c: int(raw[c].isna().sum()) for c in REQUIRED_NON_NULL if raw[c].isna().any()}
    if nulls:
        raise SalesDataError(f"Valores nulos en columnas que no admiten imputación: {nulls}")
    unknown = sorted(set(raw["market"].str.strip()) - MARKETS)
    if unknown:
        raise SalesDataError(f"Mercados no previstos en el BRIEFING: {unknown}")

    df = raw.loc[raw["market"].str.strip() == MAIN_MARKET].copy()
    if df.empty:
        raise SalesDataError("No hay filas `consolidated`, que son la serie principal del modelo.")
    df["market"] = df["market"].str.strip()
    df[DATE_COLUMN] = _parse_months(df[DATE_COLUMN])
    duplicated = df.loc[df[DATE_COLUMN].duplicated(keep=False), DATE_COLUMN]
    if not duplicated.empty:
        raise SalesDataError(f"Meses repetidos: {sorted(duplicated.dt.strftime('%Y-%m').unique().tolist())}")
    df[TARGET] = pd.to_numeric(df[TARGET], errors="raise").astype(float)
    if (df[TARGET] <= 0).any():
        bad = df.loc[df[TARGET] <= 0, DATE_COLUMN].dt.strftime("%Y-%m").tolist()
        raise SalesDataError(f"`revenue_eur` debe ser positivo (BRIEFING §5): {bad}")

    df = df.sort_values(DATE_COLUMN, kind="stable").reset_index(drop=True)
    gaps = missing_months(df[DATE_COLUMN])
    if gaps:
        raise SalesDataError(f"Faltan meses en la serie (no se imputan): {gaps}")
    return df


def quality_report(raw: pd.DataFrame) -> dict:
    """Diagnóstico del CSV sin modificarlo: nulos, duplicados, huecos, rangos e identidad ingreso = envíos × medio."""
    months = pd.to_datetime(raw["month"], format="%Y-%m-%d", errors="coerce")
    consolidated = raw["market"] == MAIN_MARKET
    implied = raw["shipments_processed"] * raw["avg_revenue_per_shipment_eur"]
    identity_error = (raw["revenue_eur"] - implied).abs() / raw["revenue_eur"]
    return {
        "rows": len(raw),
        "rows_by_market": {str(k): int(v) for k, v in raw["market"].value_counts().items()},
        "nulls_by_column": {c: int(raw[c].isna().sum()) for c in raw.columns},
        "duplicated_rows": int(raw.duplicated().sum()),
        "duplicated_months_consolidated": int(months[consolidated].duplicated().sum()),
        "unparseable_months": int(months.isna().sum() - raw["month"].isna().sum()),
        "first_month": months.min().strftime("%Y-%m"),
        "last_month": months.max().strftime("%Y-%m"),
        "missing_months": missing_months(months[consolidated].dropna()),
        "non_positive_revenue": int((raw["revenue_eur"] <= 0).sum()),
        # El ingreso medio por envío viene redondeado a 2 decimales: el error relativo máximo es del orden de 1e-4.
        "max_relative_error_revenue_vs_shipments_x_avg": float(identity_error.max()),
    }
