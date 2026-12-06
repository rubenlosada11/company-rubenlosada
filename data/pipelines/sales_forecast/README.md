# Predicción de ventas — modelo de regresión (Random Forest)

Práctica de AI Engineering (4Geeks Academy), sin número de hito. Fuente de verdad:
[`CONTEXT-sales-forecasting.es.md`](../../../CONTEXT-sales-forecasting.es.md) (BRIEFING oficial de TrackFlow, copiado sin
cambios). Todas las cifras de este documento salen de [`data/eval/sales_forecast/metrics.json`](../../eval/sales_forecast/metrics.json),
que genera el script; no hay ninguna escrita a mano.

## 1. Objetivo

Thomas Harry (CEO) y Finanzas quieren saber si es posible **anticipar la facturación de los próximos meses** a partir
del histórico antes de invertir en un dashboard ejecutivo. La pregunta no es «¿podemos sacar un error bajo?», sino
«¿un modelo que nunca ha visto los dos últimos años los predice con un error aceptable y explicable?».

**Respuesta corta:** sí para este dataset, con matices. Entrenado solo con 2016–2023, el modelo predice 2024–2025 con un
error medio del **3,1 %** al mes (39,5 mil € sobre 1,30 M€ de media), un **28 % menos** que la mejor predicción sencilla
sin modelo, y con un intervalo del 80 % que contuvo 22 de los 24 meses. Las limitaciones (§9) impiden darlo por listo
para producción.

## 2. Dataset y contexto

`data/raw/trackflow_sales.csv` (versionado, **solo lectura**): 120 filas mensuales de 2016-01 a 2025-12, idéntico al CSV
oficial del syllabus (SHA-256 con finales LF `55702de2…348b`, comprobado en cada ejecución y en los tests).

| Columna | Tipo | Significado | Uso en el modelo |
| --- | --- | --- | --- |
| `month` | fecha `YYYY-MM-01` | primer día del mes | eje temporal y features de calendario |
| `revenue_eur` | float | ingresos consolidados del mes (EUR) | **variable objetivo** y origen de los lags |
| `shipments_processed` | int | envíos del mes (ambos países) | **no**: fuga (ver abajo) |
| `avg_revenue_per_shipment_eur` | float | ingreso medio por envío | **no**: fuga (ver abajo) |
| `market` | string | `us` / `spain` / `consolidated` | solo hay `consolidated` (la serie principal) |

Calidad (`quality` en `metrics.json`): 0 nulos, 0 duplicados, 0 meses faltantes, ingresos todos positivos, sin
residuos atípicos (|z| > 3) en la descomposición. **`revenue_eur = shipments_processed × avg_revenue_per_shipment_eur`**
(error relativo máximo 8,5·10⁻⁶, por el redondeo del ingreso medio a céntimos): usar esas columnas del mismo mes sería darle al
modelo la respuesta, y además no se conocen hasta cerrar el mes. No se imputa nada: un mes que faltara, un mes repetido
o un ingreso nulo hacen fallar la carga (`dataset.prepare_consolidated`) en lugar de inventar ventas.

**Lo que dice el BRIEFING frente a lo que hay en los datos** (EDA, solo años de entrenamiento salvo los totales):

| Patrón del BRIEFING | Medido | ¿Coincide? |
| --- | --- | --- |
| Crecimiento anual alterno entre X+Y y X−Y (3 %–9 %) | +9,6 / +1,8 / +9,4 / +2,9 / +8,0 / +2,8 / +10,1 / +4,0 / +7,9 % (2017→2025) | La **alternancia** sí, siempre positiva; los extremos se salen un poco de 3–9 % por el ruido mensual |
| Noviembre–diciembre +25–35 % | +27,0 % y +23,9 % frente a los meses normales (factor estacional) | Sí (diciembre, en el límite inferior) |
| Febrero −10–15 % | −11,2 % frente a los meses normales | Sí |
| Resto de meses ±5 % | residuo de la descomposición: desviación típica 2,6 % | Sí |

Medido frente a la media **anual** (que incluye los picos) los porcentajes cambian (noviembre +25,0 %, febrero −16,1 %):
la referencia «promedio» del BRIEFING es ambigua y se documentan las dos.

**Discrepancia con `CONTEXT.es.md`:** el contexto general habla de «alrededor de 9 millones de euros anuales»; el dataset
da 9,4 M€ en 2016 y **16,2 M€ en 2025**. No se ha modificado ningún CONTEXT (requiere confirmación): el modelo usa el
dataset del BRIEFING, que es su fuente de verdad.

