"""Métricas de evaluación del pronóstico, con su definición y su validez para una regresión.

Todas reciben arrays del **conjunto de prueba** (`y_true` reales, `y_pred` predichos) salvo `psi`, que compara dos
distribuciones cualesquiera (se documenta en cada llamada cuáles).

| Métrica | Definición | ¿Mide error de una regresión? |
| --- | --- | --- |
| MSE | `mean((y − ŷ)²)`, en EUR² | Sí. Penaliza los errores grandes; unidades al cuadrado. |
| RMSE | `sqrt(MSE)`, en EUR | Sí. Misma escala que las ventas. |
| MAE | `mean(|y − ŷ|)`, en EUR | Sí. Error medio que Finanzas puede leer directamente. |
| MAPE | `mean(|y − ŷ| / y)` | Sí, porque el ingreso es siempre positivo y lejos de 0 (BRIEFING §5). |
| R² | `1 − SS_res / SS_tot` | Sí. Varianza explicada frente a predecir la media de la prueba. |
| Sesgo | `mean(ŷ − y)` | Sí. > 0 sobreestima, < 0 subestima de forma sistemática. |
| PSI | `Σ (a_i − e_i) · ln(a_i / e_i)` sobre intervalos | **No.** Mide cambio de distribución, no exactitud. |
| Gini normalizado | `G(y, ŷ) / G(y, y)` (curva de Lorenz) | **Solo orden.** 1 = ordena los meses perfecto; ignora la escala. |
| K² de D'Agostino-Pearson | `Z(asimetría)² + Z(curtosis)²` de los residuos | **No.** Diagnóstico de normalidad de los residuos. |

**PSI.** Intervalos por cuantiles de la distribución de referencia (`expected`), con los extremos abiertos (−∞, +∞)
para que ningún valor quede fuera; proporciones 0 sustituidas por `epsilon` (1e-4) para que el logaritmo exista.
Umbrales habituales: < 0,10 estable, 0,10–0,25 cambio moderado, > 0,25 cambio significativo. Con 24 meses de prueba se
usan 5 intervalos (quintiles): con 10, cada intervalo tendría ~2 observaciones y el índice sería ruido.

**Gini.** Definición «normalized Gini» de las competiciones de seguros (Allstate, Liberty Mutual, Porto Seguro): se
ordenan los meses de mayor a menor predicción, se acumula la proporción del ingreso real y se mide el área entre esa
curva y la diagonal; se divide por el Gini del orden perfecto. Solo depende del **orden** de las predicciones: un modelo
que predice siempre la mitad de cada valor obtiene 1. El Gini «de clasificación» (2·AUC − 1) no es aplicable: no hay
una variable binaria etiquetada (por ejemplo, «caída atípica») en el dataset y no se inventa.

**K2 Score.** No existe una métrica de regresión estándar con ese nombre (ni en scikit-learn, ni en el syllabus de
4Geeks, ni en el BRIEFING). El único estadístico verificable que se llama literalmente K² es el test ómnibus de
normalidad de D'Agostino-Pearson (`scipy.stats.normaltest`), que se calcula aquí sobre los residuos de prueba: un p-valor
> 0,05 no rechaza la normalidad (útil para saber si un intervalo simétrico tiene sentido). La otra lectura plausible es
una errata de «R2 score» (R²), que se reporta aparte con su nombre. La aproximación χ²(2) del test es asintótica: con 24
residuos su p-valor es orientativo.
"""

import numpy as np
from scipy import stats

PSI_EPSILON = 1e-4
PSI_BINS = 5


def _pair(y_true, y_pred) -> tuple[np.ndarray, np.ndarray]:
    a = np.asarray(y_true, dtype=float)
    b = np.asarray(y_pred, dtype=float)
    if a.shape != b.shape or a.ndim != 1:
        raise ValueError(f"y_true e y_pred deben ser vectores de la misma longitud ({a.shape} frente a {b.shape}).")
    if a.size == 0:
        raise ValueError("No hay observaciones que evaluar.")
    if not (np.isfinite(a).all() and np.isfinite(b).all()):
        raise ValueError("Hay valores no finitos (NaN o infinito).")
    return a, b


