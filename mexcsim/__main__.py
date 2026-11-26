"""Punto de entrada: python -m mexcsim [--data-dir RUTA]

Adquiere un bloqueo exclusivo de instancia (evita procesos duplicados sobre la
misma carpeta de datos), arranca el servidor en 127.0.0.1 y cierra de forma
ordenada ante Ctrl+C o la acción «Apagar» del dashboard.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def acquire_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="mexcsim")
    ap.add_argument("--data-dir", help="Carpeta de datos (por defecto %%LOCALAPPDATA%%\\MexcSim)")
    ap.add_argument("--nueva-clave", nargs="?", const="", metavar="CLAVE",
                    help="Fija tu propia clave de acceso al dashboard (sin valor: la pide sin mostrarla) y termina")
    a = ap.parse_args(argv)
    if a.data_dir:
        os.environ["MEXCSIM_DATA_DIR"] = a.data_dir
    from .config import Paths, SystemConfig, default_data_dir, set_token
    paths = Paths(default_data_dir())
    paths.ensure()
    if a.nueva_clave is not None:
        import getpass
        tok = a.nueva_clave
        if not tok:
            tok = getpass.getpass("Nueva clave de acceso (mínimo 8 caracteres, no se muestra): ")
            if getpass.getpass("Repite la clave: ") != tok:
                print("ERROR: las claves no coinciden; no se cambió nada.", file=sys.stderr)
                return 5
        try:
            set_token(paths, tok)
        except ValueError as e:
            print(f"ERROR: {e}; no se cambió nada.", file=sys.stderr)
            return 5
        print(f"Clave guardada en {paths.token}. Si MexcSim está en ejecución, reinícialo para aplicarla.")
        return 0
    lock = acquire_lock(paths.lock)
    if lock is None:
        print(f"ERROR: ya hay una instancia de MexcSim usando {paths.data}. "
              f"Abre el dashboard existente o ciérrala antes de iniciar otra.", file=sys.stderr)
        return 3
    handler = RotatingFileHandler(paths.logs / "mexcsim.log", maxBytes=5 * 2**20, backupCount=5, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler, logging.StreamHandler()],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        cfg = SystemConfig.load(paths.system_config)
    except Exception as e:
        print(f"ERROR en {paths.system_config}: {e}", file=sys.stderr)
        return 2
    import uvicorn
    from .app import create_app
    app = create_app(paths, cfg)
    config = uvicorn.Config(app, host=cfg.host, port=cfg.port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)

    def shutdown():
        server.should_exit = True

    app.state.set_shutdown(shutdown)
    print(f"MexcSim escuchando en http://{cfg.host}:{cfg.port}  (datos: {paths.data})", flush=True)
    try:
        server.run()
    except OSError as e:
        print(f"ERROR al abrir el puerto {cfg.port}: {e}. ¿Otro programa usa ese puerto? Cámbialo en {paths.system_config}",
              file=sys.stderr)
        return 4
    finally:
        lock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
