"""Rutas, configuración del sistema y validación de parámetros del operador.

Dos tipos de configuración:
* Configuración del sistema (``config.json`` en la carpeta de datos): puerto,
  límites del universo, frecuencias. Tiene valores técnicos por defecto.
* Parámetros del operador (riesgo, política, aprendizaje): se guardan en la base
  de datos SOLO cuando el operador los elige explícitamente. No existen valores
  "recomendados"; mientras no se guarden, las operaciones no pueden iniciarse.
"""
from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field, asdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent


def cloud_mode() -> bool:
    """Modo nube (MEXCSIM_NUBE=1): escucha en 0.0.0.0 detrás del proxy HTTPS del proveedor.
    Solo se activa con la variable de entorno; en tu PC todo sigue limitado a 127.0.0.1."""
    return os.environ.get("MEXCSIM_NUBE", "").strip() == "1"


def default_data_dir() -> Path:
    env = os.environ.get("MEXCSIM_DATA_DIR")
    if env:
        return Path(env)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "MexcSim"


@dataclass
class Paths:
    data: Path

    @property
    def db(self) -> Path:
        return self.data / "db" / "mexcsim.db"

    @property
    def models(self) -> Path:
        return self.data / "models"

    @property
    def logs(self) -> Path:
        return self.data / "logs"

    @property
    def backups(self) -> Path:
        return self.data / "backups"

    @property
    def runs(self) -> Path:
        return self.data / "runs"

    @property
    def token(self) -> Path:
        return self.data / "auth_token.txt"

    @property
    def lock(self) -> Path:
        return self.data / "instance.lock"

    @property
    def instance(self) -> Path:
        return self.data / "instance.json"

    @property
    def system_config(self) -> Path:
        return self.data / "config.json"

    def ensure(self) -> None:
        for p in (self.data, self.db.parent, self.models, self.logs, self.backups, self.runs):
            p.mkdir(parents=True, exist_ok=True)


@dataclass
class SystemConfig:
    """Parámetros técnicos (no económicos). Editables en config.json."""
    host: str = "127.0.0.1"
    port: int = 8765
    quote_assets: list = field(default_factory=lambda: ["USDT"])
    max_observed_spot: int = 60
    max_observed_futures: int = 60
    catalog_refresh_s: int = 3600
    universe_refresh_s: int = 300
    spot_ticker_s: float = 3.0
    spot_24h_s: float = 60.0
    futures_rest_ticker_s: float = 3.0
    use_futures_ws: bool = True
    stale_ticker_s: float = 15.0
    kline_backfill_spot: int = 1000
    kline_backfill_futures: int = 1500
    spot_req_per_s: float = 8.0
    futures_req_per_s: float = 6.0
    http_timeout_s: float = 10.0
    http_retries: int = 3
    retention_decisions_wait_days: int = 3
    retention_ticker_snapshots_days: int = 14
    retention_klines_days: int = 60
    backup_keep: int = 7
    train_max_minutes: int = 20
    train_max_memory_mb: int = 1500
    train_threads: int = 1
    min_spread_bps_cap: float = 100.0
    min_quote_volume_24h: float = 100000.0
    max_book_age_ms: int = 5000

    @classmethod
    def load(cls, path: Path) -> "SystemConfig":
        cfg = cls()
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            for k, v in raw.items():
                if hasattr(cfg, k):
                    setattr(cfg, k, v)
        else:
            atomic_write_text(path, json.dumps(asdict(cfg), indent=2, ensure_ascii=False))
        if cloud_mode():
            cfg.host = "0.0.0.0"
            cfg.port = int(os.environ.get("PORT") or cfg.port)
            for k in ("max_observed_spot", "max_observed_futures"):
                v = os.environ.get("MEXCSIM_" + k.upper())
                if v:
                    setattr(cfg, k, int(v))
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if not (1 <= self.port <= 65535):
            raise ValueError("Puerto inválido en config.json")
        if self.host not in ("127.0.0.1", "localhost", "::1") and not (cloud_mode() and self.host == "0.0.0.0"):
            raise ValueError("Por seguridad el dashboard solo escucha en la máquina local (host 127.0.0.1)")
        for k in ("max_observed_spot", "max_observed_futures"):
            if not (0 <= getattr(self, k) <= 400):
                raise ValueError(f"{k} debe estar entre 0 y 400")
        if self.spot_req_per_s > 40 or self.futures_req_per_s > 9:
            raise ValueError("Frecuencia de consultas por encima de los límites públicos documentados de MEXC")


