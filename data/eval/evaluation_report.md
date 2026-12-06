# Evaluación del modelo de regresión de ventas — informe técnico

Práctica de AI Engineering (4Geeks Academy), sin número de hito. Evalúa el modelo del proyecto anterior,
«Predicción de ventas» ([`data/pipelines/sales_forecast/README.md`](../pipelines/sales_forecast/README.md)), con el
BRIEFING [`CONTEXT-sales-forecasting.es.md`](../../CONTEXT-sales-forecasting.es.md) como fuente de verdad.

**Cómo leer este informe.** Cada afirmación lleva una de estas tres marcas:

- **[Resultado]**: cifra medida por [`scripts/evaluate_sales_forecast.py`](../../scripts/evaluate_sales_forecast.py).
  Todas salen de [`sales_forecast/evaluation/evaluation.json`](./sales_forecast/evaluation/evaluation.json) y de los CSV
  de esa carpeta; ninguna está escrita a mano.
- **[Interpretación]**: lo que esos resultados permiten concluir, y con qué límites.
- **[Recomendación]**: lo que se propone hacer. No se ha aplicado ningún cambio al modelo.

## 1. Resumen ejecutivo

- **[Resultado]** Con validación cruzada temporal de 5 pliegues anuales (2019–2023, solo años de entrenamiento), el
  error de validación a un mes es **MAE 35.997 ± 3.000 €** y **RMSE 43.370 ± 4.027 €** por mes (media ± desviación
  estándar muestral), un 3,4 % y un 4,1 % del ingreso mensual medio de esos años. Es un 29 % menos de error que la mejor
  predicción sin modelo y el error de entrenamiento (22.583 €) está al nivel del ruido mensual estimado (23.034 €).
- **[Interpretación]** Diagnóstico: **bien ajustado**. La brecha entre entrenamiento y validación (×1,6) no se cierra ni
  con más datos ni con más o menos complejidad, y una parte medible sale de un **sesgo que cambia de signo con el ritmo
  de crecimiento de cada año**: el modelo sobreestima los años de crecimiento lento y subestima los de crecimiento
  rápido (correlación −0,98 entre su sesgo y el crecimiento del año). Es un cambio temporal de los datos, no
  sobreajuste. A un mes el rendimiento es estable (MAPE entre 3,0 % y 4,0 % en los cinco años); a 12 meses, no.
- **[Recomendación]** Corregir la forma en que el modelo ve el **nivel y el crecimiento** (las features con menos
  capacidad explicativa), validándolo antes con un experimento definido en §10. Promoción a **staging como piloto a un
  mes vista**, en paralelo a la previsión manual, sí; a producción o como presupuesto anual, todavía no (§11).

## 2. Contexto del problema

Thomas Harry (CEO) quiere saber si se puede anticipar la facturación mensual antes de invertir en un dashboard ejecutivo
global. TrackFlow factura sobre todo por volumen de envíos de marcas de e-commerce, con picos y valles marcados por el
calendario: según el BRIEFING, noviembre y diciembre suben un 25–35 % (Black Friday y Navidad) y febrero cae un 10–15 %;
Ana (Almacén) y Carlos (Carriers) los anticipan hoy a mano. El crecimiento anual alterna entre el 3 % y el 9 %.

El proyecto anterior entrenó un Random Forest con 2016–2023 y lo probó una vez con 2024–2025. Este ticket pide demostrar
con evidencia si el modelo sufre underfitting u overfitting, si su rendimiento es estable entre periodos y qué acción
correctiva procede. **Los años de prueba (2024–2025) no se usan aquí para nada**: toda la evaluación se hace dentro de los
8 años de entrenamiento, para que la prueba siga siendo una comprobación final no contaminada.

## 3. Modelo evaluado

Es **el mismo modelo** del proyecto anterior, reconstruido sin cambios:

| Elemento | Valor |
| --- | --- |
| Algoritmo | `RandomForestRegressor` (scikit-learn), 500 árboles, `random_state=42` |
| Hiperparámetros | `max_depth=3`, `max_features=0.5`, `min_samples_leaf=1` (elegidos en el proyecto anterior con `TimeSeriesSplit` sobre 2020–2023) |
| Objetivo | `target_ratio = revenue_eur / rolling_mean_12` (el ingreso del mes dividido entre la media de los 12 meses anteriores); la predicción en euros es `ratio × rolling_mean_12` |
| Features (7) | `month_of_year`, `month_sin`, `month_cos` (calendario); `lag_1_rel`, `lag_12_rel` (lags); `volatility_12`, `growth_3m_yoy` (estadísticas rodantes) |
| Horizonte | un mes (a un paso): cada mes se predice con los ingresos reales hasta el mes anterior |
| Datos | 96 meses de entrenamiento (2016-01 a 2023-12); 81 con todas las features (2017-04 a 2023-12), porque `growth_3m_yoy` necesita 15 meses de historia |

**[Resultado] Reproducibilidad del original.** El script reentrena el modelo final con las 81 filas y comprueba que
coincide con lo que registró el proyecto anterior: mismo número de filas, MAE dentro de muestra de 27.339,22 € y las
siete importancias de las features idénticas. Si no coincidiera, el script se detiene con código 1. Además, reentrenar
el proyecto anterior en una carpeta temporal produce sus mismos ficheros byte a byte.

**[Resultado] Causalidad de las features.** Todas se calculan con `shift(k)`, k ≥ 1, **antes** de `rolling()`: la fila
del mes `t` solo usa ingresos hasta `t-1`. Se comprueba de tres formas: los tests del proyecto anterior (valor a valor y
alterando el futuro), y en cada ejecución de esta evaluación, recalculando las 81 filas con su propio mes desconocido
(`check_point_in_time_features`) y las de entrenamiento de cada pliegue con la serie cortada al final de su
entrenamiento (`check_training_features_causal`). Las columnas `shipments_processed` y `avg_revenue_per_shipment_eur` del mismo mes no
se usan: su producto es el propio ingreso.

## 4. Metodología

### 4.1 Validación cruzada temporal

`TimeSeriesSplit(n_splits=5, test_size=12, gap=0)` sobre las 81 filas de entrenamiento, envuelto en
[`cross_validation.temporal_folds`](../process/sales_forecast/cross_validation.py), que **comprueba** cada pliegue antes
de entrenar: índices cronológicos y contiguos, entrenamiento siempre anterior a la validación, sin índices compartidos
ni fuera de rango, hueco exacto y ventana que crece. Nada se baraja: no se usan `KFold` ni `ShuffleSplit`.

| Pliegue | Entrenamiento | Meses | Validación |
| ---: | --- | ---: | --- |
| 1 | 2017-04 – 2018-12 | 21 | 2019 |
| 2 | 2017-04 – 2019-12 | 33 | 2020 |
| 3 | 2017-04 – 2020-12 | 45 | 2021 |
| 4 | 2017-04 – 2021-12 | 57 | 2022 |
| 5 | 2017-04 – 2022-12 | 69 | 2023 |

Por qué así:

- **Pliegues de 12 meses**: cada uno contiene un ciclo estacional completo (un pico de noviembre–diciembre y un febrero),
  así que los errores de los pliegues son comparables. Un pliegue de 6 meses tendría o no tendría el pico.
- **Cinco pliegues, no más**: con 81 filas, un sexto pliegue anual dejaría 9 meses para entrenar el primero, menos de un
  ciclo estacional.
- **Ventana expansiva**: el modelo de producción se entrena con todo el histórico, y con tan pocos datos descartar el
  pasado deja menos picos para aprender. La curva de aprendizaje (§6) confirma que no hay ganancia en recortar.
