"""Almacenamiento SQLite (modo WAL) con migraciones versionadas.

* Dinero y cantidades del simulador se guardan como TEXT decimal exacto.
* Velas y métricas analíticas se guardan como REAL (uso estadístico).
* Toda escritura relacionada (orden + ejecución + asiento contable) ocurre en
  una única transacción: o se aplica completa o no se aplica.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = [
    # --- meta y sesiones -----------------------------------------------------
    """CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, started_ts INTEGER NOT NULL, ended_ts INTEGER,
        end_kind TEXT, version TEXT, code_hash TEXT, pid INTEGER, gap_from_ts INTEGER, notes TEXT)""",
    """CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_ts INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS config_changes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, key TEXT NOT NULL,
        old_value TEXT, new_value TEXT, actor TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS activity (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, kind TEXT NOT NULL,
        level TEXT NOT NULL, message TEXT NOT NULL, data TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_activity_ts ON activity(ts)",
    # --- instrumentos y datos ------------------------------------------------
    """CREATE TABLE IF NOT EXISTS instruments (
        market TEXT NOT NULL, symbol TEXT NOT NULL, base TEXT NOT NULL, quote TEXT NOT NULL,
        status TEXT NOT NULL, tradable INTEGER NOT NULL, rules TEXT NOT NULL,
        first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL, removed_ts INTEGER,
        source TEXT NOT NULL, PRIMARY KEY (market, symbol))""",
    """CREATE TABLE IF NOT EXISTS instrument_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, market TEXT NOT NULL,
        symbol TEXT NOT NULL, event TEXT NOT NULL, detail TEXT)""",
    """CREATE TABLE IF NOT EXISTS tickers_latest (
        market TEXT NOT NULL, symbol TEXT NOT NULL, bid TEXT, ask TEXT, bid_qty TEXT, ask_qty TEXT,
        last TEXT, quote_volume_24h REAL, mark_price TEXT, index_price TEXT, funding_rate TEXT,
        market_ts INTEGER, recv_ts INTEGER NOT NULL, source TEXT NOT NULL, PRIMARY KEY (market, symbol))""",
    """CREATE TABLE IF NOT EXISTS ticker_snapshots (
        market TEXT NOT NULL, symbol TEXT NOT NULL, ts INTEGER NOT NULL, bid REAL, ask REAL,
        mark REAL, funding_rate REAL, PRIMARY KEY (market, symbol, ts))""",
    """CREATE TABLE IF NOT EXISTS klines (
        market TEXT NOT NULL, symbol TEXT NOT NULL, interval TEXT NOT NULL, open_time INTEGER NOT NULL,
        open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
        volume REAL NOT NULL, quote_volume REAL, recv_ts INTEGER NOT NULL, source TEXT NOT NULL,
        PRIMARY KEY (market, symbol, interval, open_time)) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS funding_latest (
        symbol TEXT PRIMARY KEY, rate TEXT NOT NULL, next_settle_ts INTEGER, cycle_h INTEGER,
        market_ts INTEGER, recv_ts INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS quality_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, market TEXT, symbol TEXT,
        kind TEXT NOT NULL, detail TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_quality_ts ON quality_events(ts)",
    """CREATE TABLE IF NOT EXISTS universe (
        market TEXT NOT NULL, symbol TEXT NOT NULL, state TEXT NOT NULL, reason TEXT,
        score REAL, quote_volume_24h REAL, spread_bps REAL, depth_usd REAL, min_notional TEXT,
        updated_ts INTEGER NOT NULL, PRIMARY KEY (market, symbol))""",
    # --- decisiones y simulación --------------------------------------------
    """CREATE TABLE IF NOT EXISTS decisions (
        id TEXT PRIMARY KEY, ts INTEGER NOT NULL, market TEXT NOT NULL, symbol TEXT NOT NULL,
        policy TEXT NOT NULL, model_version TEXT, action TEXT NOT NULL, reasons TEXT NOT NULL,
        inputs TEXT NOT NULL, params TEXT NOT NULL, outcome TEXT, order_id TEXT, candle_ts INTEGER)""",
    "CREATE INDEX IF NOT EXISTS ix_decisions_sym ON decisions(market, symbol, ts)",
    "CREATE INDEX IF NOT EXISTS ix_decisions_ts ON decisions(ts)",
    """CREATE TABLE IF NOT EXISTS orders (
        id TEXT PRIMARY KEY, decision_id TEXT, position_id INTEGER, market TEXT NOT NULL,
        symbol TEXT NOT NULL, side TEXT NOT NULL, intent TEXT NOT NULL, type TEXT NOT NULL,
        qty TEXT NOT NULL, limit_price TEXT, status TEXT NOT NULL, created_ts INTEGER NOT NULL,
        accepted_ts INTEGER, updated_ts INTEGER NOT NULL, filled_qty TEXT NOT NULL DEFAULT '0',
        avg_price TEXT, fee TEXT NOT NULL DEFAULT '0', reserved TEXT NOT NULL DEFAULT '0',
        reason TEXT, origin TEXT NOT NULL DEFAULT 'en_vivo')""",
    "CREATE INDEX IF NOT EXISTS ix_orders_status ON orders(status)",
    """CREATE TABLE IF NOT EXISTS order_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT NOT NULL, ts INTEGER NOT NULL,
        status TEXT NOT NULL, detail TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_order_events ON order_events(order_id)",
    """CREATE TABLE IF NOT EXISTS fills (
        id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT NOT NULL, seq INTEGER NOT NULL,
        ts INTEGER NOT NULL, market TEXT NOT NULL, symbol TEXT NOT NULL, side TEXT NOT NULL,
        price TEXT NOT NULL, qty TEXT NOT NULL, notional TEXT NOT NULL, fee TEXT NOT NULL,
        liquidity TEXT NOT NULL, evidence TEXT, origin TEXT NOT NULL DEFAULT 'en_vivo',
        UNIQUE(order_id, seq))""",
    """CREATE TABLE IF NOT EXISTS positions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, market TEXT NOT NULL, symbol TEXT NOT NULL,
        base TEXT NOT NULL, side TEXT NOT NULL, qty TEXT NOT NULL, contract_size TEXT,
        entry_price TEXT NOT NULL, cost_basis TEXT NOT NULL, margin TEXT NOT NULL DEFAULT '0',
        leverage INTEGER NOT NULL DEFAULT 1, stop_price TEXT, target_price TEXT,
        opened_ts INTEGER NOT NULL, max_hold_until INTEGER, status TEXT NOT NULL,
        closed_ts INTEGER, exit_reason TEXT, realized_pnl TEXT NOT NULL DEFAULT '0',
        fees TEXT NOT NULL DEFAULT '0', funding TEXT NOT NULL DEFAULT '0',
        entry_decision_id TEXT, exit_price TEXT, liq_price TEXT,
        entry_fees_open TEXT NOT NULL DEFAULT '0', exit_pending TEXT, qty_initial TEXT,
        proceeds TEXT NOT NULL DEFAULT '0')""",
    "CREATE INDEX IF NOT EXISTS ix_positions_status ON positions(status)",
    """CREATE TABLE IF NOT EXISTS funding_applied (
        position_id INTEGER NOT NULL, settle_ts INTEGER NOT NULL, rate TEXT NOT NULL,
        mark TEXT NOT NULL, amount TEXT NOT NULL, origin TEXT NOT NULL, ts INTEGER NOT NULL,
        PRIMARY KEY (position_id, settle_ts))""",
    """CREATE TABLE IF NOT EXISTS accounts (
        name TEXT PRIMARY KEY, cash TEXT NOT NULL, reserved TEXT NOT NULL, margin_used TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, account TEXT NOT NULL,
        kind TEXT NOT NULL, amount TEXT NOT NULL, ref TEXT, cash_after TEXT NOT NULL, note TEXT)""",
    """CREATE TABLE IF NOT EXISTS equity_curve (
        ts INTEGER PRIMARY KEY, equity TEXT NOT NULL, cash TEXT NOT NULL, positions_value TEXT NOT NULL,
        margin_used TEXT NOT NULL, unrealized TEXT NOT NULL, realized_cum TEXT NOT NULL,
        fees_cum TEXT NOT NULL, funding_cum TEXT NOT NULL, stale_positions INTEGER NOT NULL,
        drawdown TEXT NOT NULL, session_id INTEGER)""",
    # --- aprendizaje ---------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS models (
        version TEXT PRIMARY KEY, created_ts INTEGER NOT NULL, status TEXT NOT NULL, kind TEXT NOT NULL,
        spec TEXT NOT NULL, metrics TEXT, coverage TEXT, artifact_path TEXT, artifact_sha256 TEXT,
        reason TEXT, selected_ts INTEGER)""",
    """CREATE TABLE IF NOT EXISTS training_runs (
        id TEXT PRIMARY KEY, started_ts INTEGER NOT NULL, ended_ts INTEGER, status TEXT NOT NULL,
        pid INTEGER, message TEXT, version TEXT, trigger TEXT)""",
    """CREATE TABLE IF NOT EXISTS predictions (
        id TEXT PRIMARY KEY, ts INTEGER NOT NULL, model_version TEXT NOT NULL, market TEXT NOT NULL,
        symbol TEXT NOT NULL, candle_ts INTEGER NOT NULL, horizon_min INTEGER NOT NULL,
        prob_up REAL NOT NULL, target_ts INTEGER NOT NULL, label INTEGER, realized_return REAL,
        resolved_ts INTEGER)""",
    "CREATE INDEX IF NOT EXISTS ix_pred_unresolved ON predictions(resolved_ts, target_ts)",
]


def now_ms() -> int:
    return int(time.time() * 1000)


class Database:
    """Conexión única protegida por un candado (un solo escritor en el proceso)."""

    def __init__(self, path: Path, readonly: bool = False):
        self.path = Path(path)
        self.lock = threading.RLock()
        if readonly:
            uri = f"file:{self.path.as_posix()}?mode=ro"
            self.conn = sqlite3.connect(uri, uri=True, check_same_thread=False, timeout=30)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30,
                                        isolation_level=None)
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=FULL")
            self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.row_factory = sqlite3.Row
        self._in_tx = 0

    # -- utilidades -----------------------------------------------------------
    def migrate(self) -> None:
        with self.tx():
            for stmt in SCHEMA:
                self.conn.execute(stmt)
            cur = self.get_meta("schema_version")
            if cur is None:
                self.set_meta("schema_version", str(SCHEMA_VERSION))
            elif int(cur) > SCHEMA_VERSION:
                raise RuntimeError(f"La base de datos tiene un esquema más nuevo ({cur}) que este código ({SCHEMA_VERSION})")

    @contextmanager
    def tx(self):
        """Transacción atómica reentrante (BEGIN IMMEDIATE)."""
        with self.lock:
            if self._in_tx:
                self._in_tx += 1
                try:
                    yield self.conn
                finally:
                    self._in_tx -= 1
                return
            self.conn.execute("BEGIN IMMEDIATE")
            self._in_tx = 1
            try:
                yield self.conn
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            finally:
                self._in_tx = 0

    def execute(self, sql: str, params=()):
        with self.lock:
            return self.conn.execute(sql, params)

    def executemany(self, sql: str, seq):
        with self.lock:
            if self._in_tx:
                return self.conn.executemany(sql, seq)
            with self.tx():
                return self.conn.executemany(sql, seq)

    def query(self, sql: str, params=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params=()) -> dict | None:
        with self.lock:
            r = self.conn.execute(sql, params).fetchone()
            return dict(r) if r else None

    def scalar(self, sql: str, params=()):
        with self.lock:
            r = self.conn.execute(sql, params).fetchone()
            return r[0] if r else None

    def get_meta(self, key: str):
        return self.scalar("SELECT value FROM meta WHERE key=?", (key,))

    def set_meta(self, key: str, value: str) -> None:
        self.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, value))

    def get_setting(self, key: str):
        v = self.scalar("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(v) if v is not None else None

    def set_setting(self, key: str, value, actor: str = "operador") -> None:
        with self.tx():
            old = self.scalar("SELECT value FROM settings WHERE key=?", (key,))
            new = json.dumps(value, ensure_ascii=False, sort_keys=True)
            if old == new:
                return
            self.execute("INSERT INTO settings(key,value,updated_ts) VALUES(?,?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_ts=excluded.updated_ts",
                         (key, new, now_ms()))
            self.execute("INSERT INTO config_changes(ts,key,old_value,new_value,actor) VALUES(?,?,?,?,?)",
                         (now_ms(), key, old, new, actor))

    def log(self, kind: str, message: str, level: str = "info", data=None) -> None:
        self.execute("INSERT INTO activity(ts,kind,level,message,data) VALUES(?,?,?,?,?)",
                     (now_ms(), kind, level, message,
                      json.dumps(data, ensure_ascii=False, default=str) if data is not None else None))

    def quality(self, kind: str, detail: str, market: str | None = None, symbol: str | None = None) -> None:
        self.execute("INSERT INTO quality_events(ts,market,symbol,kind,detail) VALUES(?,?,?,?,?)",
                     (now_ms(), market, symbol, kind, detail))

    def integrity_check(self) -> str:
        return self.scalar("PRAGMA quick_check")

    def checkpoint(self) -> None:
        with self.lock:
            self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def backup_to(self, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        with self.lock:
            target = sqlite3.connect(str(tmp))
            try:
                self.conn.backup(target)
            finally:
                target.close()
        tmp.replace(dest)

    def close(self) -> None:
        with self.lock:
            try:
                self.conn.close()
            except Exception:
                pass