def atomic_write_text(path: Path, text: str) -> None:
    """Escribe a un archivo temporal y lo reemplaza atómicamente."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp{secrets.token_hex(4)}")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


MIN_TOKEN_LEN = 8


def validate_token(tok: str) -> str:
    tok = (tok or "").strip()
    if len(tok) < MIN_TOKEN_LEN:
        raise ValueError(f"La clave debe tener al menos {MIN_TOKEN_LEN} caracteres")
    if any(ch in tok for ch in "\r\n\t"):
        raise ValueError("La clave no puede contener saltos de línea ni tabuladores")
    return tok


def set_token(paths: Paths, tok: str) -> str:
    tok = validate_token(tok)
    atomic_write_text(paths.token, tok)
    return tok


def load_or_create_token(paths: Paths) -> str:
    """Clave del dashboard. El operador puede fijar la suya (mínimo 8 caracteres)
    con `python -m mexcsim --nueva-clave`. utf-8-sig tolera la marca BOM del Bloc de notas.
    En la nube la clave llega en la variable de entorno MEXCSIM_CLAVE (secreto del proveedor)."""
    env = os.environ.get("MEXCSIM_CLAVE")
    if env:
        return validate_token(env)
    if paths.token.exists():
        try:
            return validate_token(paths.token.read_text(encoding="utf-8-sig"))
        except ValueError:
            pass
    tok = secrets.token_urlsafe(32)
    atomic_write_text(paths.token, tok)
    return tok


# ---------------------------------------------------------------------------
# Parámetros del operador
# ---------------------------------------------------------------------------

RISK_FIELDS = {
    # nombre: (tipo, mínimo, máximo, descripción)
    "capital_inicial": ("dec", "1", "100000000", "Capital virtual total (USDT)"),
    "fraccion_spot": ("dec", "0", "1", "Parte del capital asignada a spot (el resto a futuros)"),
    "presupuesto_entrada": ("dec", "1", "10000000", "Exposición nominal máxima por entrada, costos incluidos (USDT)"),
    "max_posiciones": ("int", 1, 200, "Máximo global de posiciones simultáneas"),
    "stop_pct": ("dec", "0.05", "50", "Stop de pérdida, % desde la entrada"),
    "objetivo_pct": ("dec", "0.05", "200", "Objetivo de ganancia, % desde la entrada"),
    "max_minutos": ("int", 1, 100000, "Tiempo máximo de permanencia (minutos)"),
    "apalancamiento": ("int", 1, 125, "Apalancamiento en futuros (solo cambia el margen)"),
    "permitir_cortos": ("bool", None, None, "Permitir entradas cortas en futuros"),
    "limite_perdida_diaria": ("dec_opt", "0", "100000000", "Pérdida diaria máxima (USDT), vacío = sin límite"),
    "max_exposicion_instrumento": ("dec", "1", "100000000", "Exposición nominal máxima por instrumento (USDT)"),
    "max_exposicion_subyacente": ("dec", "1", "100000000", "Exposición nominal máxima por subyacente, sumando spot y futuros (USDT)"),
    "max_deslizamiento_pct": ("dec", "0.01", "5", "Deslizamiento máximo aceptado al ejecutar (%)"),
}

POLICY_FIELDS = {
    "politica": ("enum", ["reglas_tendencia_v1", "modelo", "hibrida"], None, "Política de decisión"),
    "mercados": ("enum", ["spot", "futuros", "ambos"], None, "Mercados donde se permiten entradas"),
    "enfriamiento_min": ("int", 0, 10000, "Minutos de espera tras cerrar en un instrumento"),
    "umbral_modelo": ("dec", "0.5", "0.99", "Probabilidad mínima del modelo para entrar"),
    "al_reabrir": ("enum", ["pausa_entradas", "reanudar", "detenido"], None,
                   "Estado de las operaciones al reabrir el sistema"),
}

ML_FIELDS = {
    "aprendizaje_auto": ("bool", None, None, "Entrenar automáticamente cuando haya datos suficientes"),
    "intervalo_entrenamiento_h": ("int", 1, 720, "Horas entre entrenamientos automáticos"),
    "publicacion_auto": ("bool", None, None, "Publicar candidatos que superen los controles"),
    "seleccion_auto": ("bool", None, None, "Seleccionar automáticamente el último modelo publicado"),
    "min_operaciones_prueba": ("int", 20, 100000, "Operaciones mínimas en el periodo de prueba"),
}


def validate_params(raw: dict, spec: dict) -> dict:
    """Valida y normaliza. Lanza ValueError con mensajes en español."""
    out = {}
    errors = []
    for key, (kind, lo, hi, desc) in spec.items():
        if key not in raw:
            errors.append(f"Falta '{desc}'")
            continue
        v = raw[key]
        if kind not in ("bool", "dec_opt") and (v is None or str(v).strip() == ""):
            errors.append(f"Falta '{desc}'")
            continue
        try:
            if kind == "bool":
                if not isinstance(v, bool):
                    raise ValueError
                out[key] = v
            elif kind == "int":
                iv = int(v)
                if str(iv) != str(v).strip() and not isinstance(v, int):
                    raise ValueError
                if not (lo <= iv <= hi):
                    errors.append(f"'{desc}' debe estar entre {lo} y {hi}")
                out[key] = iv
            elif kind in ("dec", "dec_opt"):
                if kind == "dec_opt" and (v is None or str(v).strip() == ""):
                    out[key] = None
                    continue
                dv = Decimal(str(v).strip())
                if not dv.is_finite() or dv < Decimal(lo) or dv > Decimal(hi):
                    errors.append(f"'{desc}' debe estar entre {lo} y {hi}")
                out[key] = str(dv)
            elif kind == "enum":
                if v not in lo:
                    errors.append(f"'{desc}' debe ser uno de: {', '.join(lo)}")
                out[key] = v
        except (ValueError, InvalidOperation, TypeError):
            errors.append(f"Valor inválido para '{desc}'")
    unknown = set(raw) - set(spec)
    if unknown:
        errors.append(f"Campos desconocidos: {', '.join(sorted(unknown))}")
    if spec is RISK_FIELDS and not errors:
        if Decimal(out["presupuesto_entrada"]) > Decimal(out["capital_inicial"]):
            errors.append("El presupuesto por entrada no puede superar el capital inicial")
        if Decimal(out["max_exposicion_subyacente"]) < Decimal(out["presupuesto_entrada"]):
            errors.append("La exposición máxima por subyacente debe permitir al menos una entrada")
        if Decimal(out["max_exposicion_instrumento"]) < Decimal(out["presupuesto_entrada"]):
            errors.append("La exposición máxima por instrumento debe permitir al menos una entrada")
    if errors:
        raise ValueError("; ".join(errors))
    return out