- **Sin hueco** (`gap=0`): el horizonte es de un mes y la etiqueta de cada mes es solo su propio ingreso; no hay
  etiquetas que se solapen entre el final del entrenamiento y la validación. Que el primer mes de validación use el
  último de entrenamiento como `lag_1` es exactamente lo que ocurre en producción.

**Relación con el proyecto anterior.** Sus hiperparámetros se eligieron con los pliegues 2020–2023, que coinciden con
los pliegues 2–5 de aquí (sus MAE de validación son idénticos a los de `cv_results.csv`, lo que confirma que es el mismo
cálculo). Esos cuatro pliegues tienen, por tanto, un posible optimismo por selección. El pliegue 1 (2019) no se usó para
elegir nada. En la rejilla original el ganador y el segundo se separaban un 0,8 % (35.196 € y 35.493 €) y cinco
configuraciones quedaban a menos del 2 %, así que ese optimismo es pequeño.

### 4.2 Tratamiento de las features en los pliegues

- **Features deterministas y causales** (lags, medias y desviaciones rodantes desplazadas, calendario): se calculan una
  vez sobre los 8 años de entrenamiento. Un pliegue puede usar el historial anterior a su validación, que en producción
  ya se conoce, y nunca un mes posterior (comprobado en cada pliegue, §3).
- **Transformaciones que aprenden de los datos**: el pipeline no tiene escaladores, imputadores ni selectores de
  variables (los árboles no los necesitan y no se imputa ningún dato). Lo único que aprende es el propio bosque, y se
  ajusta en cada pliegue solo con sus filas de entrenamiento; un test comprueba que cambiar los ingresos de la
  validación no cambia el modelo ajustado.

### 4.3 Métricas

MAE y RMSE en euros, de entrenamiento (dentro de muestra, sobre las filas con las que se ajustó el pliegue) y de
validación (a un paso), por pliegue. Agregación: media y **desviación estándar muestral** (`ddof=1`) de los cinco
pliegues, porque los pliegues son una muestra de los periodos posibles. (El `cv_results.csv` del proyecto anterior usaba
la poblacional, `ddof=0`, sobre cuatro pliegues: no son directamente comparables.)

Además, por pliegue: sesgo (media de predicción − real), MAPE, peor error mensual, el escenario **recursivo** (los 12
meses predichos desde el final del entrenamiento sin ver ninguno real) y dos referencias sin modelo: «mismo mes del año
anterior» y «mismo mes del año anterior × crecimiento del nivel».

## 5. Resultados de validación cruzada

**[Resultado]** Errores por pliegue (EUR por mes):

| Fold | Periodo validación | MAE train | MAE validación | RMSE train | RMSE validación |
|---|---|---:|---:|---:|---:|
| 1 | 2019-01 – 2019-12 | 18.506 | 39.204 | 21.384 | 48.313 |
| 2 | 2020-01 – 2020-12 | 21.063 | 34.339 | 25.246 | 43.693 |
| 3 | 2021-01 – 2021-12 | 23.108 | 31.949 | 27.808 | 37.369 |
| 4 | 2022-01 – 2022-12 | 24.226 | 38.563 | 29.036 | 42.318 |
| 5 | 2023-01 – 2023-12 | 26.011 | 35.930 | 30.842 | 45.159 |

**[Resultado]** Resumen (media ± desviación estándar muestral de los 5 pliegues):

| Métrica | Entrenamiento | Validación |
| --- | ---: | ---: |
| MAE | 22.583 ± 2.901 € | **35.997 ± 3.000 €** |
| RMSE | 26.863 ± 3.677 € | **43.370 ± 4.027 €** |
| MAPE de validación | — | 3,46 ± 0,45 % |
| MAE de validación, recursivo a 12 meses | — | 46.851 ± 10.680 € |
| MAE sin modelo: mismo mes del año anterior × crecimiento | — | 51.022 ± 6.202 € |

**[Resultado]** Detalle por pliegue:

| Pliegue | Crecimiento del año (anterior) | Sesgo a un paso | Peor mes | MAE recursivo | Sesgo recursivo | MAE sin modelo (× crecimiento) |
| --- | --- | ---: | --- | ---: | ---: | ---: |
| 2019 | +9,4 % (+1,8 %) | −1,91 % | 2019-11, −8,1 % | 46.867 € | −4,15 % | 48.262 € |
| 2020 | +2,9 % (+9,4 %) | +1,46 % | 2020-02, +12,1 % | 40.464 € | +3,78 % | 52.886 € |
| 2021 | +8,0 % (+2,9 %) | −1,01 % | 2021-05, −6,2 % | 34.706 € | −2,23 % | 46.222 € |
| 2022 | +2,8 % (+8,0 %) | +1,77 % | 2022-11, −4,5 % | 49.159 € | +3,54 % | 46.675 € |
| 2023 | +10,1 % (+2,8 %) | −2,77 % | 2023-04, −7,2 % | 63.057 € | −5,25 % | 61.064 € |

Sesgo en % del ingreso medio del año validado; «> 0» = el modelo sobreestima. Predicciones mes a mes en
[`cv_predictions.csv`](./sales_forecast/evaluation/cv_predictions.csv); 14 de los 60 meses validados tienen un error
superior al 5 %.

## 6. Curva de aprendizaje

![Curva de aprendizaje temporal](./learning_curve.png)

**Cómo se construye** ([`evaluation.learning_curve`](../process/sales_forecast/evaluation.py)): para cada pliegue y cada
tamaño N de 12 a 66 meses (pasos de 6) que quepa en su historia, se entrena con los **N meses inmediatamente
anteriores** a su año de validación y se valida en ese año. Así el tamaño cambia sin acercar ni alejar la validación y
ningún entrenamiento ve meses posteriores. Cada punto es la media de los pliegues que lo pueden medir (entre paréntesis
en el eje); la banda es ±1 desviación estándar muestral cuando hay al menos dos. No se usa `learning_curve` de
scikit-learn: parte con un validador fijo y toma los **primeros** N meses, que se alejan de la validación al reducir N.

**Métrica principal: MAE**, porque es el error en euros por mes que Finanzas puede leer directamente y el criterio con
el que se eligió el modelo; el RMSE se muestra al lado (§7). Dos referencias en gris: la mejor predicción sin modelo
(51.022 €) y el **ruido mensual estimado** (23.034 €): el error que cometería quien conociera exactamente la tendencia y
la estacionalidad de 2019-01 a 2023-06 según una descomposición multiplicativa. Esta referencia es orientativa y no
causal (la tendencia centrada mira 6 meses adelante); no se usa para entrenar ni elegir nada.

**[Resultado]**

| Meses de entrenamiento | 12 | 18 | 24 | 30 | 36 | 42 | 48 | 54 | 60 | 66 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Pliegues | 5 | 5 | 4 | 4 | 3 | 3 | 2 | 2 | 1 | 1 |
| MAE entrenamiento (mil €) | 27,2 | 21,6 | 25,1 | 23,1 | 24,0 | 23,7 | 24,7 | 25,2 | 25,6 | 26,0 |
| MAE validación (mil €) | 57,2 | 44,0 | 37,5 | 34,7 | 37,8 | 38,4 | 38,5 | 37,8 | 36,9 | 37,9 |

Con la misma mezcla de años en todos los puntos (pliegues 2021–2023, de 12 a 42 meses) el patrón es el mismo: 60,2 →
44,4 → 38,3 → 34,9 → 37,8 → 38,4 mil €. No es un efecto de que cada punto mida años distintos.

**[Interpretación]** Cómo se lee una curva de aprendizaje y qué muestra esta:

- **Underfitting**: errores altos en entrenamiento y en validación, curvas próximas que convergen en un nivel alto.
  Aquí no: el error de validación queda un 29 % por debajo de la referencia sin modelo y el de entrenamiento está a la
  altura del ruido mensual, es decir, el modelo recoge la parte regular de la serie.