## 3. Estructura

| Ruta | Qué es |
| --- | --- |
| [`pyproject.toml`](./pyproject.toml) · [`uv.lock`](./uv.lock) | Entorno uv propio del experimento (pandas, numpy, scikit-learn, scipy, statsmodels, matplotlib; pytest en `dev`) |
| [`data/process/sales_forecast/`](../../process/sales_forecast/) | Funciones puras y probadas: `dataset` (carga y validación), `split` (8/2 años), `features` (causales), `forecast` (predicción con un modelo ya entrenado), `metrics` |
| [`scripts/train_sales_forecast.py`](../../../scripts/train_sales_forecast.py) | Script del BRIEFING: EDA, ajuste, entrenamiento, evaluación, figuras e informe |
| [`data/eval/sales_forecast/`](../../eval/sales_forecast/) | Resultados versionados: `metrics.json`, `predictions.csv`, `cv_results.csv`, `figures/*.png` |
| [`tests/pipelines/test_sales_forecast.py`](../../../tests/pipelines/test_sales_forecast.py) | 34 tests: split 8/2, fuga, causalidad, integridad del CSV, métricas, predicción |
| [`scripts/evaluate_sales_forecast.py`](../../../scripts/evaluate_sales_forecast.py) · `data/process/sales_forecast/cross_validation.py` · `evaluation.py` | **Evaluación formal** del mismo modelo (proyecto posterior): validación cruzada temporal de 5 pliegues anuales, MAE/RMSE de entrenamiento y validación, curva de aprendizaje y diagnóstico. Informe: [`data/eval/evaluation_report.md`](../../eval/evaluation_report.md); tests: [`tests/pipelines/test_sales_forecast_evaluation.py`](../../../tests/pipelines/test_sales_forecast_evaluation.py) |

**Por qué un proyecto uv aquí y no en la raíz:** `uv init` en la raíz crearía un proyecto Python raíz (un «workspace raíz»,
que `AGENTS.md` reserva para confirmación), y añadir scikit-learn y matplotlib a `services/api` engordaría la imagen
Docker de la API sin que la API las use. Es el mismo patrón que ya usa el repo (`uv run --project services/api …`).

## 4. Preparación de los datos y features

Todo se calcula con la serie ordenada y **solo con meses anteriores** al que se predice (`shift(k)`, k ≥ 1, antes de
`rolling()`):

| Grupo | Features en euros (intermedias) | Features del modelo (sin unidades) |
| --- | --- | --- |
| Lags | `lag_1`, `lag_2`, `lag_12` | `lag_1_rel = lag_1 / rolling_mean_12`, `lag_12_rel = lag_12 / rolling_mean_12` |
| Rodantes | `rolling_mean_3`, `rolling_mean_3_prev_year`, `rolling_mean_12`, `rolling_std_12` | `volatility_12 = rolling_std_12 / rolling_mean_12`, `growth_3m_yoy = rolling_mean_3 / rolling_mean_3_prev_year − 1` |
| Calendario | — | `month_of_year`, `month_sin`, `month_cos` |

**El objetivo es un ratio, no el ingreso en bruto.** Un Random Forest predice promedios de lo que vio al entrenar: no
puede predecir más que el máximo de 2016–2023, y 2024–2025 están por encima (ver `eda_distribution.png`: PSI del ingreso
entrenamiento → prueba = 5,89). El modelo aprende `target_ratio = revenue / rolling_mean_12` (≈ 1 en un mes normal, ≈ 1,3
en noviembre y diciembre, ≈ 0,85 en febrero), que no tiene tendencia, y la predicción en euros se reconstruye con
`ratio × rolling_mean_12`, un nivel que ya se conoce al predecir. La serie original no se toca.

**Excluidos a propósito:** `shipments_processed` y `avg_revenue_per_shipment_eur` del mismo mes (fuga), `year` o un índice
de tiempo (los años de prueba quedan fuera del rango visto y el árbol los trataría como 2023) y el trimestre (redundante
con el mes para un árbol).

**Escalado:** no se escala. Los árboles parten por umbrales y son invariantes a transformaciones monótonas de cada
variable; un escalador no cambiaría ninguna predicción y sería una pieza más que ajustar (solo con entrenamiento). La
normalización que sí importa, la del nivel, se hace con la media rodante causal.

Las primeras 15 filas (2016-01 a 2017-03) no tienen historia suficiente para `growth_3m_yoy` y **no se imputan**: el
modelo se entrena con 81 meses (2017-04 a 2023-12).

