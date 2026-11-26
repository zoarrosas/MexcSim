# CONTINUAR — estado del proyecto MexcSim

Última actualización: 2026-11-26.

## Objetivo y alcance

Sistema local de observación de mercados MEXC (spot y futuros perpetuos, datos públicos reales), aprendizaje automático y trading **simulado**, con un dashboard web en español. **Sin capacidad de operar con dinero real:** no hay claves, firmas ni endpoints de órdenes.

## Arquitectura y decisiones

- **Tecnología:** Python 3.12.10 (instalado con winget), `.venv` en el proyecto y dependencias fijadas en `requirements.txt`. FastAPI y uvicorn en `127.0.0.1:8765`. SQLite en modo WAL. Interfaz en HTML, CSS y JS vanilla, sin dependencias externas ni CDN, con CSP estricta.
- **Datos fuera de OneDrive:** viven en `%LOCALAPPDATA%\MexcSim`. Lo decidió el usuario, porque OneDrive puede dañar SQLite.
- **Módulos y responsabilidades:** ver la tabla del README.
- **WebSocket spot:** no se usa, porque es protobuf. Los precios spot llegan por REST masivo cada 3 s.
- **WebSocket de futuros:** solo aporta el precio justo, porque no trae bid/ask. Bid/ask llegan por REST masivo cada 3 s.
- **Decisiones:** una sola función (`Engine.evaluate`) con id determinista. La interfaz lee la tabla `decisions` y no recalcula.
- **Salidas:** se gestionan en cualquier estado de operaciones mientras el proceso vive. Stops y salidas por tiempo o reversión no se reconstruyen tras un hueco. Las órdenes límite en reposo y el funding sí, marcados como `reconstruido`.
- **Modelos:** publicación y selección manuales salvo que el operador active las opciones automáticas.
- **Parámetros de riesgo:** sin valores por defecto. Sin guardarlos no se puede operar.

## Commits

Ver `git log`. Principales:

1. Núcleo: cliente, simulador, contabilidad, riesgo, motor, ML y pruebas.
2. Dashboard y lanzador.
3. Correcciones de la verificación en vivo, documentación y pruebas de API y en vivo.

## Pruebas

- `.\.venv\Scripts\python.exe -m pytest -q`: 37 aprobadas, con fixtures.
- `.\.venv\Scripts\python.exe -m pytest -q -m live tests\test_live.py`: 4 aprobadas contra MEXC real.

Detalle en `docs/PRUEBAS.md`.

## Versión cargada y procesos

- La **instancia del usuario** (`%LOCALAPPDATA%\MexcSim`, puerto 8765) se reinició al final con el último commit. Estado: observación detenida, sin parámetros guardados. Ningún parámetro se eligió en nombre del usuario.
- La instancia de verificación (carpeta temporal del agente, puerto 8766) se apagó al terminar.
- Para comprobar la versión: `Invoke-RestMethod http://127.0.0.1:8765/api/health` devuelve commit y huella. El lanzador avisa si difieren de la carpeta.

## Pendientes concretos

1. Ampliar el universo según los recursos: subir `max_observed_spot/futures` en `config.json`, vigilar `consultas/errores` en Estado. Con 60+60 se usan unas 2 consultas/s por mercado.
2. Muestreo de profundidad: hoy es rotativo, 1 instrumento cada 3 s. Podría priorizar candidatos con señal.
3. Spread histórico: guardar snapshots de bid/ask (ya existen en `ticker_snapshots`, 1/min) e incorporarlo como característica cuando haya semanas de datos.
4. Walk-forward completo con reentrenamiento por ventana. Hoy hay 3 bloques de estabilidad sobre la prueba.
5. Exportación CSV de operaciones y decisiones desde Históricos.
6. Servicio de Windows o tarea programada para arranque automático, si el usuario lo desea. No se creó ninguno sin su permiso.

## Entrega académica (v1.1.0)

- Evidencia real en `docs/evidencia/`, generada con `scripts/exportar_reporte.py` desde la sesión de demostración (carpeta de datos aparte, ya apagada).
- Etiquetas Git: v0.1.0, v0.2.0, v1.0.0, v1.0.1 y v1.1.0.
- Paquete `.zip` con el historial Git en `Entrega/` (no versionado).
- Presentación ejecutiva publicada como Artifact privado del usuario.

## Siguiente acción

El usuario abre el dashboard, guarda sus parámetros de riesgo y política, e inicia la observación y el aprendizaje. Tras uno o varios días de datos, entrena y revisa la evaluación.

## Bloqueos y datos necesarios

- Ninguno técnico.
- Las comisiones reales por nivel de usuario requerirían credenciales privadas, fuera del alcance. Se usan las comisiones públicas por instrumento.

## Precauciones para preservar la información

- No borrar `%LOCALAPPDATA%\MexcSim` ni reiniciar cuentas para probar. Para pruebas usa `--data-dir` con otra carpeta o pytest, que usa carpetas temporales.
- Apagar desde el dashboard (pausar entradas o preparar cierre, y luego Apagar sistema) antes de actualizar el código.
- Para restaurar, usa `backups\`, con el sistema apagado. Ver el README.
- `auth_token.txt`, las bases de datos y los modelos están fuera del repositorio y en `.gitignore`.
