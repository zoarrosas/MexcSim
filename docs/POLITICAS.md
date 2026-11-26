# Políticas de decisión

La decisión la genera **una sola función** del motor (`Engine.evaluate` en `mexcsim/engine.py`), con las reglas de `mexcsim/strategy.py`. Esa misma decisión:

- se guarda en la tabla `decisions` con instrumento, mercado, hora, política o modelo, datos usados, parámetros y motivos;
- genera la orden simulada, o no la genera;
- es la que muestra la interfaz. El dashboard no recalcula nada.

El identificador de cada decisión es determinista: `hash(mercado, símbolo, política, vela, tipo)`. Así, una misma vela nunca se decide ni se ejecuta dos veces, aunque haya reintentos o reinicios.

## Frecuencia

- **Entradas y salida por reversión:** se evalúan al cerrar cada vela de 1 minuto de un instrumento observado.
- **Stop y tiempo:** se revisan cada segundo contra el precio ejecutable (bid en largos, ask en cortos).
- **Objetivo:** es una orden límite en reposo que se comprueba cada segundo.

## `reglas_tendencia_v1`

Usa velas **cerradas** de 1 minuto.

| Parámetro | Valor |
|---|---|
| EMA rápida / lenta | 9 / 21 |
| Ventana de retorno | 15 velas, umbral `RET_MIN = 0,2 %` |
| Volatilidad | Desviación estándar de los retornos logarítmicos de 30 velas, entre 0,03 % y 2 % |
| Spread máximo | 15 pb |
| Calentamiento | 60 velas contiguas, sin huecos |

- **Entrada larga:** `EMA9 > EMA21`, `cierre > EMA9`, `ret15 ≥ +0,2 %`, volatilidad dentro del rango y spread ≤ 15 pb.
- **Entrada corta** (solo futuros, si «Permitir cortos» está activo): `EMA9 < EMA21`, `cierre < EMA9`, `ret15 ≤ −0,2 %` y los mismos filtros.
- **Esperar:** no hay señal, falta calentamiento, hay un hueco o un filtro no se cumple. Se registra el motivo.
- **Bloqueada:** hay señal, pero un control de riesgo la impide. Se registran la señal original y cada bloqueo.
- **Mantener:** hay posición abierta y no se cumple ninguna salida.

**Salidas**, en orden de prioridad:

1. **Stop:** el precio ejecutable cruza el stop. Stop = entrada × (1 ∓ stop %).
2. **Objetivo:** el mejor precio contrario alcanza la orden límite en reposo. Objetivo = entrada × (1 ± objetivo %).
3. **Tiempo:** se alcanza el tiempo máximo de permanencia.
4. **Reversión:** en un largo, `EMA9 < EMA21`; en un corto, `EMA9 > EMA21`. Se evalúa al cerrar la vela.
5. **Liquidación aproximada** (futuros): el precio justo cruza el precio de liquidación estimado.

Si una salida se ejecuta solo en parte o no hay libro disponible, la posición queda con `exit_pending` y se reintenta cada 5 s.

## `modelo`

- **Largo** si `P(sube) ≥ umbral`.
- **Corto** si `P(sube) ≤ 1 − umbral`, solo en futuros y con cortos permitidos.

Mantiene los filtros de calentamiento y spread. Solo actúa sobre instrumentos dentro de la **cobertura** del modelo seleccionado; fuera de ella la decisión es «esperar» con el motivo indicado.

## `hibrida`

Necesita la señal de reglas **y** la confirmación del modelo en la misma dirección.

## Controles de riesgo antes de abrir

Están en `mexcsim/risk.py`:

- entradas permitidas;
- datos frescos;
- mercado habilitado;
- permiso para cortos;
- máximo global de posiciones;
- una sola posición por instrumento;
- ninguna entrada pendiente;
- enfriamiento;
- exposición por instrumento;
- exposición por subyacente, sumando spot y futuros;
- límite de pérdida diaria;
- saldo disponible (incluye reservas y margen);
- presupuesto: nominal × (1 + deslizamiento) × (1 + comisión) ≤ presupuesto;
- apalancamiento máximo del contrato;
- mínimo y paso del instrumento.
