# MexcSim

Sistema local de observación de mercados, aprendizaje automático y **trading simulado** con datos públicos reales de MEXC, en spot y futuros perpetuos.

> **Nunca opera con dinero real.** Solo usa endpoints públicos de lectura: no hay claves API, firmas ni endpoints de órdenes. Saldos, órdenes y ejecuciones pertenecen al simulador local. Los stops y objetivos son locales: **con el proceso apagado no se gestionan** y no existen en MEXC.

## Arranque

Doble clic en **`Iniciar MexcSim.bat`**, o desde PowerShell en esta carpeta:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\iniciar.ps1
```

El lanzador:

- usa `.venv`, y lo crea con `requirements.txt` si falta;
- detecta una instancia existente y no arranca otra (además hay un bloqueo exclusivo en la carpeta de datos);
- informa la versión cargada (commit y huella del código) y avisa si difiere de la carpeta;
- abre el dashboard en `http://127.0.0.1:8765` con un inicio de sesión de un solo uso.

**Carpeta de datos:** `%LOCALAPPDATA%\MexcSim`, fuera de OneDrive para no dañar SQLite. Contiene:

| Ruta | Contenido |
|---|---|
| `db\mexcsim.db` | Base de datos |
| `models\` | Artefactos versionados |
| `backups\` | Respaldo diario, se conservan 7 |
| `logs\` | Registros |
| `config.json` | Configuración técnica: puerto, límites del universo, frecuencias |
| `auth_token.txt` | Clave de acceso al dashboard. Nunca va a Git. |

Para usar otra carpeta, define la variable `MEXCSIM_DATA_DIR` o usa `python -m mexcsim --data-dir RUTA`.

## Uso

1. **Mercado → Parámetros de capital y riesgo.** Elige y guarda capital virtual, distribución spot/futuros, presupuesto por entrada, máximo de posiciones, stop, objetivo, tiempo máximo, apalancamiento, cortos, límite diario y exposiciones. No hay valores precargados: no son recomendaciones.
2. **Iniciar observación.** Se cargan catálogos, se elige el universo y se descargan velas. Los contadores muestran instrumentos descubiertos, observados, operables, descartados, con señal y con cobertura neuronal.
3. **Universo analizado y terminal.** Cada fila muestra la última decisión registrada y su motivo, o el motivo del descarte. Al hacer clic se abre la gráfica con entradas, salidas, niveles y órdenes pendientes.
4. **Política de decisión.** Guarda la política (`reglas_tendencia_v1`, `modelo` o `hibrida`) y el comportamiento al reabrir.
5. **Iniciar operaciones.** Abre posiciones simuladas cuando hay señal y los controles de riesgo lo permiten.
6. **Cartera.** Posiciones, órdenes pendientes, ejecuciones, costos, cuentas, libro mayor y curva de patrimonio.
7. **Pausar entradas.** Detiene las nuevas entradas. Stops, objetivos, tiempo, reversión y funding se siguen gestionando.
8. **Preparar cierre** y luego **Apagar sistema.** Se detienen las entradas, se cancelan las órdenes de entrada, se persiste todo y el proceso se cierra de forma ordenada.
9. **Reabrir** con el mismo lanzador. El sistema:
   - concilia órdenes y reservas;
   - registra el hueco;
   - reconstruye, marcándolos como reconstruidos, el funding y las órdenes límite en reposo del periodo apagado;
   - restaura los estados según «al reabrir»;
   - no duplica decisiones ni órdenes.
10. **Modelo y Cerebro.** Activa el aprendizaje, entrena (en un proceso separado), revisa la evaluación, publica y selecciona. Cerebro muestra en 3D los pesos y activaciones reales del modelo elegido.

La observación y el aprendizaje continúan aunque las operaciones estén en pausa o inactivas.

## Documentación

| Archivo | Contenido |
|---|---|
| `docs/MEXC_API.md` | Endpoints, límites y formatos verificados (revisión del 2026-11-26) |
| `docs/POLITICAS.md` | Condiciones exactas de entrada y salida, y controles de riesgo |
| `docs/SIMULADOR.md` | Supuestos y aproximaciones de ejecución y contabilidad |
| `docs/APRENDIZAJE.md` | Cadena de ML, validación y criterios de aceptación |
| `docs/PRUEBAS.md` | Pruebas y evidencia |
| `CONTINUAR.md` | Estado para continuar el trabajo |

## Arquitectura

| Responsabilidad | Módulo |
|---|---|
| Obtención de datos (solo lectura, límites, reintentos, reloj) | `mexcsim/mexc.py` |
| Almacenamiento (SQLite WAL, transacciones, respaldos) | `mexcsim/db.py` |
| Descubrimiento, universo, velas, calidad y orquestación | `mexcsim/engine.py` |
| Señales y políticas | `mexcsim/strategy.py` |
| Controles de riesgo y dimensionamiento | `mexcsim/risk.py` |
| Simulación de ejecución, posiciones y libro mayor | `mexcsim/simulator.py` |
| Valoración y curva de patrimonio | `mexcsim/accounting.py` |
| Características, entrenamiento y registro de modelos | `mexcsim/ml/` |
| API del dashboard y autenticación | `mexcsim/app.py` |
| Interfaz | `mexcsim/web/` (HTML, CSS y JS sin dependencias externas) |

## Respaldo y recuperación

- **Código:** Git en esta carpeta. Usa `git log` para ver las versiones y `git checkout <commit>` para volver a una.
- **Datos:** respaldo diario automático de la base en `%LOCALAPPDATA%\MexcSim\backups\mexcsim-AAAAMMDD.db`, hecho con la API de respaldo de SQLite, por lo que es consistente aunque el sistema esté en marcha.
- **Restaurar:**
  1. Apaga el sistema desde el dashboard.
  2. Copia `db\mexcsim.db` a otro lugar como resguardo.
  3. Copia el respaldo elegido como `db\mexcsim.db` y borra `mexcsim.db-wal` y `mexcsim.db-shm`, si existen, solo con el sistema apagado.
  4. Inicia de nuevo.
- **Modelos:** `models\<versión>\model.pkl` y `result.json`. La huella SHA-256 se comprueba al cargar.
- **Integridad:** al iniciar se ejecutan `PRAGMA quick_check` y la verificación de invariantes contables. El resultado se ve en Estado y en Actividad.

## Pruebas

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Son pruebas con fixtures artificiales, sin red.

```powershell
.\.venv\Scripts\python.exe -m pytest -q -m live tests\test_live.py
```

Son comprobaciones contra la API pública actual de MEXC.