## 5. Separación temporal 8 / 2 años

`split.temporal_train_test_split` exige exactamente 10 años naturales completos y consecutivos, sin fechas repetidas
ni nulas, y corta el 1 de enero del noveno año. Nada aleatorio (`train_test_split` no se usa).

| Conjunto | Fecha inicial | Fecha final | Años | Registros |
| --- | --- | --- | --- | --- |
| Entrenamiento | 2016-01-01 | 2023-12-01 | 8 (2016–2023) | 96 (81 con features completas) |
| Prueba | 2024-01-01 | 2025-12-01 | 2 (2024–2025) | 24 |

Garantías comprobadas (código y tests): `max(fecha_train) < min(fecha_test)`, ninguna fecha en ambos conjuntos, orden
cronológico aunque la entrada venga desordenada, error si faltan años o meses o si sobran años, features de cada mes
idénticas aunque se cambie el futuro, objetivo del mes `t` fuera de sus propias features, hiperparámetros elegidos sin
ver la prueba y descomposición y estacionalidad del EDA medidas solo con 2016–2023.

## 6. Algoritmo: Random Forest

`RandomForestRegressor` de scikit-learn, 500 árboles, `random_state=42`.

| Criterio | Situación real | Lleva a… |
| --- | --- | --- |
| Tamaño de los datos | 81 filas de entrenamiento | un modelo con pocos hiperparámetros sensibles: el *boosting* encadena árboles que corrigen el error del anterior y con 81 filas se ajusta con facilidad al ruido |
| Nº de variables | 7 | no hace falta la capacidad extra de XGBoost |
| Relaciones | estacionalidad fuerte y regular + crecimiento suave | un promedio de árboles poco profundos las capta (la validación eligió profundidad 3) |
| Explicabilidad para Finanzas | requisito del ticket | «media de 500 árboles» se explica en una frase; importancia de cada feature (§8) |
| Tiempo de ajuste | 4 pliegues temporales | una rejilla pequeña (27 combinaciones, ~45 s) basta: un solo hiperparámetro importa de verdad (ver abajo) |
| Reproducibilidad | semilla fija | resultados idénticos byte a byte en ejecuciones repetidas (comprobado) |

**Limitación común a los dos algoritmos:** ni RF ni XGBoost extrapolan una tendencia, por eso se modela el ratio (§4).
No se entrenó XGBoost (el ejercicio pide elegir uno), así que **no se afirma** que RF sea mejor que XGBoost aquí; solo que
es una elección adecuada y suficiente.

**Ajuste de hiperparámetros, solo con el entrenamiento:** `TimeSeriesSplit(n_splits=4, test_size=12)` sobre los 81 meses
de entrenamiento, con pliegues de validación de un año natural cada uno (2020, 2021, 2022 y 2023; el primero entrena con
33 meses). Rejilla: `max_depth ∈ {3, 5, None}`, `min_samples_leaf ∈ {1, 3, 5}`, `max_features ∈ {1.0, 0.5, "sqrt"}`;
criterio: MAE en euros a un paso. Ganador: **`max_depth=3`, `max_features=0.5`, `min_samples_leaf=1`**, MAE de validación
35.196 € (± 2.406 € entre pliegues), frente a 68.095 € de media de la referencia «mismo mes del año anterior» en los mismos
pliegues. Lo que decide es `min_samples_leaf`: con hojas de 1 mes el MAE está entre 35,2 y 37,3 mil €; con hojas de 5,
entre 42,8 y 48,2 mil € (hasta un 37 % peor), porque una hoja grande mezcla los pocos noviembres y diciembres de
entrenamiento (14 de 81 meses) con meses normales y aplana los picos. La profundidad cambia poco (≤ 2,7 % con el
resto fijo). Tabla completa: `cv_results.csv`. El modelo final se entrena con los 81 meses de 2017-04 a 2023-12.

**Sobreajuste:** MAE dentro de muestra 27.339 € (2,75 %), validación 35.196 €, prueba 39.491 €. La diferencia es moderada
y la profundidad 3 limita la memorización. Que el error de prueba sea algo mayor que el de validación es lo esperable:
el último año de prueba está a 24 meses del entrenamiento. El diagnóstico formal (validación cruzada de 5 pliegues,
curva de aprendizaje, estabilidad y acción correctiva) está en [`data/eval/evaluation_report.md`](../../eval/evaluation_report.md).