def mse(y_true, y_pred) -> float:
    a, b = _pair(y_true, y_pred)
    return float(np.mean((a - b) ** 2))


def rmse(y_true, y_pred) -> float:
    return float(np.sqrt(mse(y_true, y_pred)))


def mae(y_true, y_pred) -> float:
    a, b = _pair(y_true, y_pred)
    return float(np.mean(np.abs(a - b)))


def mape(y_true, y_pred) -> float:
    """Error porcentual absoluto medio (fracción: 0,05 = 5 %). Exige y_true > 0."""
    a, b = _pair(y_true, y_pred)
    if (a <= 0).any():
        raise ValueError("MAPE no es interpretable con valores reales ≤ 0.")
    return float(np.mean(np.abs(a - b) / a))


def r2(y_true, y_pred) -> float:
    a, b = _pair(y_true, y_pred)
    ss_tot = float(np.sum((a - a.mean()) ** 2))
    if ss_tot == 0:
        raise ValueError("R² no está definido si todos los valores reales son iguales.")
    return 1.0 - float(np.sum((a - b) ** 2)) / ss_tot


def bias(y_true, y_pred) -> float:
    """Error medio con signo, `mean(ŷ − y)`: positivo = el modelo sobreestima."""
    a, b = _pair(y_true, y_pred)
    return float(np.mean(b - a))


def psi(expected, actual, bins: int = PSI_BINS, epsilon: float = PSI_EPSILON) -> float:
    """Population Stability Index de `actual` frente a la distribución de referencia `expected`."""
    e = np.asarray(expected, dtype=float)
    a = np.asarray(actual, dtype=float)
    if e.size < bins or a.size == 0:
        raise ValueError(f"PSI necesita al menos {bins} valores de referencia y uno a comparar.")
    if not (np.isfinite(e).all() and np.isfinite(a).all()):
        raise ValueError("Hay valores no finitos (NaN o infinito).")
    inner = np.unique(np.quantile(e, np.linspace(0, 1, bins + 1)[1:-1]))
    edges = np.concatenate(([-np.inf], inner, [np.inf]))
    e_share = np.histogram(e, edges)[0] / e.size
    a_share = np.histogram(a, edges)[0] / a.size
    e_share = np.where(e_share == 0, epsilon, e_share)
    a_share = np.where(a_share == 0, epsilon, a_share)
    return float(np.sum((a_share - e_share) * np.log(a_share / e_share)))


def gini(y_true, y_pred) -> float:
    """Gini sin normalizar: área entre la curva de Lorenz ordenada por la predicción y la diagonal."""
    a, b = _pair(y_true, y_pred)
    if a.sum() == 0:
        raise ValueError("Gini no está definido si la suma de los valores reales es 0.")
    n = a.size
    order = np.lexsort((np.arange(n), -b))  # de mayor a menor predicción; empates por posición
    cumulative_share = np.cumsum(a[order]) / a.sum()
    return float(cumulative_share.sum() / n - (n + 1) / (2 * n))


def normalized_gini(y_true, y_pred) -> float:
    """Gini del modelo dividido por el del orden perfecto: 1 = mismo orden que la realidad, 0 = orden aleatorio."""
    perfect = gini(y_true, y_true)
    if perfect == 0:
        raise ValueError("Gini normalizado no está definido si todos los valores reales son iguales.")
    return gini(y_true, y_pred) / perfect


def dagostino_k2(residuals) -> tuple[float, float]:
    """Estadístico K² de D'Agostino-Pearson y su p-valor (normalidad de los residuos). Necesita ≥ 8 valores."""
    r = np.asarray(residuals, dtype=float)
    if r.size < 8:
        raise ValueError("El test K² de D'Agostino-Pearson necesita al menos 8 residuos.")
    if not np.isfinite(r).all():
        raise ValueError("Hay residuos no finitos.")
    result = stats.normaltest(r)
    return float(result.statistic), float(result.pvalue)
