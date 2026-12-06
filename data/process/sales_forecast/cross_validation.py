"""Validación cruzada temporal del modelo de predicción de ventas: pliegues cronológicos y sus invariantes.

Envuelve `sklearn.model_selection.TimeSeriesSplit` (el único módulo de este paquete que importa scikit-learn) y
**comprueba** cada pliegue en lugar de confiar en él: una serie desordenada, un pliegue que se solapa o un hueco
distinto del pedido lanzan `TemporalCVError` antes de entrenar nada.

Estrategia por defecto (diseño completo en `data/eval/evaluation_report.md`, §4):

- **5 pliegues de validación de 12 meses** al final de las filas de entrenamiento (2019, 2020, 2021, 2022 y 2023 con
  los datos reales). Un año entero por pliegue: cada pliegue contiene un ciclo estacional completo (pico de
  noviembre–diciembre y valle de febrero), así que los errores de los pliegues son comparables entre sí.
- **Ventana expansiva** (`max_train_size=None`): el modelo de producción se entrena con todo el histórico disponible, y
  con 81 filas recortar el pasado deja aún menos noviembres y diciembres para aprender los picos. La ventana deslizante
  se admite (`max_train_size`) para experimentos.
- **Sin hueco** (`gap=0`): el horizonte original es de un mes (predicción a un paso) y la etiqueta del mes `t` es solo
  `revenue_eur[t]`; no hay etiquetas que se solapen entre el último mes de entrenamiento y el primero de validación.
  Las features del primer mes de validación usan el último mes de entrenamiento como `lag_1`, igual que en producción.

Nunca se baraja: no se usan `KFold` ni `ShuffleSplit`.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.model_selection import TimeSeriesSplit

N_SPLITS = 5
VALIDATION_MONTHS = 12
GAP = 0
MIN_TRAIN_ROWS = 12  # al menos un ciclo estacional completo en el pliegue más pequeño


class TemporalCVError(ValueError):
    """Los datos o los pliegues no permiten una validación temporal sin fuga."""


class InsufficientWindowError(TemporalCVError):
    """No hay filas suficientes para los pliegues pedidos con el entrenamiento mínimo."""


@dataclass(frozen=True)
class Fold:
    number: int  # 1 = el más antiguo
    train_idx: np.ndarray  # posiciones (0-based) dentro de las filas que se parten
    val_idx: np.ndarray
    train_start: pd.Timestamp
    train_end: pd.Timestamp
    val_start: pd.Timestamp
    val_end: pd.Timestamp

    @property
    def validation_period(self) -> str:
        return f"{self.val_start:%Y-%m}–{self.val_end:%Y-%m}"

    @property
    def train_period(self) -> str:
        return f"{self.train_start:%Y-%m}–{self.train_end:%Y-%m}"

    def describe(self) -> dict:
        return {
            "fold": self.number,
            "train_period": self.train_period,
            "validation_period": self.validation_period,
            "train_rows": len(self.train_idx),
            "validation_rows": len(self.val_idx),
        }


def _check_dates(dates: pd.Series) -> pd.Series:
    if not pd.api.types.is_datetime64_any_dtype(dates):
        raise TemporalCVError("Las fechas deben ser de tipo fecha.")
    if dates.isna().any():
        raise TemporalCVError(f"Hay {int(dates.isna().sum())} fechas nulas.")
    if not dates.is_monotonic_increasing or dates.duplicated().any():
        raise TemporalCVError("Las filas deben estar en orden cronológico estricto (sin fechas repetidas).")
    return dates.reset_index(drop=True)


def temporal_folds(
    dates: pd.Series,
    n_splits: int = N_SPLITS,
    test_size: int = VALIDATION_MONTHS,
    gap: int = GAP,
    max_train_size: int | None = None,
    min_train_rows: int = MIN_TRAIN_ROWS,
) -> list[Fold]:
    """Pliegues cronológicos sobre filas ordenadas por `dates`, ya comprobados con `check_folds`."""
    if n_splits < 2 or test_size < 1 or gap < 0:
        raise TemporalCVError("n_splits ≥ 2, test_size ≥ 1 y gap ≥ 0.")
    dates = _check_dates(dates)
    needed = min_train_rows + gap + n_splits * test_size
    if len(dates) < needed:
        raise InsufficientWindowError(
            f"Hay {len(dates)} filas y {n_splits} pliegues de {test_size} con gap {gap} y un entrenamiento mínimo de "
            f"{min_train_rows} necesitan {needed}."
        )
    splitter = TimeSeriesSplit(n_splits=n_splits, test_size=test_size, gap=gap, max_train_size=max_train_size)
    folds = [
        Fold(
            number=i + 1,
            train_idx=train,
            val_idx=val,
            train_start=dates.iloc[train[0]],
            train_end=dates.iloc[train[-1]],
            val_start=dates.iloc[val[0]],
            val_end=dates.iloc[val[-1]],
        )
        for i, (train, val) in enumerate(splitter.split(np.arange(len(dates))))
    ]
    check_folds(folds, dates, gap=gap, expanding=max_train_size is None, min_train_rows=min_train_rows)
    return folds


def check_folds(
    folds: list[Fold],
    dates: pd.Series,
    gap: int = GAP,
    expanding: bool = True,
    min_train_rows: int = MIN_TRAIN_ROWS,
) -> None:
    """Invariantes de una validación temporal sin fuga. Lanza `TemporalCVError` con el primer incumplimiento."""
    dates = _check_dates(dates)
    n = len(dates)
    previous: Fold | None = None
    for fold in folds:
        tr, va = np.asarray(fold.train_idx), np.asarray(fold.val_idx)
        label = f"Pliegue {fold.number}"
        if len(tr) < min_train_rows or len(va) == 0:
            raise TemporalCVError(f"{label}: entrenamiento de {len(tr)} filas (< {min_train_rows}) o validación vacía.")
        for name, idx in (("entrenamiento", tr), ("validación", va)):
            if idx.min() < 0 or idx.max() >= n:
                raise TemporalCVError(f"{label}: índices de {name} fuera de las {n} filas permitidas.")
            if not np.array_equal(idx, np.arange(idx[0], idx[-1] + 1)):
                raise TemporalCVError(f"{label}: los índices de {name} no son un bloque cronológico contiguo.")
        if np.intersect1d(tr, va).size:
            raise TemporalCVError(f"{label}: índices compartidos entre entrenamiento y validación.")
        if tr.max() >= va.min():
            raise TemporalCVError(f"{label}: un índice de entrenamiento no es anterior a la validación.")
        if va.min() - tr.max() - 1 != gap:
            raise TemporalCVError(
                f"{label}: hueco de {va.min() - tr.max() - 1} filas entre conjuntos (esperado {gap})."
            )
        if dates.iloc[tr].max() >= dates.iloc[va].min():
            raise TemporalCVError(f"{label}: una fecha de entrenamiento no es anterior a la validación.")
        if previous is not None:
            if va.min() != previous.val_idx.max() + 1:
                raise TemporalCVError(f"{label}: la validación no continúa justo después del pliegue anterior.")
            if tr[-1] <= previous.train_idx[-1]:
                raise TemporalCVError(f"{label}: el final del entrenamiento no avanza respecto al pliegue anterior.")
            if expanding and (tr[0] != previous.train_idx[0] or len(tr) <= len(previous.train_idx)):
                raise TemporalCVError(
                    f"{label}: una ventana expansiva empieza en la misma fila y crece en cada pliegue."
                )
            if not expanding and tr[0] < previous.train_idx[0]:
                raise TemporalCVError(f"{label}: una ventana deslizante no puede retroceder su inicio.")
        previous = fold


def recent_window(fold: Fold, size: int) -> np.ndarray:
    """Las `size` filas de entrenamiento más recientes del pliegue (las inmediatamente anteriores a su validación).

    Base de la curva de aprendizaje: cambia el tamaño del entrenamiento sin cambiar la distancia a la validación.
    """
    if size < 1 or size > len(fold.train_idx):
        raise InsufficientWindowError(
            f"Pliegue {fold.number}: se piden {size} filas de entrenamiento y hay {len(fold.train_idx)}."
        )
    return np.asarray(fold.train_idx)[-size:]
