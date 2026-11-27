# MexcSim

**Sistema de análisis de mercados, aprendizaje automático y trading simulado con datos públicos reales de MEXC** (spot y futuros perpetuos).

![Versión](https://img.shields.io/badge/versi%C3%B3n-1.2.0-blue) ![Python](https://img.shields.io/badge/Python-3.12.10-3776AB) ![Pruebas](https://img.shields.io/badge/pruebas-37%20fixtures%20%2B%204%20en%20vivo-success) ![Modo](https://img.shields.io/badge/modo-SIMULADO-orange)

**Autoría:** Laura Zoar Rosas Favila · **Materia:** Fundamentos de Base de Datos · noviembre de 2026

> **Nunca opera con dinero real.** Solo usa endpoints **públicos** de lectura de MEXC. No hay claves API, firmas ni endpoints de órdenes en el código. Saldos, órdenes y ejecuciones pertenecen al simulador local.

---

## Índice

1. [Resumen ejecutivo](#1-resumen-ejecutivo)
2. [Versiones y avances](#2-versiones-y-avances) · [2.1 Autoevaluación con la rúbrica](#21-autoevaluación-con-la-rúbrica-del-curso)
3. [Evidencia: datos reales, operaciones y PnL](#3-evidencia-datos-reales-operaciones-y-pnl)
4. [Funcionalidades](#4-funcionalidades)
5. [Arquitectura](#5-arquitectura) · [5.1 Flujos REST y WebSocket](#51-separación-frontend--backendgateway--broker-con-flujos-rest-y-websocket)
6. [Instalación y arranque](#6-instalación-y-arranque) · [6.1 Acceso en la nube (link de solo lectura)](#61-acceso-en-la-nube-link-de-solo-lectura)
7. [Uso del dashboard](#7-uso-del-dashboard)
8. [Políticas de decisión y riesgo](#8-políticas-de-decisión-y-riesgo)
9. [Simulador y contabilidad](#9-simulador-y-contabilidad)
10. [Aprendizaje automático](#10-aprendizaje-automático)
11. [Integración con MEXC](#11-integración-con-mexc)
12. [API del dashboard](#12-api-del-dashboard)
13. [Configuración](#13-configuración)
14. [Pruebas](#14-pruebas)
15. [Seguridad](#15-seguridad)
16. [Respaldo y recuperación](#16-respaldo-y-recuperación)
17. [Estructura del repositorio](#17-estructura-del-repositorio)
18. [Tecnologías y versiones](#18-tecnologías-y-versiones)
19. [Limitaciones conocidas](#19-limitaciones-conocidas)
20. [Hoja de ruta](#20-hoja-de-ruta)
21. [Solución de problemas](#21-solución-de-problemas)

---

## 1. Resumen ejecutivo

MexcSim observa en tiempo real cientos de instrumentos de MEXC, decide cuándo entraría o saldría de cada uno con reglas explicables o con un modelo de aprendizaje automático, y **simula** esas operaciones contra el libro de órdenes real, con comisiones, deslizamiento, ejecuciones parciales, margen y funding. Todo se controla desde un dashboard web local en español.

| | |
|---|---|
| **Problema** | Probar estrategias de trading sin arriesgar dinero y con resultados creíbles: datos reales, costos reales y decisiones trazables. |
| **Solución** | Un motor local que usa datos públicos reales, registra cada decisión con sus motivos y simula la ejecución con contabilidad exacta. |
| **Diferenciadores** | Ejecución contra el libro real; contabilidad decimal con invariantes verificados; decisiones idénticas en interfaz y motor; ML con validación cronológica y controles de aceptación; recuperación tras reinicios sin duplicar operaciones. |
| **Estado** | Versión **1.3.0**, operativa y verificada con datos reales de MEXC (ver [sección 3](#3-evidencia-datos-reales-operaciones-y-pnl)). |
| **Presentación** | Presentación ejecutiva de 14 diapositivas entregada junto con este repositorio. |

## 2. Versiones y avances

| Versión | Fecha | Commit | Avance |
|---|---|---|---|
| **0.1.0** | 2026-11-26 | `cfc7632` | Núcleo: cliente MEXC de solo lectura, almacenamiento, motor, políticas, riesgo, simulador, contabilidad, cadena de ML y 26 pruebas. |
| **0.2.0** | 2026-11-26 | `4494fe7` | Dashboard web (7 vistas), terminal de velas, cerebro 3D y lanzador de Windows. |
| **1.0.0** | 2026-11-26 | `b13bf8f` | Verificación con datos reales de MEXC: 5 fallos encontrados y corregidos, pruebas de API y en vivo, documentación técnica. |
| **1.0.1** | 2026-11-26 | `f15aa5b` | Lanzador con mensajes accionables. |
| **1.1.0** | 2026-11-26 | `17507b8` | Exportación de evidencia (operaciones y PnL), README completo, CHANGELOG, presentación ejecutiva. |
| **1.1.1** | 2026-11-26 | `c402dde` | Clave de acceso propia, listado de activos desde PowerShell, mensajes claros en formularios, evidencia del bot del operador. |
| **1.2.0** | 2026-11-26 | etiqueta `v1.2.0` | Alineación con la rúbrica: indicadores EMA en la gráfica, estados de carga y error, diagrama de flujos REST/WebSocket, autoevaluación por criterio. |
| **1.3.0** | 2026-11-27 | etiqueta `v1.3.0` | Acceso en la nube (Render) con link de solo lectura para invitados, arranque desatendido con los parámetros de la demostración. |

El detalle de cada versión está en [CHANGELOG.md](CHANGELOG.md). Cada versión tiene su etiqueta Git:

```powershell
git tag -n
git checkout v1.0.0
```

### Avance respecto a los requisitos

| Requisito | Estado |
|---|---|
| Datos reales de MEXC (spot y futuros) | ✅ Catálogos, precios, profundidad, velas, precio justo y funding |
| Descubrimiento amplio de instrumentos | ✅ 1667 spot + 1180 futuros descubiertos; universo configurable |
| Políticas de decisión explicables | ✅ Reglas, modelo e híbrida, con motivos registrados |
| Simulación de ejecución realista | ✅ Libro real, parciales, órdenes en reposo, funding, liquidación aproximada |
| Riesgo configurable | ✅ 13 parámetros elegidos por el operador |
| Contabilidad exacta | ✅ Decimal, libro mayor, invariantes verificados |
| Operaciones y PnL | ✅ Demostración (22 operaciones) y bot del operador (46 operaciones): ver [evidencia](#3-evidencia-datos-reales-operaciones-y-pnl) |
| Aprendizaje automático verificable | ✅ Cadena completa; los candidatos se aceptan o rechazan con controles explícitos |
| Dashboard integrado | ✅ 7 vistas en español |
| Arranque, pausa y recuperación | ✅ Lanzador, cierre ordenado, conciliación y huecos registrados |
| Seguridad | ✅ Solo lectura, autenticación local, CSRF, CSP |
| Pruebas | ✅ 37 con fixtures + 4 con datos en vivo |

### 2.1 Autoevaluación con la rúbrica del curso

La rúbrica («Proyecto de App de Trading con IA», 26/11/2026) evalúa 5 criterios en 4 niveles. Como indica el profesor, es una guía y no una lista obligatoria. Aquí se explica qué cubre el proyecto, qué le falta y por qué. Los niveles son una **autoevaluación**, no una calificación.

| # | Criterio (peso) | Nivel estimado | Evidencia en el proyecto | Lo que falta o se dejó fuera, y por qué |
|---|---|---|---|---|
| 1 | **App: FrontEnd y BackEnd** (20) | 4 · Excelente | FrontEnd, BackEnd/gateway y broker separados ([5.1](#51-separación-frontend--backendgateway--broker-con-flujos-rest-y-websocket)); diagrama con flujos REST y WebSocket; dashboard con datos en vivo, velas con indicadores EMA 9/21, estados de carga y error, diseño adaptable; autenticación local, sin claves de exchange y solo opera en papel | El dashboard usa REST y no WebSocket hacia el navegador (justificado en 5.1). La adaptación a móvil es básica: está pensado para escritorio. |
| 2 | **Consideraciones financieras** (25) | 4 · Excelente | Costos reales: comisiones públicas por instrumento, spread, deslizamiento sobre el libro real. Margen, apalancamiento, funding y liquidación aproximada. Contabilidad decimal con libro mayor e invariantes. PnL realizado y no realizado, drawdown. 13 controles de riesgo elegidos por el operador (stop, pérdida diaria, exposición por instrumento y subyacente) | Las comisiones del nivel de una cuenta concreta requieren credenciales: se usan las públicas. Funding y liquidación son aproximaciones declaradas ([docs/SIMULADOR.md](docs/SIMULADOR.md)). |
| 3 | **Aprendizaje (ML/DL) y predicciones** (20) | 3 · Competente | Cadena completa: características causales, etiquetas a 15 min, validación cronológica con purga, calibración, red neuronal **MLP** frente a regresión logística y referencias, métricas fuera de muestra con IC 95 %, pronósticos registrados antes del resultado y su seguimiento en vivo | Con menos de un día de datos ningún modelo superó los controles (rechazo honesto). No se usan redes profundas (LSTM/Transformer): con pocos datos sobreajustan, y la cadena permite añadirlas cuando haya semanas de datos. |
| 4 | **IA como cerebro de operaciones** (15) | 3 · Competente | Políticas `modelo` e `hibrida`: el modelo decide entradas largas y cortas con umbral de probabilidad, solo dentro de su cobertura. Vista Cerebro con pesos y activaciones reales. Cada decisión registra modelo, probabilidad y motivos | Mientras ningún modelo apruebe la validación, el sistema **no deja** que la IA opere y decide con reglas explicables. Es una protección deliberada. No se usa un LLM: haría falta un servicio externo, no sería reproducible y no aporta a decisiones numéricas por minuto. |
| 5 | **Trading: Entry, Long, Short** (20) | 4 · Excelente | Entradas largas (spot y futuros) y cortas (futuros); salidas por stop, objetivo, tiempo, reversión y liquidación; órdenes IOC contra el libro real con ejecuciones parciales, órdenes en reposo, cancelaciones y rechazos; pausa de entradas manteniendo salidas; evidencia de 22 + 46 operaciones ([sección 3](#3-evidencia-datos-reales-operaciones-y-pnl)) | No hay cortos en spot, porque MEXC spot no los permite sin margen. Los stops son locales: con el proceso apagado no se gestionan (declarado). |

**Condición eliminatoria de la rúbrica** (operar sin control de riesgo o poder enviar órdenes reales → nivel 1 en los criterios 2 y 5): **no aplica**. El código no tiene claves, firmas ni endpoints de órdenes, y ninguna entrada se ejecuta sin pasar los controles de riesgo.

**Riesgos que corre una app de este tipo, y cómo se tratan aquí:**

| Riesgo | Tratamiento |
|---|---|
| Sobreajuste del modelo | Validación cronológica, purga y controles de aceptación |
| Costos subestimados | Libro real, comisiones públicas y deslizamiento máximo |
| Datos atrasados o con huecos | Detección, marca de ATRASADO y bloqueo de entradas |
| Límites de la API | Limitador propio, `Retry-After` y espera progresiva |
| Caídas del proceso | Transacciones atómicas, conciliación y registro de huecos |
| Ejecución real accidental | Imposible por diseño: no hay código de órdenes |

## 3. Evidencia: datos reales, operaciones y PnL

La evidencia sale de una **sesión de demostración** con datos públicos reales de MEXC, en una carpeta de datos separada de la del usuario. Se regenera con:

```powershell
.\.venv\Scripts\python.exe scripts\exportar_reporte.py --data-dir <carpeta de datos> --out docs\evidencia
```

| Archivo | Contenido |
|---|---|
| [docs/evidencia/resumen.md](docs/evidencia/resumen.md) | Métricas, PnL por motivo de salida y tabla de todas las operaciones |
| [docs/evidencia/resumen.json](docs/evidencia/resumen.json) | Las mismas métricas, con parámetros usados, decisiones e instrumentos |
| [docs/evidencia/operaciones.csv](docs/evidencia/operaciones.csv) | Cada posición: entrada, salida, motivo, comisiones, funding y PnL neto |
| [docs/evidencia/ejecuciones.csv](docs/evidencia/ejecuciones.csv) | Cada ejecución contra el libro real (precio, cantidad, comisión, origen) |
| [docs/evidencia/decisiones.csv](docs/evidencia/decisiones.csv) | Entradas, salidas y bloqueos con sus motivos |
| [docs/evidencia/patrimonio.csv](docs/evidencia/patrimonio.csv) · [patrimonio.svg](docs/evidencia/patrimonio.svg) | Curva de patrimonio |

<!-- EVIDENCIA:INICIO -->
**Sesión de demostración:** 26/11/2026, 18:11–20:14 UTC, 3 sesiones del proceso (incluye un apagado y una reapertura). Política `reglas_tendencia_v1`, capital virtual de 1000 USDT.

| Métrica | Valor |
|---|---|
| Instrumentos descubiertos | 2847 (1667 spot + 1180 futuros) |
| Instrumentos observados | 80 (40 spot + 40 futuros) |
| Velas de 1 min almacenadas | 94 563 (86 instrumentos, sin huecos) |
| Operaciones | **22** (16 cerradas + 6 abiertas al final) |
| Ejecuciones contra el libro real | 45 |
| **PnL total** | **+0,4814 USDT (+0,048 %)** · patrimonio 1000,4814 |
| PnL realizado (neto de comisiones y funding) | −0,0192 USDT |
| PnL no realizado (6 abiertas) | +0,5006 USDT |
| Comisiones pagadas | 0,4327 USDT |
| Funding | −0,0072 USDT |
| Drawdown máximo de la curva | 0,10 % |
| Tasa de acierto (cerradas) | 37,5 % (6 de 16) · factor de beneficio 0,99 |
| Invariantes contables | correctos |

| Motivo de salida | Operaciones | PnL neto (USDT) |
|---|---|---|
| Objetivo | 2 | +0,8629 |
| Tiempo máximo | 4 | +0,7196 |
| Stop | 2 | −0,4470 |
| Reversión | 8 | −1,1466 |

![Curva de patrimonio de la sesión de demostración](docs/evidencia/patrimonio.svg)

La tabla completa de las 22 operaciones (entrada, salida, motivo, comisiones, funding y PnL) está en [docs/evidencia/resumen.md](docs/evidencia/resumen.md).
<!-- EVIDENCIA:FIN -->

### 3.1 Operaciones del bot del operador

Además de la demostración, el bot del propio operador (su carpeta de datos `%LOCALAPPDATA%\MexcSim`, con sus propios parámetros) operó con datos reales de MEXC. Su evidencia está en [docs/evidencia_operador/](docs/evidencia_operador/) y se generó con:

```powershell
.\.venv\Scripts\python.exe scripts\exportar_reporte.py --out docs\evidencia_operador
```

**Periodo:** 26/11/2026, 19:07–22:16 UTC, 3 sesiones del proceso. Política `reglas_tendencia_v1`, capital virtual de 1000 USDT, máximo 12 posiciones simultáneas.

| Métrica | Valor |
|---|---|
| Velas de 1 min almacenadas | 156 923 (142 instrumentos) |
| Operaciones | **46** (34 cerradas + 12 abiertas al exportar) |
| Ejecuciones contra el libro real | 87 |
| **PnL total** | **+0,6716 USDT (+0,067 %)** · patrimonio 1000,6716 |
| PnL realizado (neto de comisiones) | −0,2792 USDT |
| PnL no realizado (12 abiertas) | +0,9508 USDT |
| Comisiones pagadas | 0,9854 USDT |
| Drawdown máximo de la curva | 0,15 % |
| Tasa de acierto (cerradas) | 44,1 % (15 de 34) · factor de beneficio 0,94 |
| Invariantes contables | correctos |

| Motivo de salida | Operaciones | PnL neto (USDT) |
|---|---|---|
| Objetivo | 7 | +2,8849 |
| Tiempo máximo | 7 | +1,2348 |
| Stop | 8 | −2,5182 |
| Reversión | 12 | −1,8807 |

| Mercado | Cerradas | PnL neto (USDT) |
|---|---|---|
| Futuros | 23 | +0,1180 |
| Spot | 11 | −0,3971 |

![Curva de patrimonio del bot del operador](docs/evidencia_operador/patrimonio.svg)

Tabla completa de las 46 operaciones: [docs/evidencia_operador/resumen.md](docs/evidencia_operador/resumen.md).

**Lectura:** las salidas por objetivo y por tiempo ganan, y las de stop y reversión pierden. Antes de costos, el resultado neto de las cerradas es casi neutro; las comisiones (≈0,99 USDT) son el principal freno. Es un hallazgo concreto para ajustar la política (por ejemplo, la regla de reversión). Tres horas no demuestran rentabilidad.

> Los parámetros de la demostración se eligieron solo para verificar el sistema; **no son una recomendación**. Un PnL de una sesión corta no demuestra rentabilidad: ver [limitaciones](#19-limitaciones-conocidas).

## 4. Funcionalidades

- **Terminal visual:** velas con indicadores EMA 9 y EMA 21, niveles de entrada, stop y objetivo, marcas de ejecuciones y estados de carga y error.
- **Observación:** descubrimiento automático de instrumentos, selección por liquidez, spread, profundidad y presupuesto, y vigilancia permanente de los instrumentos con posición abierta.
- **Calidad de datos:** detecta datos atrasados, huecos, duplicados, desconexiones, respuestas incompletas, cambios de formato, instrumentos suspendidos o retirados y diferencias de reloj.
- **Decisiones:** entrada larga, entrada corta (futuros), mantener, esperar, salidas por stop, objetivo, tiempo y reversión, y operación bloqueada. Cada una se registra con datos, parámetros y motivos.
- **Simulación:** órdenes IOC contra 20 niveles del libro real, ejecuciones parciales, órdenes en reposo, cancelaciones, rechazos, reservas, margen, funding y liquidación aproximada.
- **Contabilidad:** efectivo, reservas, margen, patrimonio, resultados realizado y no realizado, comisiones, funding, exposición, drawdown y curva de patrimonio.
- **Aprendizaje:** pronósticos registrados antes de conocer el resultado, entrenamiento en un proceso aislado, evaluación fuera de muestra y modelos versionados.
- **Operación:** pausar entradas manteniendo las salidas, preparar cierre, apagado ordenado y reapertura con conciliación.

## 5. Arquitectura

```
          MEXC API pública (spot v3 REST · contratos v1 REST + WebSocket)
                                   │  solo lectura
                       ┌───────────▼────────────┐
                       │ mexc.py  cliente       │ límites, reintentos, reloj, validación
                       └───────────┬────────────┘
┌──────────────────────────────────▼──────────────────────────────────┐
│ engine.py  motor asyncio                                             │
│  catálogo → universo → velas/precios → strategy.py (decisión)        │
│                 → risk.py (controles) → simulator.py (ejecución)     │
│                 → accounting.py (valoración, patrimonio)             │
│  ml/manager.py ── subproceso ──► ml/train.py (entrenamiento aislado) │
└───────────────┬──────────────────────────────────────┬───────────────┘
                │                                      │
       db.py  SQLite (WAL)                      app.py  FastAPI + autenticación
     decisiones, órdenes, ledger…                      │
                                               web/  dashboard (7 vistas)
```

### 5.1 Separación FrontEnd · BackEnd/gateway · broker, con flujos REST y WebSocket

```mermaid
flowchart LR
  subgraph EXT["MEXC (exchange real, solo lectura)"]
    MR["REST spot v3 / contratos v1<br/>catálogo · bookTicker · 24 h · depth · klines · funding"]
    MW["WebSocket contratos<br/>wss://contract.mexc.com/edge · sub.tickers"]
  end
  subgraph BE["BackEnd (proceso Python local)"]
    GW["Gateway de datos · mexc.py<br/>límites · reintentos · reloj · validación"]
    EN["Motor · engine.py<br/>universo · velas · calidad"]
    ST["Decisión · strategy.py + risk.py"]
    ML["IA · ml/ (subproceso aislado)"]
    BR["Broker SIMULADO · simulator.py<br/>órdenes · ejecuciones · margen · funding"]
    AC["Contabilidad · accounting.py"]
    DB[("SQLite WAL")]
    API["API · app.py (FastAPI)<br/>autenticación · CSRF"]
  end
  subgraph FE["FrontEnd (navegador)"]
    UI["Dashboard web<br/>7 vistas · velas + EMA · cerebro 3D"]
  end
  MR -- "HTTPS REST (polling 3 s / 60 s / 1 h)" --> GW
  MW -- "WebSocket (push ~1 s, ping 15 s)" --> GW
  GW --> EN --> ST --> BR --> AC --> DB
  ML <--> ST
  EN --> DB
  DB --> API
  UI -- "HTTP REST JSON (sondeo 3–15 s)" --> API
  BR -. "NUNCA envía órdenes a MEXC" .-x MR
```

| Flujo | Protocolo | Dirección | Frecuencia |
|---|---|---|---|
| Catálogos, volumen 24 h, velas, profundidad, funding | REST HTTPS | MEXC → gateway | 1 h, 60 s, 1 min por instrumento, al ejecutar, 5 min |
| Mejor compra/venta (spot y futuros) | REST HTTPS (consulta masiva) | MEXC → gateway | 3 s |
| Precio justo de futuros | **WebSocket** `sub.tickers` | MEXC → gateway | ~1 s, con reconexión y espera progresiva |
| Órdenes | — | **ninguna hacia MEXC** | El broker es local y simulado |
| Dashboard ↔ servidor | REST JSON autenticado | navegador ↔ API | 3 s (resumen) y 5–30 s por vista |

**Por qué el FrontEnd usa sondeo REST y no WebSocket:** el servidor es local (127.0.0.1) y los datos cambian como mucho cada segundo. Un sondeo de 3 s es suficiente, más simple de proteger con la misma cookie y CSRF, y se pausa cuando la pestaña está oculta. El WebSocket se usa donde aporta valor: entre MEXC y el gateway.

| Responsabilidad | Módulo |
|---|---|
| Obtención de datos | `mexcsim/mexc.py` |
| Almacenamiento | `mexcsim/db.py` |
| Descubrimiento, universo, velas, calidad y orquestación | `mexcsim/engine.py` |
| Señales y políticas | `mexcsim/strategy.py` |
| Riesgo y dimensionamiento | `mexcsim/risk.py` |
| Ejecución, posiciones y libro mayor | `mexcsim/simulator.py` |
| Valoración y curva de patrimonio | `mexcsim/accounting.py` |
| Características, entrenamiento y registro de modelos | `mexcsim/ml/` |
| API y autenticación | `mexcsim/app.py` |
| Interfaz | `mexcsim/web/` |
| Configuración y validación | `mexcsim/config.py` |

**Decisiones de diseño:**

- La interfaz **no recalcula** decisiones: muestra las registradas por el motor.
- El entrenamiento corre en otro proceso, con límites de memoria, tiempo e hilos, para no frenar la observación.
- Los datos viven fuera de OneDrive (`%LOCALAPPDATA%\MexcSim`) para proteger SQLite.

## 6. Instalación y arranque

**Requisitos:** Windows 10/11, Python 3.12 e Internet. Git es opcional.

```powershell
winget install Python.Python.3.12
```

```powershell
git clone <url-del-repositorio> MexcSim
cd MexcSim
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\iniciar.ps1
```

También se puede hacer doble clic en **`Iniciar MexcSim.bat`**. El lanzador:

1. crea `.venv` e instala `requirements.txt` si falta;
2. detecta una instancia existente y no arranca otra;
3. muestra la versión cargada (commit y huella del código);
4. abre `http://127.0.0.1:8765` con un inicio de sesión de un solo uso.

**Otras formas de arrancar:**

```powershell
.\.venv\Scripts\python.exe -m mexcsim
```

```powershell
.\.venv\Scripts\python.exe -m mexcsim --data-dir D:\otra\carpeta
```

La primera arranca en primer plano mostrando los registros; la segunda usa otra carpeta de datos.

**Para apagar:** en el dashboard, Mercado → Pausar entradas o Preparar cierre → Apagar sistema.

### 6.1 Acceso en la nube (link de solo lectura)

Para que otra persona (por ejemplo, el profesor) abra el dashboard sin instalar nada, MexcSim puede correr en [Render](https://render.com) con `render.yaml`:

1. En Render: **New → Blueprint**, elegir este repositorio y confirmar. Render instala, arranca y genera dos claves secretas.
2. En el servicio **mexcsim → Environment**, copiar el valor de `MEXCSIM_CLAVE_LECTOR`.
3. El link para compartir es `https://<dominio>.onrender.com/ver/<MEXCSIM_CLAVE_LECTOR>`.

| Acceso | Cómo se entra | Qué puede hacer |
|---|---|---|
| **Lector** | Link `/ver/<clave de lector>` | Ver todas las vistas, gráficas, cartera, históricos y estado. No puede cambiar nada: el servidor responde 403 a cualquier cambio y la interfaz muestra «Solo lectura». |
| **Operadora** | `/login` con `MEXCSIM_CLAVE` | Control total, igual que en local. |

Cómo funciona el modo nube (`MEXCSIM_NUBE=1`; sin esa variable, todo sigue limitado a `127.0.0.1`):

- escucha en `0.0.0.0:$PORT` detrás del HTTPS de Render y acepta solo su dominio público (`RENDER_EXTERNAL_HOSTNAME`);
- al arrancar con la base vacía aplica `deploy/arranque_nube.json` (los mismos parámetros de la sección 3.1) e inicia observación y operaciones simuladas;
- observa hasta 30 instrumentos por mercado para caber en los 512 MB del plan gratuito.

**Limitaciones del plan gratuito:** el servicio se duerme tras 15 minutos sin visitas y tarda alrededor de un minuto en despertar. No conserva disco, así que cada arranque empieza con datos nuevos: el historial completo de la demostración está en `docs/evidencia_operador/`.

## 7. Uso del dashboard

| Vista | Para qué sirve |
|---|---|
| **Mercado** | Control en 4 pasos (capital y riesgo, observación, política, operaciones); contadores del universo; terminal de velas con niveles y marcas; tabla del universo con decisiones y motivos. |
| **Cartera** | Patrimonio, PnL realizado y no realizado, comisiones, funding, drawdown; cuentas spot y futuros; curva de patrimonio; posiciones abiertas, órdenes pendientes, ejecuciones y libro mayor. |
| **Modelo** | Estado del aprendizaje, entrenamiento, versiones y candidatos, evaluación detallada, publicación y selección. |
| **Cerebro** | Visualización 3D de pesos y activaciones reales del modelo, con elementos decorativos identificados. |
| **Históricos** | Operaciones cerradas, sesiones, curva de 30 días y datos conservados. |
| **Actividad** | Diario de decisiones, órdenes (con su historia y el libro usado), eventos y cambios de configuración. |
| **Estado** | Conexiones, frescura, reloj, tareas del motor, calidad de datos, recursos, respaldos y recuperación. |

**Flujo típico:**

1. Guardar los parámetros de riesgo.
2. Iniciar la observación.
3. Guardar la política.
4. Iniciar las operaciones.
5. Revisar Cartera y Actividad.
6. Activar el aprendizaje y entrenar cuando haya datos suficientes.

## 8. Políticas de decisión y riesgo

**`reglas_tendencia_v1`** (velas cerradas de 1 min):

- **Entrada larga:** EMA9 > EMA21, cierre > EMA9, retorno de 15 min ≥ 0,2 %, volatilidad de 30 min entre 0,03 % y 2 %, spread ≤ 15 pb y 60 velas de calentamiento.
- **Corto:** condiciones espejo, solo en futuros.
- **Salidas:** stop, objetivo (orden en reposo), tiempo máximo, reversión (EMA9 cruza EMA21) y liquidación aproximada.

**Otras políticas:**

- **`modelo`:** entra si P(sube) ≥ umbral, o en corto si ≤ 1 − umbral, solo dentro de la cobertura del modelo.
- **`hibrida`:** las reglas deben estar confirmadas por el modelo.

**Riesgo** (todo lo elige el operador; no hay valores por defecto): capital, reparto spot/futuros, presupuesto por entrada (nominal + costos), máximo de posiciones, stop %, objetivo %, minutos máximos, apalancamiento, cortos, pérdida diaria máxima, exposición por instrumento y por subyacente (spot + futuros) y deslizamiento máximo. El apalancamiento reduce el margen requerido, pero **no** amplía el presupuesto.

Condiciones exactas en [docs/POLITICAS.md](docs/POLITICAS.md).

## 9. Simulador y contabilidad

- **Estados de orden:** `creada → aceptada → (parcial) → completada | cancelada | rechazada`, con historial.
- **Identificadores persistentes e idempotentes:** una decisión nunca genera dos órdenes, ni tras reinicios.
- **Atomicidad:** orden, ejecuciones, posición y libro mayor se escriben en una sola transacción.
- **Identidad verificada:** patrimonio − capital aportado = PnL realizado + PnL no realizado.
- **Comprar no cuenta como pérdida:** solo los costos reducen el resultado.
- **Aproximaciones** declaradas en [docs/SIMULADOR.md](docs/SIMULADOR.md): llenado de órdenes en reposo sin cola, funding y liquidación.

## 10. Aprendizaje automático

| Etapa | Implementación |
|---|---|
| **Objetivo** | P(cierre a 15 min > cierre actual) |
| **Características** | 14, todas causales |
| **Etiquetas** | Solo cuando el horizonte ha transcurrido y sin huecos |
| **Validación** | Cronológica 60/20/20 con purga de 15 min |
| **Modelos** | Referencia a priori, regresión logística y MLP (32, 16); calibración Platt |
| **Métricas de prueba** | Log-loss, Brier, AUC, ECE y expectativa neta de costos con IC 95 % por bootstrap |

**Controles de aceptación:** IC 95 % positivo, mejor log-loss que la referencia, calibración aceptable (ECE < 0,05) y mejor que las reglas. Los modelos se versionan con huella SHA-256 y la publicación y selección son manuales por defecto.

Detalles en [docs/APRENDIZAJE.md](docs/APRENDIZAJE.md).

> Resultado honesto: con menos de un día de datos, el candidato entrenado fue **rechazado** por los controles. El sistema no aplica modelos que no superan la validación.

## 11. Integración con MEXC

La documentación oficial se revisó el **2026-11-26** y se verificó contra respuestas reales.

- **Spot:** `exchangeInfo`, `ticker/bookTicker` y `ticker/24hr` en consultas masivas, `depth` y `klines` (intervalos `1m, 5m, 15m, 30m, 60m, 4h, 1d`).
- **Futuros:** `contract/detail`, `ticker` (masivo, con precio justo y funding), `depth`, `kline`, `funding_rate` y su historial, y WebSocket `sub.tickers`.

Detalles, límites y decisiones en [docs/MEXC_API.md](docs/MEXC_API.md).

## 12. API del dashboard

Todas las rutas requieren sesión, excepto `health` y la autenticación. Las de escritura exigen además la cabecera `X-MexcSim: 1`.

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/health` | Versión, commit y huella del código cargado |
| POST | `/api/auth/login` · `/api/auth/once` | Inicio de sesión con la clave / nonce de un solo uso para el lanzador |
| GET | `/api/summary` | Estados, cartera, universo, frescura |
| GET/PUT | `/api/settings` · `/api/settings/{riesgo,politica,aprendizaje}` | Parámetros validados y su historial |
| POST | `/api/control/{acción}` | `observacion_iniciar/detener`, `operaciones_iniciar`, `entradas_pausar/reanudar`, `preparar_cierre`, `aprendizaje_iniciar/detener`, `entrenar`, `apagar` |
| GET | `/api/universe` · `/api/candles` · `/api/decisions` | Mercado, velas con marcas y decisiones |
| GET | `/api/portfolio` · `/api/positions` · `/api/orders` · `/api/fills` · `/api/ledger` · `/api/equity` | Cartera y diarios |
| POST | `/api/positions/{id}/close` · `/api/orders/{id}/cancel` | Cierre manual y cancelación |
| GET/POST | `/api/models` · `/api/models/{v}/{publicar,seleccionar,retirar}` · `/api/brain` | Modelos y visualización |
| GET | `/api/activity` · `/api/history` · `/api/status` | Actividad, históricos y diagnóstico |

## 13. Configuración

**Configuración técnica:** `%LOCALAPPDATA%\MexcSim\config.json` (se crea al primer arranque).

| Clave | Por defecto | Descripción |
|---|---|---|
| `port` | 8765 | Puerto local del dashboard |
| `quote_assets` | `["USDT"]` | Monedas de cotización aceptadas |
| `max_observed_spot` / `max_observed_futures` | 60 / 60 | Tamaño del universo observado |
| `min_quote_volume_24h` | 100000 | Volumen mínimo de 24 h (USDT) |
| `min_spread_bps_cap` | 100 | Spread máximo para observar |
| `spot_req_per_s` / `futures_req_per_s` | 8 / 6 | Límite de consultas propio |
| `stale_ticker_s` | 15 | Antigüedad a partir de la cual un precio está atrasado |
| `train_max_minutes` / `train_max_memory_mb` / `train_threads` | 20 / 1500 / 1 | Límites del entrenamiento |
| `retention_*` / `backup_keep` | — | Retención de datos y número de respaldos |

**Parámetros económicos** (riesgo, política, aprendizaje): se eligen y guardan en el dashboard y quedan registrados en el historial de cambios.

## 14. Pruebas

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

```powershell
.\.venv\Scripts\python.exe -m pytest -q -m live tests\test_live.py
```

| Conjunto | Resultado | Cubre |
|---|---|---|
| Fixtures, sin red (`tests/`) | **37 aprobadas** | Simulador, contabilidad, riesgo, motor, reapertura, duplicados, desconexión, pausa, ML, API, autenticación, clave propia, coherencia entre interfaz y diarios, y exportación de evidencia |
| En vivo (`-m live`) | **4 aprobadas** | Catálogos, precios, profundidad, reloj, velas cerradas y funding actuales de MEXC |

Evidencia y fallos corregidos en [docs/PRUEBAS.md](docs/PRUEBAS.md).

## 15. Seguridad

- Sin capacidad de operar con dinero real: no hay claves, firmas ni endpoints privados.
- Localmente, el dashboard escucha solo en `127.0.0.1`, con clave local (`auth_token.txt`, fuera de Git), cookie HttpOnly SameSite=Lax (Secure en HTTPS), cabecera anti-CSRF, validación del encabezado Host, CSP estricta y límite de intentos.
- En la nube, las claves son secretos del proveedor (no están en Git) y el link de invitado crea sesiones de **solo lectura**: el servidor rechaza cualquier cambio, no solo la interfaz.
- Los parámetros se validan en el servidor.
- Base de datos, modelos, registros y clave quedan fuera del repositorio (`.gitignore`).

## 16. Respaldo y recuperación

- **Código:** Git, con una etiqueta por versión.
- **Datos:** respaldo diario automático en `%LOCALAPPDATA%\MexcSim\backups\` (se conservan 7), hecho con la API de respaldo de SQLite.
- **Restaurar:**
  1. Apagar el sistema.
  2. Resguardar `db\mexcsim.db`.
  3. Copiar el respaldo como `db\mexcsim.db` y borrar `-wal` y `-shm`.
  4. Iniciar.
- **Al iniciar:** `PRAGMA quick_check`, conciliación de órdenes y reservas, verificación de invariantes contables y registro del hueco.
- **Reconstrucción:** el funding y las órdenes en reposo del periodo apagado se reconstruyen (marcados como tales). Los stops locales **no**: con el proceso apagado no se gestionan.

## 17. Estructura del repositorio

```
├── Iniciar MexcSim.bat       doble clic para iniciar
├── iniciar.ps1               lanzador (entorno, instancia única, versión, navegador)
├── requirements.txt          dependencias fijadas
├── pytest.ini
├── README.md · CHANGELOG.md · CONTINUAR.md
├── mexcsim/
│   ├── __main__.py           punto de entrada, bloqueo de instancia
│   ├── app.py                API FastAPI + autenticación
│   ├── engine.py             motor
│   ├── mexc.py               cliente MEXC de solo lectura
│   ├── strategy.py · risk.py · simulator.py · accounting.py · db.py · config.py
│   ├── ml/                   features.py · train.py · manager.py
│   └── web/                  index.html · app.js · charts.js · brain.js · styles.css · login.*
├── scripts/                  exportar_reporte.py (evidencia de PnL) · listar_activos.py
├── tests/                    pruebas con fixtures y en vivo
└── docs/                     MEXC_API · POLITICAS · SIMULADOR · APRENDIZAJE · PRUEBAS · evidencia/
```

## 18. Tecnologías y versiones

| Componente | Versión | Uso |
|---|---|---|
| Python | 3.12.10 | Lenguaje |
| FastAPI / Uvicorn | 0.165.0 / 0.54.0 | API y servidor |
| httpx | 0.29.0 | Cliente HTTP asíncrono |
| websockets | 17.4 | Tickers de futuros |
| NumPy / scikit-learn | 2.5.5 / 1.9.1 | Características, regresión logística, MLP, métricas |
| psutil | 7.2.2 | Límites de memoria y diagnóstico |
| pytest | 9.2.0 | Pruebas |
| SQLite | incluido en Python | Almacenamiento |
| HTML/CSS/JS | sin dependencias | Dashboard, gráficas y cerebro en canvas |

Tamaño: unas 5400 líneas de código de la aplicación y unas 770 de pruebas.

## 19. Limitaciones conocidas

- **Simulación aproximada:** llenado de órdenes en reposo (sin cola), funding y liquidación.
- **Comisiones:** se usan las públicas por instrumento; las de cada cuenta requerirían credenciales.
- **Precios spot:** llegan por REST masivo cada 3 s, porque el WebSocket spot de MEXC usa protobuf.
- **Proceso apagado:** no se gestionan stops ni salidas.
- **Pocos datos:** con pocos días el modelo no supera la validación, y un PnL de corto plazo no prueba rentabilidad.
- **Validación:** hay estabilidad en 3 bloques temporales, pero no walk-forward completo con reentrenamiento por ventana.

## 20. Hoja de ruta

1. Walk-forward completo con reentrenamiento por ventanas.
2. Spread histórico como característica (a partir de `ticker_snapshots`).
3. Profundidad priorizada para candidatos con señal.
4. Exportación CSV desde el propio dashboard.
5. Arranque automático opcional como tarea programada.

## 21. Solución de problemas

| Síntoma | Solución |
|---|---|
| «Ya hay una instancia usando…» | El sistema ya corre: el lanzador abre el dashboard existente. |
| «No existe auth_token.txt pero hay una instancia» | Se inició desde otro usuario o entorno: apágala y vuelve a lanzar. |
| Puerto ocupado | Cambia `port` en `config.json`. |
| «Guarda primero los parámetros…» | Mercado → Parámetros de capital y riesgo y Política. |
| Precios ATRASADOS | Revisa la conexión y la vista Estado (errores y reloj). |
| Pedir la clave del navegador | Está en `%LOCALAPPDATA%\MexcSim\auth_token.txt`. Para usar una propia: `.\.venv\Scripts\python.exe -m mexcsim --nueva-clave` (mínimo 8 caracteres) y reinicia MexcSim. |

---

Proyecto académico de Laura Zoar Rosas Favila para Fundamentos de Base de Datos. Datos de mercado propiedad de MEXC, obtenidos de su API pública. Sin afiliación con MEXC.