## 7. Métricas sobre la prueba (2024–2025, 24 meses)

Predicción **a un paso**: para cada mes se usan los ingresos reales hasta el mes anterior, que se conocen al cerrarlo. El
modelo **no** se reentrena con ellos. Media del ingreso mensual de prueba: **1.299.073 €**.

| Métrica | Resultado | Interpretación | Validez para regresión |
| --- | ---: | --- | --- |
| MSE | 1.981.780.669 € ² | error cuadrático medio; en EUR², difícil de leer solo | Sí |
| MSE / media² | 0,117 % | lo que pide el BRIEFING «como % del ingreso medio»; al ser cuadrático, mejor leer el RMSE | Sí (normalizado) |
| RMSE | 44.517 € (3,43 % de la media) | error típico en euros; pesa más los meses con error grande | Sí |
| MAE | 39.491 € | **error medio por mes** | Sí |
| MAPE | 3,07 % | error medio relativo (el ingreso nunca se acerca a 0) | Sí |
| R² | 0,932 | explica el 93 % de la variación mensual de la prueba | Sí |
| Sesgo | +3.778 € (+0,3 %) | sin sesgo sistemático global | Sí |
| PSI | ver tabla siguiente | estabilidad de distribuciones | Condicionada: no mide error |
| Gini normalizado | 0,898 | ordena bien los meses (picos, valles, meses normales) | Solo orden, no escala |
| «K2 Score» → K² de D'Agostino-Pearson | 2,29 (p = 0,318) | residuos compatibles con una normal | No es error: diagnóstico de residuos |
| Cobertura del intervalo 80 % | 91,7 % (22 de 24) | intervalo algo conservador (ancho medio 128.162 €) | Sí |

**PSI** (5 intervalos por cuantiles de la referencia, ε = 10⁻⁴ en intervalos vacíos; < 0,10 estable, 0,10–0,25 moderado,
> 0,25 significativo):

| Qué se compara | PSI | Lectura |
| --- | ---: | --- |
| Ingreso real: entrenamiento → prueba | 5,89 | cambio enorme **esperado**: la empresa crece. Por eso el ingreso en bruto no sirve como objetivo de un árbol |
| Ratio objetivo (`revenue / rolling_mean_12`): entrenamiento → prueba | 0,167 | cambio moderado de la relación que aprende el modelo; vigilarlo si se pone en producción |
| Predicción frente a real (prueba) | 1,56 | las predicciones son más suaves que la realidad (no reproducen el ruido mensual de ±5 %): caen en 4 de 5 intervalos y el vacío, con ε, dispara el índice. Con 24 meses el PSI es muy frágil |
| Mezcla Los Ángeles / Zaragoza (lo que pide el BRIEFING) | **no calculable** | el CSV solo trae filas `consolidated`; no se inventa el reparto 60/40 |

**Gini.** Se usa el *normalized Gini* para regresión (Lorenz ordenado por la predicción, dividido por el orden perfecto).
Responde a la pregunta de Thomas de forma parcial: un 0,898 indica que el modelo separa bien un febrero normal de un mes
normal y de un pico, pero **no** que detecte caídas atípicas: el dataset no tiene ninguna etiquetada (ni residuos atípicos)
y no se inventan.

**«K2 Score».** No existe una métrica de regresión estándar con ese nombre: no aparece en scikit-learn, en el syllabus de
4Geeks ni en el BRIEFING. El único estadístico verificable que se llama así es el **K² de D'Agostino-Pearson**
(`scipy.stats.normaltest`, asimetría y curtosis de los residuos), y es lo que se reporta. La otra lectura plausible
(errata de «R2 score») está cubierta por la fila R². **Pendiente de confirmar con el tech lead** cuál de las dos espera.

### Comparación con predicciones sin modelo (mismos 24 meses, sin mirar al futuro)

| Predicción | MAE | MAPE | R² | Gini | Sesgo |
| --- | ---: | ---: | ---: | ---: | ---: |
| **Random Forest, a un paso** | **39.491 €** | **3,07 %** | **0,932** | 0,898 | +3.778 € |
| Mismo mes del año anterior × crecimiento del nivel | 54.990 € | 4,34 % | 0,856 | 0,794 | +8.303 € |
| Mismo mes del año anterior | 79.724 € | 5,99 % | 0,703 | 0,851 | −73.527 € |
| Mes anterior | 111.863 € | 8,30 % | 0,008 | 0,403 | −8.577 € |
| **Random Forest, recursivo 24 meses** (todo predicho a 31-12-2023) | **41.627 €** | **3,32 %** | **0,916** | 0,898 | +27.357 € |
| 2023 repetido dos años | 103.201 € | 7,68 % | 0,475 | 0,727 | −97.517 € |
| 2023 × último crecimiento anual (+10,1 %) | 93.013 € | 7,33 % | 0,602 | **0,921** | +90.937 € |

