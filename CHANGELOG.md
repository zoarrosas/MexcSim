# Historial de versiones

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/). Cada versión tiene su etiqueta Git (`git tag`).

## [1.3.0] — 2026-11-27 · Acceso en la nube

### Añadido
- Modo nube (`MEXCSIM_NUBE=1`) y `render.yaml` para desplegar en Render desde GitHub.
- Link de invitado `/ver/<clave>` con sesión de **solo lectura**: el servidor rechaza cualquier cambio (403) y la interfaz muestra «Solo lectura» y oculta los controles.
- Arranque desatendido con `deploy/arranque_nube.json` (parámetros de la demostración) cuando la base está vacía.
- Claves por variable de entorno (`MEXCSIM_CLAVE`, `MEXCSIM_CLAVE_LECTOR`) y hosts permitidos del proveedor.
- 6 pruebas nuevas (`tests/test_nube.py`).

### Cambiado
- La cookie de sesión pasa de SameSite=Strict a Lax, para que el link abierto desde correo o Teams conserve la sesión. Lleva Secure en HTTPS y los cambios siguen exigiendo la cabecera anti-CSRF.

## [1.2.0] — 2026-11-26 · Alineación con la rúbrica

### Añadido
- Indicadores EMA 9 y EMA 21 sobre la gráfica de velas, con leyenda.
- Estados visibles de «Cargando…» y de error en la gráfica.
- README: diagrama Mermaid de la separación FrontEnd · BackEnd/gateway · broker con flujos REST y WebSocket, tabla de flujos y justificación del sondeo REST en el dashboard.
- README: autoevaluación con la rúbrica del curso (5 criterios), condición eliminatoria y tabla de riesgos.

## [1.1.1] — 2026-11-26 · Ajustes de uso

### Añadido
- `python -m mexcsim --nueva-clave`: el operador fija su propia clave de acceso (mínimo 8 caracteres).
- `scripts/listar_activos.py`: lista posiciones abiertas, órdenes pendientes e instrumentos observados desde PowerShell.
- `docs/evidencia_operador/`: operaciones y PnL del bot del operador (46 operaciones, datos reales de MEXC), incluidas en el README (sección 3.1).

### Corregido
- La clave de acceso ignora espacios, saltos de línea y la marca BOM que añade el Bloc de notas.
- Los campos vacíos del formulario dicen «Falta …» en lugar de «Valor inválido».

## [1.1.0] — 2026-11-26 · Entrega académica

### Añadido
- `scripts/exportar_reporte.py`: exporta la evidencia de operaciones y PnL a `docs/evidencia/` (resumen JSON y Markdown, CSV de operaciones, ejecuciones, decisiones y patrimonio, gráfica SVG). Lee la base en solo lectura y puede ejecutarse con el sistema en marcha.
- `docs/evidencia/`: evidencia real de una sesión de demostración con datos públicos de MEXC.
- README completo con versiones, avances, arquitectura, API, configuración y solución de problemas.
- `CHANGELOG.md` y etiquetas Git por versión.
- Presentación ejecutiva del sistema.

## [1.0.1] — 2026-11-26 · Lanzador
### Corregido
- `iniciar.ps1` muestra un mensaje accionable si encuentra una instancia en ejecución pero no la clave de acceso (instancia iniciada por otro usuario o entorno).

## [1.0.0] — 2026-11-26 · Verificación en vivo
### Añadido
- Pruebas de API (autenticación, CSRF, coherencia entre interfaz y diarios), pruebas en vivo contra MEXC (`-m live`) y prueba de regresión del limitador.
- Documentación técnica: `docs/MEXC_API.md`, `POLITICAS.md`, `SIMULADOR.md`, `APRENDIZAJE.md`, `PRUEBAS.md` y `CONTINUAR.md`.
### Corregido (hallado al operar con datos reales)
- El limitador de consultas se bloqueaba con consultas de peso mayor que su capacidad (`exchangeInfo`).
- El universo spot quedaba vacío: se calculaba antes de recibir el volumen de 24 h.
- Márgenes con 28 decimales: ahora se cuantizan a 1e-8 y se liberan exactos al cerrar.
- Motivos de descarte ambiguos («estado 1»): ahora indican la causa real.
- Estado del aprendizaje engañoso («Modelos disponibles» con solo rechazados).
- Visualización del cerebro poco visible.

## [0.2.0] — 2026-11-26 · Dashboard
### Añadido
- Dashboard web en español con siete vistas: Mercado, Cartera, Modelo, Cerebro, Históricos, Actividad y Estado.
- Terminal de velas con niveles de entrada, stop, objetivo y órdenes pendientes, y marcas de ejecuciones.
- Cerebro digital 3D con pesos y activaciones reales del modelo.
- Lanzador de Windows (`iniciar.ps1`, `Iniciar MexcSim.bat`) con detección de instancia y versión.

## [0.1.0] — 2026-11-26 · Núcleo
### Añadido
- Cliente de solo lectura para MEXC spot v3 y contratos v1, con límites de frecuencia, reintentos, espera progresiva y medición del reloj.
- Almacenamiento SQLite (WAL) con transacciones atómicas y respaldos.
- Motor: descubrimiento de instrumentos, universo por liquidez, velas cerradas y control de calidad (huecos, duplicados, datos atrasados, desconexiones).
- Política de reglas `reglas_tendencia_v1`, políticas `modelo` e `hibrida`.
- Controles de riesgo configurables por el operador.
- Simulador de ejecución contra el libro real (IOC, parciales, órdenes en reposo, funding, liquidación aproximada) y contabilidad decimal.
- Cadena de aprendizaje: características causales, etiquetas, entrenamiento en subproceso, validación cronológica, calibración, comparación y registro de modelos.
- 26 pruebas con fixtures.
