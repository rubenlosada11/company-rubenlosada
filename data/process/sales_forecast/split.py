"""Separación cronológica del histórico: primeros 8 años naturales para entrenar y los 2 más recientes para probar.

Requisito innegociable del ejercicio (sin `train_test_split` aleatorio). La unidad es el **año natural completo**: el
BRIEFING describe 10 años de enero a diciembre (2016-01 … 2025-12, 120 meses), así que «8 años» son los 8 primeros años
naturales y la frontera es el 1 de enero del primer año de prueba. No se asume que haya 120 filas: se comprueba.

Si el histórico no tiene exactamente `train_years + test_years` años completos y consecutivos, o tiene fechas
repetidas, nulas o que no son el día 1 de un mes, la función lanza `TemporalSplitError` (o su subclase
`InsufficientHistoryError`) en lugar de partir un histórico que no cumple la regla: recortar o rellenar años cambiaría
el experimento sin que nadie lo decida.
"""

from dataclasses import dataclass

import pandas as pd

TRAIN_YEARS = 8
TEST_YEARS = 2
MONTHS_PER_YEAR = 12


class TemporalSplitError(ValueError):
    """El histórico no permite aplicar la regla 8 años / 2 años sin alterar los datos."""


class InsufficientHistoryError(TemporalSplitError):
    """No hay suficientes años completos para construir entrenamiento y prueba."""


@dataclass(frozen=True)
class TemporalSplit:
    train: pd.DataFrame
    test: pd.DataFrame
    boundary: pd.Timestamp  # primer mes de prueba: train < boundary <= test
    train_years: tuple[int, ...]
    test_years: tuple[int, ...]

    def summary(self, date_column: str = "month") -> list[dict]:
        """Tabla de la partición (fechas, años y registros reales de cada conjunto)."""
        rows = []
        for name, frame, years in (
            ("Entrenamiento", self.train, self.train_years),
            ("Prueba", self.test, self.test_years),
        ):
            rows.append(
                {
                    "set": name,
                    "start": frame[date_column].min().strftime("%Y-%m-%d"),
                    "end": frame[date_column].max().strftime("%Y-%m-%d"),
                    "years": len(years),
                    "first_year": years[0],
                    "last_year": years[-1],
                    "rows": len(frame),
                }
            )
        return rows


def _validated_dates(df: pd.DataFrame, date_column: str) -> pd.Series:
    if date_column not in df.columns:
        raise TemporalSplitError(f"Falta la columna temporal `{date_column}`.")
    dates = df[date_column]
    if not pd.api.types.is_datetime64_any_dtype(dates):
        raise TemporalSplitError(f"`{date_column}` debe ser de tipo fecha (usa dataset.prepare_consolidated).")
    if dates.isna().any():
        raise TemporalSplitError(f"`{date_column}` tiene {int(dates.isna().sum())} fechas nulas.")
    if dates.duplicated().any():
        repeated = sorted(dates[dates.duplicated(keep=False)].dt.strftime("%Y-%m").unique())
        raise TemporalSplitError(f"Fechas repetidas: {repeated}. Cada mes debe aparecer una sola vez.")
    if (dates.dt.day != 1).any():
        raise TemporalSplitError(f"`{date_column}` debe contener el primer día de cada mes.")
    return dates


def temporal_train_test_split(
    df: pd.DataFrame,
    date_column: str = "month",
    train_years: int = TRAIN_YEARS,
    test_years: int = TEST_YEARS,
) -> TemporalSplit:
    """Parte `df` en los primeros `train_years` años naturales y los últimos `test_years`, sin mezclar fechas."""
    if train_years < 1 or test_years < 1:
        raise TemporalSplitError("train_years y test_years deben ser al menos 1.")
    dates = _validated_dates(df, date_column)
    ordered = df.assign(**{date_column: dates}).sort_values(date_column, kind="stable").reset_index(drop=True)

    months_per_year = ordered[date_column].dt.year.value_counts().sort_index()
    incomplete = {int(y): int(n) for y, n in months_per_year.items() if n != MONTHS_PER_YEAR}
    complete_years = [int(y) for y, n in months_per_year.items() if n == MONTHS_PER_YEAR]
    needed = train_years + test_years
    if len(complete_years) < needed:
        raise InsufficientHistoryError(
            f"Se necesitan {needed} años completos (12 meses cada uno) y hay {len(complete_years)}"
            + (f"; años incompletos (meses): {incomplete}" if incomplete else "")
            + "."
        )
    if incomplete:
        raise TemporalSplitError(f"Hay años incompletos (meses por año): {incomplete}. No se recortan ni se rellenan.")
    years = complete_years
    if years != list(range(years[0], years[0] + len(years))):
        raise TemporalSplitError(f"Los años no son consecutivos: {years}.")
    if len(years) != needed:
        raise TemporalSplitError(
            f"El histórico tiene {len(years)} años ({years[0]}–{years[-1]}) y la regla exige exactamente {needed}."
        )

    boundary = pd.Timestamp(year=years[train_years], month=1, day=1)
    train = ordered.loc[ordered[date_column] < boundary].reset_index(drop=True)
    test = ordered.loc[ordered[date_column] >= boundary].reset_index(drop=True)

    # Invariantes (no deberían fallar nunca tras las comprobaciones anteriores).
    assert train[date_column].max() < test[date_column].min()
    assert not set(train[date_column]) & set(test[date_column])
    assert len(train) == train_years * MONTHS_PER_YEAR and len(test) == test_years * MONTHS_PER_YEAR
    return TemporalSplit(
        train=train,
        test=test,
        boundary=boundary,
        train_years=tuple(years[:train_years]),
        test_years=tuple(years[train_years:]),
    )
