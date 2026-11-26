# Simulador de ejecución y contabilidad

Todo el dinero y las cantidades se calculan con `Decimal` y se guardan como texto decimal exacto.

## Ciclo de vida de una orden

`creada → aceptada → (parcial) → completada | cancelada | rechazada`

Cada transición queda en `order_events`. Una IOC llenada solo en parte termina como **cancelada** con `filled_qty > 0` y el motivo «resto cancelado».

- **Identificadores persistentes:**
  - entrada: `E-<id_decisión>`;
  - salida: `X-<posición>-<n>`;
  - objetivo: `T-<posición>-<n>`;
  - liquidación: `L-<posición>-<n>`.
- **Idempotencia:** si el id ya existe, la orden no se vuelve a ejecutar.
- **Atomicidad:** orden, ejecuciones, posición, cuentas y libro mayor se escriben en **una transacción** SQLite (`BEGIN IMMEDIATE`). Una interrupción deja todo o nada.

## Supuestos de ejecución

1. **Entradas y salidas forzadas** (stop, tiempo, reversión, manual): orden límite IOC que recorre el libro **real** de MEXC, con 20 niveles obtenidos justo antes.
   - Precio límite = mejor precio ± deslizamiento máximo, redondeado al tick.
   - Se aplica comisión taker por nivel y se guarda como evidencia el libro usado.
   - Se rechaza si el libro tiene más de 5 s, si falta saldo o si no se respetan el mínimo o el paso.
2. **Objetivo:** orden límite en reposo, con comisión maker. Se considera ejecutada cuando el mejor precio contrario alcanza el límite, al precio límite. La cantidad se limita a la visible en el mejor nivel (spot).
   - **Aproximación:** se ignora la posición en la cola y las operaciones que atraviesan el nivel.
3. **Futuros:** perpetuos lineales en USDT con margen aislado.
   - Margen = nominal / apalancamiento.
   - El apalancamiento **no** amplía el presupuesto por entrada.
4. **Liquidación (aproximación):** precio estimado = entrada × (1 ∓ (1/apalancamiento − tasa de mantenimiento pública)). Se comprueba con el precio justo. No modela la escala de riesgo ni la mecánica exacta de MEXC.
5. **Funding (aproximación):** en cada `nextSettleTime` se aplica importe = −lado × contratos × tamaño de contrato × precio justo × tasa. La tasa es la última publicada antes de la liquidación.
   - Una sola vez por posición y liquidación, con clave primaria `(posición, hora)`.
6. **Reservas:** las entradas reservan nominal más costos (spot) o margen más comisión (futuros) mientras se ejecutan. La reserva se libera al terminar.

## Contabilidad

- **Cuentas `spot` y `futuros`:** el capital virtual se divide una sola vez según «fracción spot». No hay capital duplicado.
- **Compra spot:** el efectivo pasa a la posición. El resultado no realizado es valor al bid − costo − comisión de entrada, así que **comprar no aparece como pérdida** salvo por los costos.
- **Futuros:** la comisión se descuenta del efectivo; el margen queda «usado» dentro del efectivo; el resultado no realizado = lado × (precio justo − entrada) × contratos × tamaño.
- **Patrimonio** = efectivo spot + reservado + valor spot + efectivo futuros + no realizado futuros.
- **Identidad comprobada en las pruebas:** patrimonio − capital aportado = realizado + no realizado.
- **Invariantes verificados al iniciar y en el dashboard:**
  - efectivo = suma del libro mayor;
  - margen usado = suma de márgenes abiertos;
  - reservas = suma de reservas activas.
- **Datos atrasados:** un precio con más de 15 s marca la posición como ATRASADA. Se sigue valorando al último precio y se indica.
- **Curva de patrimonio:** un punto por minuto en `equity_curve`, con la sesión y el número de posiciones atrasadas.
- **Ajuste de capital:** con cuentas existentes solo se permite sin posiciones ni órdenes. Genera asientos `ajuste_capital` y nunca reinicia el historial.

## Reapertura y huecos

- Las órdenes IOC inconclusas se cancelan y las reservas se recalculan.
- Se registra el hueco: los stops locales **no** se ejecutaron mientras el proceso estuvo apagado.
- **Reconstruido** (marcado `origin='reconstruido'`):
  - órdenes límite en reposo cuyo precio se alcanzó durante el hueco, según velas de 1 min;
  - funding liquidado durante el hueco, según el historial oficial.
- **No reconstruido:** stops, salidas por tiempo y reversiones. Se evalúan en vivo al reabrir.