- **Overfitting**: error de entrenamiento muy bajo y de validación muy superior, con una brecha persistente. Aquí hay
  brecha persistente (entre 11 y 15 mil € a partir de 30 meses), pero el error de entrenamiento **no** baja del ruido
  mensual: el modelo no memoriza el ruido, porque árboles de profundidad 3 no tienen capacidad para ello.
- **Buen ajuste**: errores bajos, curvas próximas y validación estable. La validación se estabiliza a partir de unos
  24–30 meses (entre 34,7 y 38,5 mil €) y más historia ya no la mejora: el modelo ha aprendido lo que la serie permite
  con estas features. Por debajo de 24 meses es claramente peor y muy variable (57,2 ± 10,6 mil € con 12 meses).

La brecha que queda no se explica por la cantidad de datos (la curva es plana) ni por la complejidad (§8); su origen se
analiza en §8 y §9.

## 7. Comparación de métricas

- **MAE** = media de |real − predicción|: el error típico de un mes, en euros, con el mismo peso para todos los meses.
- **RMSE** = raíz de la media de los errores al cuadrado: pesa más los meses con error grande. Siempre RMSE ≥ MAE.

**[Resultado]** El cociente RMSE/MAE de validación es 1,20 de media (entre 1,10 y 1,27 por pliegue) y 1,16–1,20 en
entrenamiento. Para errores aproximadamente normales sin colas pesadas ronda 1,25: no hay meses catastróficos que
dominen el error. El peor mes de cada pliegue se equivoca entre un 4,5 % y un 12,1 % (febrero de 2020, sobreestimado).
Noviembre y diciembre representan el 16,7 % del error cuadrático, lo mismo que su peso en meses (10 de 60).

**[Interpretación]** **El MAE refleja mejor el coste empresarial.** El BRIEFING no define un coste asimétrico ni
cuadrático de equivocarse: un error de previsión se traduce en capacidad de almacén y de transportistas, o en
presupuesto, que sobra o falta en proporción a la desviación. El MAE responde a «¿cuántos euros me equivoco al mes?». El
RMSE se vigila como alarma: si se separara del MAE, habría meses con errores grandes (por ejemplo, un pico mal
previsto) que el MAE esconde en la media. **Dirección del error:** infraestimar un pico deja corta la capacidad de
Black Friday y Navidad; sobreestimar infla costes y presupuesto. El BRIEFING no dice cuál cuesta más, así que no se
pondera ninguna, pero se informa del sesgo: el modelo **subestimó 9 de los 10 meses de noviembre–diciembre** validados
(−2,36 % de media) (§9).

## 8. Diagnóstico

**Clasificación: bien ajustado.**

**[Resultado] Evidencia:**

1. **Error de entrenamiento al nivel del ruido**: 22.583 € de media frente a 23.034 € de ruido mensual estimado. Ni
   memoriza el ruido (overfitting lo dejaría muy por debajo) ni deja sin explicar la parte regular (underfitting lo
   dejaría muy por encima).
2. **Validación cerca del suelo alcanzable y mejor que las alternativas**: 35.997 ± 3.000 € (3,4 % del ingreso), un 29 %
   menos que la mejor referencia sin modelo (17–41 % menos en cada pliegue).
3. **La brecha no responde a la complejidad**, según la rejilla del proyecto anterior (`cv_results.csv`, pliegues
   2020–2023): regularizar más empeora (hojas de 3 meses: 37,9–41,6 mil €; de 5: 42,8–48,2 mil €, hasta un 37 % peor
   que el ganador) y dar más capacidad no mejora (sin límite de profundidad: 35.542 € frente a 35.196 €). Si hubiera
   sobreajuste, regularizar ayudaría.
