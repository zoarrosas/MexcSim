# Pruebas y evidencia (2026-11-26)

## Automáticas con fixtures (sin red)

Comando: `python -m pytest -q`. Resultado: **37 aprobadas**. Todos los datos son artificiales y se escriben en carpetas temporales de pytest, separadas del uso habitual.

| Archivo | Qué verifica |
|---|---|
| `test_simulator.py` | Cuentas que no se reinician; comprar no cuenta como pérdida; identidad patrimonio − aportado = realizado + no realizado; ejecución parcial recorriendo el libro con el resto cancelado y la secuencia de estados; idempotencia por id de orden; rechazos por saldo y libro desactualizado; resultado de ida y vuelta en spot; margen y apalancamiento en futuros; corto con funding aplicado una sola vez y liquidación aproximada; orden objetivo en reposo con ejecución parcial y luego completa; conciliación de órdenes inconclusas; ajuste de capital solo sin posiciones; dimensionamiento con costos (el apalancamiento no amplía la exposición); bloqueos de riesgo. |
| `test_engine.py` | Eventos del catálogo (nuevo, cambio y retiro); detección de huecos y duplicados en velas; universo con descartes explicados; decisión, entrada y orden objetivo; sin duplicar tras reinicio; pausa de entradas con stop gestionado y orden objetivo cancelada; desconexión durante una salida, que queda pendiente y se reintenta; controles que exigen parámetros guardados; reapertura que restaura estados según «al reabrir» y registra la sesión interrumpida y el hueco. |
| `test_ml.py` | Etiquetas solo con el horizonte transcurrido y sin huecos; características causales; separación cronológica purgada; entrenamiento completo con métricas, referencias y artefacto con huella; gestor en subproceso; no se puede seleccionar un rechazado; publicación y selección; pronóstico sin duplicados; red con activaciones; aplicación solo dentro de la cobertura. |
| `test_api.py` | Autenticación obligatoria, clave incorrecta, protección CSRF y del encabezado Host; nonce de un solo uso; validación de parámetros; controles y transiciones; la decisión de la interfaz (`/api/universe`) es la misma registrada en `decisions` y la que generó la orden; cierre manual. |
| `test_mexc_client.py` | El limitador de consultas reparte la carga y no se bloquea con consultas pesadas (regresión encontrada en vivo). |

## Con datos públicos actuales de MEXC

- **`python -m pytest -m live tests/test_live.py`: 4 aprobadas.** Catálogos y reglas, precios, profundidad, reloj, velas cerradas y contiguas en ambos mercados, intervalo de 1 h y funding con su historial.
- **Instancia de verificación** en una carpeta de datos aparte (no la del usuario), puerto 8766, durante unos 15 minutos:
  - 1667 instrumentos spot y 1180 futuros descubiertos; 40 y 41 observados; el resto descartado con motivo.
  - 82 003 velas de 1 min sin huecos; WebSocket de futuros conectado sin reconexiones.
  - Diferencia de reloj medida: unos −6,6 s (reloj local adelantado), compensada.
  - Decisiones: 9 entradas ejecutadas con IOC completada; 22 señales no ejecutadas durante la pausa de entradas; 67 bloqueos (máximo global de posiciones); 2 salidas por reversión y 1 por stop.
  - Invariantes contables correctos.
  - Pausa de entradas → apagar (rechazado mientras había operaciones activas) → apagado ordenado → hueco de 1,2 min → reapertura con estados restaurados → stop ejecutado en vivo tras reabrir.
  - Segunda instancia sobre la misma carpeta: rechazada con código 3.
  - Entrenamiento real en subproceso (unos 1 min, 15 125 muestras, 81 instrumentos): el candidato MLP fue **rechazado** por los controles (IC de expectativa, log-loss frente a la referencia a priori, ECE, comparación con reglas). Es el resultado esperable con menos de un día de datos.
- **Revisión visual del dashboard:** Mercado (pasos, contadores, terminal con velas, niveles E/S/O/P y marcas, universo filtrable), Cartera (KPI, cuentas, curva, posiciones), Modelo (evaluación detallada y controles), Cerebro (nube decorativa con la red real y activaciones de un instrumento), Actividad y Estado.

## Fallos encontrados y corregidos durante la verificación

1. El limitador se bloqueaba para siempre con consultas de peso mayor que su capacidad, como `exchangeInfo`. Corregido y cubierto por una prueba de regresión.
2. El universo se calculaba antes de recibir el volumen de 24 h de spot, así que todo spot quedaba descartado. Ahora espera a tener los datos de ambos mercados.
3. Márgenes con 28 decimales. Ahora se cuantizan a 1e-8 al abrir, con liberación exacta en el cierre total.
4. El texto de descarte «estado 1» era ambiguo. Ahora se explica la causa real, por ejemplo `isSpotTradingAllowed=false`.
5. El estado «Modelos disponibles» aparecía aunque solo hubiera modelos rechazados. Ahora el estado es específico.
