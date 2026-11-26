# Integración con MEXC (solo lectura)

**Fecha de revisión:** 2026-11-26.
**Fuentes:**
- Documentación oficial: https://mexcdevelop.github.io/apidocs/spot_v3_en/ y https://mexcdevelop.github.io/apidocs/contract_v1_en/. El último changelog visible es Spot 2025-02-24 y Contratos 2025-04-09.
- Verificación directa contra las respuestas reales de la API ese mismo día (script de sondeo durante el desarrollo).

El sistema usa **solo endpoints públicos**. No hay claves API, firmas ni endpoints de órdenes en el código.

## Spot v3 (`https://api.mexc.com`)

| Uso | Endpoint | Notas verificadas |
|---|---|---|
| Hora del servidor | `GET /api/v3/time` | Sirve para medir la diferencia de reloj. Ese día el reloj local iba unos 6,6–7 s adelantado. |
| Catálogo y reglas | `GET /api/v3/exchangeInfo` (peso 10) | Devolvió 1667 símbolos. `status` llegó como `"1"`; la documentación también muestra `"ENABLED"` y se aceptan ambos. Se usan `isSpotTradingAllowed`, `tradeSideType`, `orderTypes`, `baseSizePrecision` (paso de cantidad, por interpretación), `quotePrecision` (tick), `quoteAmountPrecisionMarket` (nominal mínimo de mercado), `maxQuoteAmountMarket`, `takerCommission` y `makerCommission`. Por ejemplo, BTCUSDT tenía taker 0.0005 y maker 0. |
| Mejor compra/venta | `GET /api/v3/ticker/bookTicker` (sin símbolo = todos) | Consulta masiva cada 3 s. No trae hora de mercado. |
| Volumen 24 h | `GET /api/v3/ticker/24hr` (todos, peso 40) | Cada 60 s. Se usan `quoteVolume` y `closeTime`. |
| Profundidad | `GET /api/v3/depth?limit=20` | Antes de cada ejecución simulada y en el muestreo rotativo de liquidez. |
| Velas | `GET /api/v3/klines` | Intervalos aceptados **`1m, 5m, 15m, 30m, 60m, 4h, 1d`**. `1h` y `Min1` devuelven error -1121. Columnas: open_time, o, h, l, c, vol, close_time, quote_vol. Máximo 1000 velas. |

- **Límites:** 500 consultas por endpoint cada 10 s por IP. Los códigos 429/418 traen `Retry-After`; 403 es un límite del WAF. El cliente se limita a 8 consultas/s por defecto, respeta `Retry-After` y aplica espera progresiva.
- **WebSocket spot:** desde 2025 sus flujos son **Protocol Buffers**. No se usa, para no añadir protobuf y código generado: los precios spot se obtienen con la consulta masiva REST, que cuesta 1 consulta cada 3 s para todos los símbolos.

## Futuros (contratos perpetuos) v1 (`https://contract.mexc.com`)

| Uso | Endpoint | Notas verificadas |
|---|---|---|
| Ping/hora | `GET /api/v1/contract/ping` | `data` = hora en ms. |
| Catálogo y reglas | `GET /api/v1/contract/detail` (1 vez/5 s) | Devolvió 1180 contratos. Se usan `state` (0 = habilitado), `apiAllowed`, `isHidden`, `futureType`, `contractSize`, `priceUnit`, `volUnit`, `minVol`, `maxVol`, `minLeverage`, `maxLeverage`, `takerFeeRate`, `makerFeeRate`, `maintenanceMarginRate` e `initialMarginRate`. |
| Tickers | `GET /api/v1/contract/ticker` (todos) | `bid1`, `ask1`, `fairPrice`, `indexPrice`, `fundingRate`, `amount24` y `timestamp`. Cada 3 s. |
| Profundidad | `GET /api/v1/contract/depth/{symbol}?limit=20` | Niveles `[precio, contratos, órdenes]`. |
| Velas | `GET /api/v1/contract/kline/{symbol}?interval=Min1&start=s` | Formato por columnas. `start`/`end` en **segundos**. Máximo 2000 velas. La última vela está abierta y se descarta. |
| Funding | `GET /api/v1/contract/funding_rate/{symbol}` | `fundingRate`, `nextSettleTime` (ms) y `collectCycle` (h). |
| Historial de funding | `GET /api/v1/contract/funding_rate/history` | `data.resultList[]` con `fundingRate` y `settleTime`. Sirve para reconstruir el funding de los huecos. |
| WebSocket | `wss://contract.mexc.com/edge`, `sub.tickers` | Comprobado: `push.tickers` trae `fairPrice`, `indexPrice` y `lastPrice`, pero **no** `bid1`/`ask1` ni `fundingRate`. Por eso se usa solo para el precio justo (valoración y liquidación aproximada) y los precios ejecutables siguen llegando por REST. Ping `{"method":"ping"}` cada 15 s; la documentación pide uno por minuto como mínimo. |

- **Límites:** 20 consultas cada 2 s por endpoint público. El código 510 en el cuerpo significa exceso de frecuencia. El cliente se limita a 6 consultas/s.

## Comisiones

Se usan las comisiones **públicas** de cada instrumento: spot desde `exchangeInfo` y futuros desde `contract/detail`. Las comisiones reales de una cuenta pueden variar según su nivel y no se consultan, porque harían falta credenciales.

## Cómo volver a verificar

`python -m pytest -m live tests/test_live.py` consulta los endpoints actuales y comprueba formatos e intervalos (ver docs/PRUEBAS.md).