4. **La brecha no responde a la cantidad de datos**: la curva de validación es plana a partir de 24–30 meses.
5. **La brecha tiene un componente sistemático**: el sesgo de cada año tiene signo contrario al cambio del ritmo de
   crecimiento en los 5 pliegues (correlación −0,979 con el crecimiento del año validado y −0,946 con su cambio
   respecto al anterior). El sesgo explica el 22,5 % del error cuadrático de validación (el 54 % en 2023), y quitar a
   cada año su error medio bajaría el MAE de 35.997 € a 31.674 € (−12 %; cálculo de diagnóstico, ese error medio no se
   conoce de antemano).

**[Interpretación]** La diferencia entre entrenamiento y validación no es sobreajuste: es el efecto de un **cambio de
régimen** de los datos. El BRIEFING fija un crecimiento que alterna cada año entre el 3 % y el 9 %, y el modelo predice
cada año con un nivel (`rolling_mean_12`, la media de los 12 meses anteriores) y unas features de crecimiento que
describen el **año anterior**. Cuando el ritmo cambia, el modelo llega tarde: sobreestima los años lentos (2020, 2022) y
subestima los rápidos (2019, 2021, 2023). En 2023 el sesgo persiste los cuatro trimestres (−3,1 %, −3,3 %, −3,4 %,
−1,5 %) aunque a mitad de año `growth_3m_yoy` ya refleja el crecimiento alto: el modelo apenas usa esa feature
(importancia 0,012, la más baja de las siete). Con árboles de profundidad 3, los cortes se los llevan la estacionalidad
(±25–35 %) y la memoria del mismo mes (`month_of_year` y `lag_12_rel` suman el 79 % de la importancia), mientras que el
crecimiento mueve poco el ratio objetivo: como `rolling_mean_12` está centrada 6,5 meses atrás, entre un año al 3 % y uno
al 9 % el ratio esperado solo cambia unos 3 puntos (1,03^(6,5/12) ≈ 1,016 frente a 1,09^(6,5/12) ≈ 1,048). Esto último es una **hipótesis** coherente con los datos,
no una causa demostrada: §10 propone cómo confirmarla.

## 9. Estabilidad y riesgos

**[Resultado]**

- **Dispersión entre pliegues (a un mes):** MAE entre 31.949 € y 39.204 € (coeficiente de variación del 8,3 %), MAPE
  entre el 3,0 % y el 4,0 %. Ningún año se sale de una desviación estándar y media de la media.
- **Pliegue más difícil:** 2019 (MAE 39.204 €, 4,03 %), el de menor entrenamiento (21 meses) y el único que no
  intervino en la elección de hiperparámetros; está a 1,07 desviaciones de la media.
- **Sensibilidad al tamaño del entrenamiento:** con menos de 24 meses el error sube y se vuelve inestable (57,2 ± 10,6
  mil € con 12 meses); desde 30 meses, estable.
- **Horizonte:** a 12 meses (recursivo) el error es mayor y mucho menos estable: 46.851 ± 10.680 €, entre 34.706 € y
  63.057 €, con sesgos del −5,25 % al +3,78 %; en 2022 y 2023, peor que la referencia sin modelo.
- **Picos:** 9 de 10 meses de noviembre–diciembre subestimados (−2,36 % de media), aunque su MAE (32.535 €) es menor que
  el del resto de meses (36.690 €). Con 10 meses es una señal a vigilar, no una conclusión firme.

**[Interpretación]** El rendimiento **es estable a un mes vista** con al menos 2–3 años de historia, mientras el negocio
siga el patrón del histórico. **No es estable** como previsión a un año: el error se acumula y el signo del sesgo
depende de si el ritmo de crecimiento cambia.

**Riesgos y limitaciones:**

- **Cambios estructurales:** el modelo solo ve la propia serie; una expansión o contracción de un país, la entrada o
  salida de un cliente grande o un cambio de precios aparecerían como un cambio de régimen como los de §8, pero sin
  patrón conocido. Sin datos por mercado (solo hay filas `consolidated`) no se puede medir la mezcla Los Ángeles /
  Zaragoza.
