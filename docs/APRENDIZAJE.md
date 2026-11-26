# Aprendizaje automático

## Cadena

1. **Recopilación:** el motor guarda velas cerradas de 1 min de los instrumentos observados en la tabla `klines`.
2. **Preparación de características** (`mexcsim/ml/features.py`). Se definieron antes de evaluar y son causales: solo usan datos hasta t. Hay una prueba que lo verifica.
   - Retornos logarítmicos a 1, 5, 15, 30 y 60 min.
   - Volatilidad a 15 y 60 min.
   - EMA9/EMA21 − 1 y EMA21/EMA60 − 1.
   - Posición en el rango de 60 min.
   - Puntuación z del volumen.
   - Hora (seno y coseno).
   - Indicador de futuros.
3. **Etiquetas:** `y = 1` si `cierre[t+15] > cierre[t]`. Solo se generan cuando las velas t…t+15 existen, están cerradas y son contiguas.
4. **Entrenamiento** en un **proceso separado** (`python -m mexcsim.ml.train`):
   - prioridad por debajo de lo normal, un hilo (`OMP/OPENBLAS/MKL_NUM_THREADS`);
   - límite de memoria (1500 MB) y de tiempo (20 min) vigilados con psutil;
   - la base de datos se abre en solo lectura.
5. **Validación:** separación cronológica global 60/20/20 con purga de 15 min en las fronteras y muestreo cada 5 min, porque los horizontes se superponen.
   - **Gaps:** las muestras cuya ventana cruza un hueco se descartan.
   - **Régimen:** la estabilidad se mide en 3 bloques temporales de la prueba.
   - **Calibración:** Platt en validación.
   - **Umbral:** se elige en validación; la prueba no se toca para decidir.
6. **Comparación:** referencia a priori, regresión logística y MLP (32, 16) con early stopping. También la política de reglas reconstruida sobre las mismas muestras, sin filtro de spread porque no hay spread histórico.
7. **Métricas de prueba:** log-loss, Brier, AUC, ECE con tabla de calibración y operaciones.
   - Expectativa **neta** de costos: 2 × comisión taker pública + 2 pb de spread, una aproximación.
   - IC 95 % por bootstrap, aciertos, drawdown de la suma de retornos, rotación por día y desglose por mercado.
8. **Controles de aceptación**, todos obligatorios:
   - operaciones ≥ mínimo configurado;
   - límite inferior del IC 95 % de la expectativa > 0;
   - log-loss menor que la referencia;
   - ECE < 0,05;
   - expectativa mayor que la de las reglas.

   Si alguno falla, el modelo queda como **candidato rechazado**, con el motivo.
9. **Publicación y selección:** manuales por defecto. Solo son automáticas si el operador activa «publicación automática» y «selección automática».
   - Artefactos versionados en `models/<versión>/` con `model.pkl`, `result.json` y huella SHA-256 comprobada al cargar.
   - Se puede volver a cualquier versión publicada o retirada.
10. **Seguimiento posterior:** con el aprendizaje activo, cada vela cerrada de un instrumento cubierto genera un pronóstico guardado **antes** de conocer su resultado, con id único. Al cumplirse el horizonte se etiqueta y se calculan log-loss y Brier en vivo.

## Estados

- **Globales:** `datos_insuficientes` → `entrenamiento_pendiente` → `entrenamiento_en_curso` → `listo`.
- **Modelo:** `candidato`, `rechazado`, `publicado`, `seleccionado`, `retirado`.

## Cobertura

Cobertura = pares (mercado, instrumento) con al menos 200 muestras de entrenamiento. Fuera de ella el modelo **no** se aplica: la decisión es «fuera de cobertura».

## Resultados potenciales y contables

Las métricas del modelo son resultados **potenciales del mercado**, sobre muestras con costos estimados. Los resultados contables de las operaciones simuladas están en Cartera e Históricos y dependen de la ejecución, la liquidez y los controles de riesgo.