### Interpretación para Finanzas

- **Cuánto se equivoca:** unos **40 mil € al mes de media** (3,1 %) sobre una facturación media de 1,30 M€; el error típico
  (RMSE) es de 45 mil €. Al año, los errores mensuales se compensan en parte: el sesgo global es de solo +0,3 %.
- **Estacionalidad:** la capta. En los meses pico el error fue de +1,7 % y −2,8 % (2024) y de −4,3 % y −2,2 % (2025); en
  febrero, +3,9 % y −2,1 %. El mes y la memoria del mismo mes del año anterior (`lag_12_rel`) suman el 79 % de la
  importancia del modelo.
- **Tendencia:** la reproduce, pero llega tarde a los cambios de ritmo. 2023 creció un 10,1 % y 2024 solo un 4,0 %: de julio
  a octubre de 2024 el modelo sobreestimó entre un 3,5 % y un 4,6 % seguidos, y a principios de 2025, cuando el crecimiento
  volvió a subir, subestimó (marzo de 2025, −6,5 %, el peor mes). En el escenario recursivo, el sesgo es de +27 mil € al
  mes (+2,1 %), porque arrastra el crecimiento alto de 2023.
- **Errores grandes:** el mayor es de ±6,5 % (enero de 2024 y marzo de 2025). Ningún mes supera el 7 %.
- **Lo que no puede mejorar:** según el BRIEFING, el resto de meses fluctúa un ±5 % de forma aleatoria. El modelo predice la
  parte regular (nivel, estacionalidad), no ese ruido. Un error medio del 3 % está cerca de ese suelo.
- **Planificación a dos años:** con los datos hasta diciembre de 2023, el error recursivo fue del 3,6 % en 2024 y del 3,0 %
  en 2025 (3,3 % en conjunto), menos de la mitad que repetir 2023 con o sin crecimiento (7,7 % y 7,3 %).

## 8. Visualización e incertidumbre

![Predicción frente a real en la prueba](../../eval/sales_forecast/figures/forecast_test.png)

[`forecast_test.png`](../../eval/sales_forecast/figures/forecast_test.png) muestra los 24 meses de prueba (con 2023 en gris
como contexto): el ingreso real, la predicción a un paso y dos bandas:

1. **Intervalo empírico del 80 %** (banda clara). Se calibra **solo con el entrenamiento**: residuos
   `log(real / predicho)` de las 48 predicciones fuera de muestra de la validación temporal (2020–2023), cuantiles 10 % y
   90 % (−4,9 % y +4,9 %), aplicados a cada predicción. La prueba no interviene en su construcción; solo se usa después
   para medir su cobertura: 91,7 % (22 de 24), algo por encima del 80 % nominal. Es conservador porque los modelos de los
   primeros pliegues se entrenaron con menos años. Limitaciones: supone que el error relativo de 2020–2023 se mantiene, es
   simétrico y no crece con el horizonte (vale para el paso siguiente, no para 24 meses), y 24 meses son pocos para
   comprobar la cobertura con precisión.
2. **Dispersión entre árboles P10–P90** (banda oscura): cuánto discrepan los 500 árboles. **No es un intervalo
   predictivo**: solo cubrió el 41,7 % de los meses (54,2 % en el recursivo), porque mide la incertidumbre del promedio de
   los árboles y no el ruido propio de cada mes.

Otras figuras de [`data/eval/sales_forecast/figures/`](../../eval/sales_forecast/figures/):
[`forecast_recursive.png`](../../eval/sales_forecast/figures/forecast_recursive.png) (escenario de planificación a 24
meses), [`errors_by_month.png`](../../eval/sales_forecast/figures/errors_by_month.png),
[`feature_importance.png`](../../eval/sales_forecast/figures/feature_importance.png) y el EDA (`eda_history.png`,
`eda_annual.png`, `eda_seasonality.png`, `eda_distribution.png`, `eda_decomposition.png`). Son PNG de Matplotlib
(paleta: azul = real, naranja = predicción); `predictions.csv` tiene los mismos datos para un dashboard futuro.