- **Pocos datos:** 5 pliegues de 12 meses; la desviación estándar de 5 valores es en sí misma imprecisa.
- **Dataset sintético y regular** (BRIEFING §4, semilla fija): un histórico real tendría más ruido y atípicos.
- **Optimismo por selección** en los pliegues 2020–2023 (§4.1), pequeño según la rejilla original.
- El ruido mensual estimado es una referencia orientativa y no causal.

## 10. Acción correctiva

**[Recomendación] Revisar cómo el modelo representa el nivel y el crecimiento**, que son las features con menos
capacidad explicativa (`growth_3m_yoy` 0,012, `lag_1_rel` 0,026) y justo las que deberían avisar de un cambio de ritmo.

Propuesta concreta, determinista y causal (sin parámetros aprendidos): proyectar el nivel al mes que se predice con el
crecimiento reciente observado,

    level_adj[t] = rolling_mean_12[t] × (1 + growth_3m_yoy[t]) ^ (6,5 / 12)

(la media de los 12 meses anteriores está centrada 6,5 meses atrás) y entrenar con `revenue / level_adj` como objetivo,
de modo que el ritmo de crecimiento ya observado deje de ser algo que los árboles tengan que aprender con pocos cortes.

**Experimento de confirmación** (antes de cambiar nada en el modelo):

1. Misma validación de este informe (5 pliegues anuales 2019–2023, ventana expansiva, solo 2016–2023), mismos
   hiperparámetros y semilla; única diferencia, el nivel.
2. Criterio de aceptación fijado de antemano: el MAE medio de validación baja más de una desviación estándar (3.000 €),
   el |sesgo| baja en al menos 4 de los 5 pliegues y el error de entrenamiento no cae por debajo del ruido estimado.
3. Solo si se cumple, una única comprobación final con 2024–2025; nunca usar esos años para elegir.

Si no se cumple, la hipótesis de §8 queda descartada y el siguiente experimento sería medir el sesgo con más
profundidad de árbol (`max_depth=5` y sin límite) para separar «falta información» de «falta resolución». Cambiar el
objetivo o los hiperparámetros del modelo original requiere autorización y no se ha hecho.

**Alternativas descartadas:**

| Alternativa | Por qué no |
| --- | --- |
| Regularizar o reducir la profundidad | No hay sobreajuste: el error de entrenamiento está en el ruido y regularizar más empeoró la validación hasta un 37 % (§8) |
| Más complejidad (árboles más profundos) | Sin límite de profundidad la validación no mejora (35.542 € frente a 35.196 €) |
| Más histórico | La curva de validación es plana desde 24–30 meses |
| Ventana deslizante más corta | Las ventanas de 12–18 meses son claramente peores (57,2 y 44,0 mil €) y descartar años antiguos no mejora nada |
| Eliminar features con fuga | No se ha encontrado ninguna (tres comprobaciones, §3) |
| Solo reentrenar ante cambios de distribución | Cada pliegue ya se reentrena con todo lo anterior y el sesgo de régimen persiste; reentrenar cada mes es necesario en producción, pero no lo corrige |
| Recortar el horizonte | No corrige el modelo, pero sí es una **condición de uso**: a 12 meses el error es inestable (§9), así que el modelo se usa a un mes vista |

## 11. Conclusión sobre staging

**[Interpretación]** La evidencia **respalda promover el modelo a staging como piloto**, con condiciones; **no**
respalda declararlo apto para producción.

- A favor: errores bajos y estables a un mes (MAE 36,0 ± 3,0 mil €, 3,0–4,0 %), mejor que las alternativas sin modelo en
  los cinco años, sin fuga comprobada y reproducible byte a byte. La prueba final del proyecto anterior (2024–2025, MAE
  39.491 € a un paso) queda dentro de lo que anticipa esta validación (a 1,2 desviaciones de la media).
- En contra de producción: sesgo sistemático ligado al ritmo de crecimiento, horizonte de 12 meses inestable, dataset
  sintético sin datos por mercado, «K2 Score» del BRIEFING aún sin definición confirmada y ninguna monitorización en
  marcha.

**[Recomendación] Condiciones del piloto:** previsión solo del mes siguiente, reentrenamiento mensual con el mes
cerrado, publicación junto a la previsión manual de Ana y Carlos durante varios meses, y seguimiento del sesgo
acumulado y del cociente RMSE/MAE como alarmas. Ejecutar antes el experimento de §10.

## 12. Reproducibilidad

Desde la raíz del monorepo, en Windows PowerShell, un comando por línea:

```powershell
uv sync --project data/pipelines/sales_forecast --locked
uv run --project data/pipelines/sales_forecast python scripts/evaluate_sales_forecast.py
uv run --project data/pipelines/sales_forecast python -m pytest tests/pipelines/test_sales_forecast_evaluation.py -v
```

- **Dependencias:** las del entorno uv del proyecto anterior (`data/pipelines/sales_forecast/pyproject.toml`: pandas,
  numpy, scikit-learn, scipy, statsmodels, matplotlib; pytest en `dev`). **No se ha añadido ninguna**.
- **Tiempo:** unos 20 s. Determinista: dos ejecuciones producen los mismos ficheros byte a byte. Sale con código 1 si el
  CSV no es el original o si el modelo reconstruido no coincide con el del proyecto anterior; nunca escribe en `data/raw/`.
- **Ficheros generados:**

| Fichero | Contenido |
| --- | --- |
| [`learning_curve.png`](./learning_curve.png) | Curva de aprendizaje (MAE y RMSE) |
| [`sales_forecast/evaluation/evaluation.json`](./sales_forecast/evaluation/evaluation.json) | Todas las cifras de este informe |
| [`sales_forecast/evaluation/cv_folds.csv`](./sales_forecast/evaluation/cv_folds.csv) | Una fila por pliegue |
| [`sales_forecast/evaluation/cv_predictions.csv`](./sales_forecast/evaluation/cv_predictions.csv) | Real, predicción a un paso y recursiva de los 60 meses validados |
| [`sales_forecast/evaluation/learning_curve_points.csv`](./sales_forecast/evaluation/learning_curve_points.csv) · [`learning_curve_summary.csv`](./sales_forecast/evaluation/learning_curve_summary.csv) | Puntos de la curva por pliegue y su agregado (tabla de la figura) |

- **Código:** [`data/process/sales_forecast/cross_validation.py`](../process/sales_forecast/cross_validation.py)
  (pliegues y sus invariantes), [`data/process/sales_forecast/evaluation.py`](../process/sales_forecast/evaluation.py)
  (errores, agregación, curva y comprobaciones de fuga) y
  [`scripts/evaluate_sales_forecast.py`](../../scripts/evaluate_sales_forecast.py) (orquestación, figura e informe JSON).
  Reutiliza sin cambios la carga, el split, las features y la predicción recursiva del proyecto anterior.
- **Tests:** [`tests/pipelines/test_sales_forecast_evaluation.py`](../../tests/pipelines/test_sales_forecast_evaluation.py),
  31 tests: orden cronológico de los pliegues (los cinco casos del ticket), invariantes que `check_folds` rechaza,
  ventanas insuficientes y fechas inválidas, fuga en lags y rodantes, independencia del modelo respecto a la
  validación, MAE, RMSE, media ± desviación, curva de aprendizaje y reconstrucción exacta del modelo original.
- **Limitaciones conocidas:** las de §9; la curva tiene un solo pliegue en 60 y 66 meses; el error de entrenamiento es
  dentro de muestra (en un bosque es algo optimista).