**Importancia de las features** (reducción media de impureza, sesgada hacia variables con muchos cortes posibles):
`month_of_year` 0,398 · `lag_12_rel` 0,394 · `month_cos` 0,125 · `lag_1_rel` 0,026 · `volatility_12` 0,024 ·
`month_sin` 0,020 · `growth_3m_yoy` 0,012.

## 9. Por qué un MSE bajo no basta

- **Depende de la escala y está al cuadrado:** 1,98·10⁹ EUR² no dice nada a Finanzas sin compararlo; el RMSE (45 mil €,
  3,4 %) y el MAE (39,5 mil €) sí.
- **Lo dominan los meses grandes:** un error del 4 % en noviembre pesa en el MSE más del doble (×2,2) que el mismo
  error en febrero.
- **No dice la dirección:** con el mismo MSE, un modelo puede sobreestimar siempre (presupuestos inflados). Hay que mirar el
  sesgo y los errores por mes (§7: sobreestimación seguida en el segundo semestre de 2024).
- **Puede ser bajo por memorizar:** el MAE dentro de muestra (27 mil €) es menor que el de prueba (39,5 mil €). Solo cuenta
  el error sobre años que el modelo no ha visto.
- **Sin referencia no significa nada:** hay que compararlo con predicciones triviales. Aquí el modelo reduce el MSE un 53 %
  frente a la mejor de ellas.
- **Una sola métrica puede engañar:** «2023 × último crecimiento» tiene **mejor Gini** (0,921) que el modelo y **más del doble
  de error**: ordena bien los meses, pero se equivoca de nivel.
- **No mide la incertidumbre:** Finanzas necesita un rango. Por eso se reportan el intervalo y su cobertura.

## 10. Limitaciones

- **El dataset es regular por construcción** (BRIEFING §4: generado con semilla fija, patrones definidos). Un histórico real
  tendría clientes que entran y salen, cambios de precios y meses atípicos; el error real sería mayor.
- **Poca muestra:** 81 meses para entrenar y 24 para evaluar; la cobertura del intervalo y el PSI tienen mucha
  incertidumbre.
- **Solo datos consolidados:** sin desglose por mercado no hay PSI de la mezcla Los Ángeles / Zaragoza ni modelo por país.
- **Sin variables externas:** contratos, altas y bajas de clientes o campañas no están en el dataset; el modelo solo
  extrapola el pasado de la propia serie.
- **Cambios de ritmo del crecimiento:** el modelo los detecta con retraso (§7).
- **Intervalo a un paso:** el intervalo calibrado vale para el mes siguiente; para 24 meses solo hay dispersión entre
  árboles (no calibrada).
- **«K2 Score» sin definición oficial** (§7) y **discrepancia de facturación** con `CONTEXT.es.md` (§2).
- **No está en producción:** no hay reentrenamiento mensual, monitorización (PSI del ratio), integración con la API ni
  con el backoffice.

**Recomendación:** el experimento demuestra capacidad predictiva real sobre datos no vistos y justifica seguir con un
**piloto**: reentrenar cada mes con los datos cerrados, publicar la previsión del mes siguiente con su intervalo, compararla
durante unos meses con la previsión manual de Ana (Almacén) y Carlos (Carriers), y pedir datos por mercado antes de
construir el dashboard ejecutivo.

## 11. Instalación, ejecución y tests

Requisitos: [uv](https://docs.astral.sh/uv/) (`uv --version`; nunca `pip install`). En Windows PowerShell, **desde la raíz
del monorepo**, un comando por línea:

```powershell
uv sync --project data/pipelines/sales_forecast --locked
uv run --project data/pipelines/sales_forecast python scripts/train_sales_forecast.py
uv run --project data/pipelines/sales_forecast python -m pytest tests/pipelines/test_sales_forecast.py -v
```

- El script tarda ~45 s (27 combinaciones × 4 pliegues × 500 árboles), escribe en `data/eval/sales_forecast/`
  (`--output-dir` para otra carpeta) y sale con código **1** si el CSV no es el original (huella distinta) o incumple el
  BRIEFING; nunca escribe en `data/raw/`. Ejecutarlo de nuevo produce los mismos ficheros byte a byte.
- Los tests (34) no necesitan red ni base de datos. Con el entorno de `services/api` el módulo se omite (no tiene
  scikit-learn) y `tests/pipelines/test_pipeline.py` sigue funcionando como antes.
- Dependencias: `uv add --project data/pipelines/sales_forecast <paquete>`; comprobar el lock con
  `uv lock --project data/pipelines/sales_forecast --check`.
