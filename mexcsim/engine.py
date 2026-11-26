"""Motor: orquesta observación, universo, decisiones, simulación, contabilidad y
aprendizaje. Corre en el mismo bucle asyncio que la API del dashboard.

Estados independientes:
* observación  (activa / detenida): catálogos, velas, universo, decisiones.
* aprendizaje  (activo / detenido): pronósticos, seguimiento, entrenamiento automático.
* operaciones  (inactivas / activas / pausa_entradas / cierre_preparado).

Mientras el proceso está encendido, las SALIDAS de posiciones abiertas (stop,
objetivo, tiempo, reversión, liquidación aproximada) se gestionan en cualquier
estado de operaciones. Con el proceso apagado, nada se gestiona: los stops son
locales y simulados, no órdenes alojadas en MEXC.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import subprocess
import time
from collections import deque
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import numpy as np

from . import __version__
from .accounting import record_equity, valuation
from .config import PROJECT_DIR, Paths, SystemConfig, POLICY_FIELDS, RISK_FIELDS, ML_FIELDS
from .db import Database, now_ms
from .mexc import FUT_WS, DataFormatError, MexcClient
from .ml.manager import ModelManager
from .risk import check_entry, min_entry_cost, size_entry
from .simulator import Broker, D, D0, SimError, fmt
from .strategy import (RULE_PARAMS, decision_id, exit_signal, indicators, model_signal, rule_signal,
                       spread_bps)

log = logging.getLogger("mexcsim.engine")

TRADING_STATES = ("inactivas", "activas", "pausa_entradas", "cierre_preparado")


def code_fingerprint() -> dict:
    h = hashlib.sha256()
    for p in sorted((PROJECT_DIR / "mexcsim").rglob("*")):
        if p.suffix in (".py", ".js", ".html", ".css") and p.is_file():
            h.update(p.relative_to(PROJECT_DIR).as_posix().encode())
            h.update(p.read_bytes())
    commit = None
    try:
        git = "git"
        for cand in (r"C:\Program Files\Git\cmd\git.exe",):
            if Path(cand).exists():
                git = cand
        r = subprocess.run([git, "rev-parse", "--short", "HEAD"], cwd=str(PROJECT_DIR), capture_output=True,
                           text=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode == 0:
            commit = r.stdout.strip()
        r2 = subprocess.run([git, "status", "--porcelain", "--", "mexcsim"], cwd=str(PROJECT_DIR), capture_output=True,
                            text=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        dirty = bool(r2.stdout.strip()) if r2.returncode == 0 else None
    except Exception:
        dirty = None
    return {"version": __version__, "commit": commit, "cambios_sin_commit": dirty, "huella_codigo": h.hexdigest()[:12]}


class Engine:
    def __init__(self, paths: Paths, cfg: SystemConfig, db: Database, client: MexcClient | None = None,
                 fixture_mode: bool = False):
        self.paths = paths
        self.cfg = cfg
        self.db = db
        self.fixture_mode = fixture_mode
        self.client = client or MexcClient(cfg.http_timeout_s, cfg.http_retries, cfg.spot_req_per_s,
                                           cfg.futures_req_per_s, on_event=self._client_event)
        self.broker = Broker(db)
        self.models = ModelManager(db, paths.models, paths.runs, cfg)
        self.px: dict[tuple, dict] = {}
        self.instruments: dict[tuple, dict] = {}
        self.candles: dict[tuple, deque] = {}
        self.last_kline_fetch: dict[tuple, float] = {}
        self.watch: set[tuple] = set()
        self.depth_stats: dict[tuple, dict] = {}
        self.tasks: list[asyncio.Task] = []
        self.health: dict[str, dict] = {}
        self.ws_state = {"conectado": False, "desde": None, "reconexiones": 0, "ultimo_mensaje": None}
        self.session_id: int | None = None
        self.started_ts = now_ms()
        self.version = code_fingerprint()
        self.exit_attempts: dict[int, float] = {}
        self.depth_cursor = 0
        self.stopping = False
        self.observing = False
        self.learning = False
        self.trading = "inactivas"
        self.last_universe_ts = 0
        self.vol_ready = {"spot": 0, "futuros": 0}
        self.quality_counts: dict[str, int] = {}
        self.last_auto_train = 0.0

    # =================================================================== util
    def _client_event(self, kind, detail, market=None):
        self.quality_counts[kind] = self.quality_counts.get(kind, 0) + 1
        try:
            self.db.quality(kind, detail, market)
        except Exception:
            pass

    def settings(self) -> dict:
        return {"riesgo": self.db.get_setting("riesgo"), "politica": self.db.get_setting("politica"),
                "aprendizaje": self.db.get_setting("aprendizaje")}

    def _persist_states(self) -> None:
        self.db.set_setting("estado_motor", {"observacion": self.observing, "aprendizaje": self.learning,
                                             "operaciones": self.trading}, actor="motor")

    def price(self, market, symbol) -> dict | None:
        return self.px.get((market, symbol))

    def fresh(self, market, symbol, max_age_ms=None) -> bool:
        p = self.px.get((market, symbol))
        return bool(p and p.get("bid") and p.get("ask") and
                    now_ms() - p["recv_ts"] <= (max_age_ms or self.cfg.stale_ticker_s * 1000))

    def server_now(self, market: str) -> int:
        return now_ms() + (self.client.clock_offset_ms.get(market) or 0)

    # ============================================================ arranque
    async def start(self) -> None:
        ic = self.db.integrity_check()
        if ic != "ok":
            self.db.log("estado", f"Comprobación de integridad SQLite: {ic}", "error")
        prev = self.db.one("SELECT * FROM sessions ORDER BY id DESC LIMIT 1")
        gap_from = None
        if prev:
            gap_from = prev["ended_ts"] or self.db.scalar("SELECT MAX(ts) FROM equity_curve") or prev["started_ts"]
            if not prev["ended_ts"]:
                self.db.execute("UPDATE sessions SET ended_ts=?, end_kind='interrumpida' WHERE id=?", (gap_from, prev["id"]))
                self.db.log("estado", "La sesión anterior terminó sin cierre ordenado (interrupción)", "warn")
        cur = self.db.execute("INSERT INTO sessions(started_ts,version,code_hash,pid,gap_from_ts) VALUES(?,?,?,?,?)",
                              (self.started_ts, __version__, self.version["huella_codigo"], os.getpid(), gap_from))
        self.session_id = cur.lastrowid
        if gap_from:
            mins = (self.started_ts - gap_from) / 60000
            self.db.log("estado", f"Hueco de {mins:.1f} min sin proceso: durante ese tiempo no se gestionaron stops, "
                                  f"salidas ni observación", "warn", {"desde": gap_from, "hasta": self.started_ts})
        rep = self.broker.reconcile_on_start()
        self.db.log("estado", "Conciliación al iniciar", "info" if not rep["diferencias_libro_mayor"] else "error", rep)
        self._load_instruments()
        self._load_candles()
        self.models.load_selected()
        # Restaurar estados según la configuración del operador
        st = self.db.get_setting("estado_motor") or {}
        pol = self.db.get_setting("politica") or {}
        self.observing = bool(st.get("observacion", False))
        self.learning = bool(st.get("aprendizaje", False))
        prev_trading = st.get("operaciones", "inactivas")
        mode = pol.get("al_reabrir", "pausa_entradas")
        if prev_trading in ("activas", "pausa_entradas"):
            self.trading = {"reanudar": prev_trading, "pausa_entradas": "pausa_entradas", "detenido": "inactivas"}.get(mode, "pausa_entradas")
            if self.trading == "activas" and not self.observing:
                self.trading = "pausa_entradas"
        else:
            self.trading = "inactivas"
        self.db.log("estado", f"Sistema iniciado v{__version__} ({self.version['commit'] or 'sin commit'}, huella "
                              f"{self.version['huella_codigo']}). Observación={'sí' if self.observing else 'no'}, "
                              f"aprendizaje={'sí' if self.learning else 'no'}, operaciones={self.trading} "
                              f"(estado previo: {prev_trading}, al reabrir: {mode})")
        self._persist_states()
        if self.fixture_mode:
            return
        self.tasks = [asyncio.create_task(self._loop(n, f, i), name=n) for n, f, i in (
            ("reloj", self.t_clock, 300), ("catalogo", self.t_catalog, self.cfg.catalog_refresh_s),
            ("precios_spot", self.t_spot_prices, self.cfg.spot_ticker_s),
            ("volumen_spot", self.t_spot_24h, self.cfg.spot_24h_s),
            ("precios_futuros", self.t_fut_prices, self.cfg.futures_rest_ticker_s),
            ("universo", self.t_universe, 20), ("velas", self.t_klines, 1.0),
            ("profundidad", self.t_depth_scoring, 3.0), ("gestion", self.t_manage, 1.0),
            ("funding", self.t_funding, 30), ("patrimonio", self.t_equity, 60),
            ("aprendizaje", self.t_ml, 10), ("mantenimiento", self.t_maintenance, 3600),
            ("persistencia_precios", self.t_persist_prices, 15), ("reconstruccion", self.t_gap_reconcile, 86400 * 365),
        )]
        if self.cfg.use_futures_ws:
            self.tasks.append(asyncio.create_task(self.t_fut_ws(), name="ws_futuros"))

    async def _loop(self, name, fn, interval):
        h = self.health.setdefault(name, {"ok": 0, "errores": 0, "ultimo_ok": None, "ultimo_error": None, "intervalo_s": interval})
        backoff = 1.0
        while not self.stopping:
            t0 = time.monotonic()
            try:
                await fn()
                h["ok"] += 1
                h["ultimo_ok"] = now_ms()
                backoff = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as e:
                h["errores"] += 1
                h["ultimo_error"] = f"{type(e).__name__}: {e}"[:300]
                h["ultimo_error_ts"] = now_ms()
                if h["errores"] % 20 == 1:
                    self.db.log("error", f"Tarea {name}: {h['ultimo_error']}", "error")
                log.exception("tarea %s", name)
                await asyncio.sleep(min(backoff, 60))
                backoff *= 2
                continue
            await asyncio.sleep(max(0.05, interval - (time.monotonic() - t0)))

    async def stop(self, clean: bool = True) -> None:
        self.stopping = True
        if self.models.proc:
            self.models.stop_training("Cierre del sistema")
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        try:
            await self._equity_point()
        except Exception:
            pass
        self._persist_states()
        self.db.execute("UPDATE sessions SET ended_ts=?, end_kind=? WHERE id=?",
                        (now_ms(), "ordenado" if clean else "forzado", self.session_id))
        self.db.log("estado", "Cierre ordenado del motor" if clean else "Cierre forzado del motor")
        self.db.checkpoint()
        await self.client.close()

    # ============================================================ controles
    def control(self, action: str, actor: str = "operador") -> dict:
        s = self.settings()
        msg = None
        if action == "observacion_iniciar":
            self.observing = True
            msg = "Observación iniciada"
        elif action == "observacion_detener":
            if self.trading == "activas":
                raise ValueError("Pausa las entradas antes de detener la observación")
            self.observing = False
            msg = "Observación detenida (se siguen vigilando los instrumentos con posiciones abiertas)"
        elif action == "aprendizaje_iniciar":
            self.learning = True
            msg = "Aprendizaje activo (pronósticos, seguimiento y entrenamiento automático si está configurado)"
        elif action == "aprendizaje_detener":
            self.learning = False
            msg = "Aprendizaje detenido"
        elif action == "operaciones_iniciar":
            missing = [k for k in ("riesgo", "politica") if not s[k]]
            if missing:
                raise ValueError("Guarda primero los parámetros de " + " y ".join(missing))
            if not self.broker.accounts_exist():
                raise ValueError("Guarda primero el capital virtual")
            if not self.observing:
                raise ValueError("Inicia la observación antes de operar")
            if s["politica"]["politica"] in ("modelo", "hibrida") and not self.models.selected:
                raise ValueError("La política elegida requiere un modelo seleccionado")
            self.trading = "activas"
            msg = f"Operaciones simuladas activas con la política {s['politica']['politica']}"
        elif action == "entradas_pausar":
            if self.trading not in ("activas",):
                raise ValueError("Las operaciones no están activas")
            self.trading = "pausa_entradas"
            msg = "Entradas pausadas; las salidas siguen gestionándose"
        elif action == "entradas_reanudar":
            if self.trading not in ("pausa_entradas", "cierre_preparado"):
                raise ValueError("No hay pausa que reanudar")
            return self.control("operaciones_iniciar", actor)
        elif action == "operaciones_detener":
            self.trading = "inactivas"
            msg = "Operaciones inactivas: sin nuevas entradas (las posiciones abiertas mantienen gestión de salidas)"
        elif action == "preparar_cierre":
            self.trading = "cierre_preparado"
            cancelled = 0
            for o in self.broker.pending_orders():
                if o["intent"] == "apertura":
                    self.broker.cancel_order(o["id"], "Preparación de cierre")
                    cancelled += 1
            self.db.checkpoint()
            n = len(self.broker.open_positions())
            msg = (f"Cierre preparado: entradas detenidas, {cancelled} órdenes de entrada canceladas, datos persistidos. "
                   f"{n} posiciones abiertas: al apagar NO se gestionarán sus stops hasta reabrir")
        else:
            raise ValueError(f"Acción desconocida: {action}")
        self._persist_states()
        self.db.log("control", msg, data={"accion": action, "actor": actor})
        return {"ok": True, "mensaje": msg, "estados": self.states()}

    def states(self) -> dict:
        return {"observacion": self.observing, "aprendizaje": self.learning, "operaciones": self.trading,
                "entrenamiento": self.models.state()}

    # =========================================================== catálogo
    def _load_instruments(self) -> None:
        for r in self.db.query("SELECT * FROM instruments WHERE removed_ts IS NULL"):
            r["rules"] = json.loads(r["rules"])
            self.instruments[(r["market"], r["symbol"])] = r

    def _load_candles(self) -> None:
        syms = self.db.query("SELECT market, symbol FROM universe WHERE state='observado'")
        syms += [{"market": p["market"], "symbol": p["symbol"]} for p in self.broker.open_positions()]
        for s in syms:
            self._candles_from_db(s["market"], s["symbol"])
        self.watch = {(s["market"], s["symbol"]) for s in syms}

    def _candles_from_db(self, market, symbol):
        rows = self.db.query("SELECT open_time,close,volume,high,low FROM klines WHERE market=? AND symbol=? AND interval='1m' "
                             "ORDER BY open_time DESC LIMIT 400", (market, symbol))
        dq = deque(maxlen=400)
        for r in reversed(rows):
            dq.append((r["open_time"], r["close"], r["volume"], r["high"], r["low"]))
        self.candles[(market, symbol)] = dq
        return dq

    async def t_clock(self):
        for m in ("spot", "futuros"):
            off = await self.client.sync_clock(m)
            if abs(off) > 1000:
                self.db.quality("reloj", f"Diferencia de reloj local vs MEXC {m}: {off} ms (se compensa)", m)

    async def t_catalog(self):
        for market, fn in (("spot", self.client.spot_catalog), ("futuros", self.client.futures_catalog)):
            items = await fn()
            if len(items) < 10:
                raise DataFormatError(f"Catálogo {market} sospechosamente corto ({len(items)})")
            self.apply_catalog(market, items)

    def apply_catalog(self, market: str, items: list[dict], source: str = "mexc") -> dict:
        ts = now_ms()
        seen = set()
        stats = {"nuevos": 0, "cambios": 0, "retirados": 0}
        with self.db.tx():
            existing = {r["symbol"]: r for r in self.db.query("SELECT * FROM instruments WHERE market=?", (market,))}
            for it in items:
                seen.add(it["symbol"])
                rules = json.dumps(it["rules"], sort_keys=True)
                ex = existing.get(it["symbol"])
                if not ex:
                    self.db.execute("INSERT INTO instruments(market,symbol,base,quote,status,tradable,rules,first_seen,last_seen,source)"
                                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                                    (market, it["symbol"], it["base"], it["quote"], it["status"], int(it["tradable"]),
                                     rules, ts, ts, source))
                    if existing:
                        self.db.execute("INSERT INTO instrument_events(ts,market,symbol,event,detail) VALUES(?,?,?,?,?)",
                                        (ts, market, it["symbol"], "nuevo", None))
                    stats["nuevos"] += 1
                else:
                    if ex["status"] != it["status"] or bool(ex["tradable"]) != it["tradable"] or ex["removed_ts"]:
                        self.db.execute("INSERT INTO instrument_events(ts,market,symbol,event,detail) VALUES(?,?,?,?,?)",
                                        (ts, market, it["symbol"], "cambio_estado",
                                         f"{ex['status']}/{ex['tradable']} → {it['status']}/{int(it['tradable'])}"))
                        stats["cambios"] += 1
                    self.db.execute("UPDATE instruments SET status=?, tradable=?, rules=?, last_seen=?, removed_ts=NULL, "
                                    "base=?, quote=? WHERE market=? AND symbol=?",
                                    (it["status"], int(it["tradable"]), rules, ts, it["base"], it["quote"], market, it["symbol"]))
                self.instruments[(market, it["symbol"])] = {**it, "rules": it["rules"]}
            for sym, ex in existing.items():
                if sym not in seen and not ex["removed_ts"]:
                    self.db.execute("UPDATE instruments SET removed_ts=?, tradable=0 WHERE market=? AND symbol=?", (ts, market, sym))
                    self.db.execute("INSERT INTO instrument_events(ts,market,symbol,event,detail) VALUES(?,?,?,?,?)",
                                    (ts, market, sym, "retirado", "Ya no aparece en el catálogo"))
                    self.instruments.pop((market, sym), None)
                    stats["retirados"] += 1
        if stats["retirados"] or stats["cambios"]:
            self.db.log("datos", f"Catálogo {market}: {stats}")
        return stats

    # ============================================================= precios
    def _merge_px(self, t: dict) -> None:
        key = (t["market"], t["symbol"])
        cur = self.px.get(key, {})
        cur.update({k: v for k, v in t.items() if v is not None and k not in ("market", "symbol")})
        if t.get("mark_price"):
            cur["mark"] = t["mark_price"]
        self.px[key] = cur

    async def t_spot_prices(self):
        if not self._need_prices():
            return
        for t in await self.client.spot_book_tickers():
            self._merge_px(t)

    async def t_spot_24h(self):
        if not self._need_prices():
            return
        n = 0
        for t in await self.client.spot_24h():
            cur = self.px.get(("spot", t["symbol"]))
            if cur is not None:
                cur["quote_volume_24h"] = t["quote_volume_24h"]
                cur["last"] = t["last"]
                cur["market_ts"] = t["market_ts"]
                n += 1
        if n and not self.vol_ready["spot"]:
            self.vol_ready["spot"] = now_ms()

    async def t_fut_prices(self):
        if not self._need_prices():
            return
        ts = await self.client.futures_tickers()
        for t in ts:
            self._merge_px(t)
        if ts and not self.vol_ready["futuros"]:
            self.vol_ready["futuros"] = now_ms()

    def _need_prices(self) -> bool:
        return self.observing or bool(self.watch_positions())

    def watch_positions(self) -> set:
        return {(p["market"], p["symbol"]) for p in self.broker.open_positions()}

    async def t_fut_ws(self):
        """WebSocket de futuros: precio justo / último a ~1 s. Precios ejecutables (bid/ask) por REST."""
        import websockets
        delay = 1.0
        while not self.stopping:
            if not self._need_prices():
                await asyncio.sleep(5)
                continue
            try:
                async with websockets.connect(FUT_WS, open_timeout=10, ping_interval=None, max_size=2**23) as ws:
                    await ws.send(json.dumps({"method": "sub.tickers", "param": {}}))
                    self.ws_state.update({"conectado": True, "desde": now_ms()})
                    delay = 1.0
                    last_ping = time.monotonic()
                    while not self.stopping:
                        if time.monotonic() - last_ping > 15:
                            await ws.send(json.dumps({"method": "ping"}))
                            last_ping = time.monotonic()
                        raw = await asyncio.wait_for(ws.recv(), timeout=30)
                        m = json.loads(raw)
                        self.ws_state["ultimo_mensaje"] = now_ms()
                        if m.get("channel") == "push.tickers" and isinstance(m.get("data"), list):
                            recv = now_ms()
                            for t in m["data"]:
                                key = ("futuros", t.get("symbol"))
                                cur = self.px.get(key)
                                if cur is not None and t.get("fairPrice") is not None:
                                    cur["mark"] = str(t["fairPrice"])
                                    cur["last"] = str(t.get("lastPrice"))
                                    cur["mark_ts"] = recv
                                    cur["mark_src"] = "ws"
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.ws_state["conectado"] = False
                self.ws_state["reconexiones"] += 1
                self.db.quality("desconexion", f"WebSocket futuros: {type(e).__name__}: {str(e)[:150]}", "futuros")
                await asyncio.sleep(delay + np.random.uniform(0, delay / 2))
                delay = min(delay * 2, 60)

    async def t_persist_prices(self):
        keys = self.watch | self.watch_positions()
        rows = []
        snap = []
        ts_min = (now_ms() // 60000) * 60000
        for k in keys:
            p = self.px.get(k)
            if not p or not p.get("bid"):
                continue
            rows.append((k[0], k[1], p.get("bid"), p.get("ask"), p.get("bid_qty"), p.get("ask_qty"), p.get("last"),
                         p.get("quote_volume_24h"), p.get("mark"), p.get("index_price"), p.get("funding_rate"),
                         p.get("market_ts"), p["recv_ts"], p.get("source", "?")))
            snap.append((k[0], k[1], ts_min, float(p["bid"]), float(p["ask"]),
                         float(p["mark"]) if p.get("mark") else None,
                         float(p["funding_rate"]) if p.get("funding_rate") else None))
            age = now_ms() - p["recv_ts"]
            if age > self.cfg.stale_ticker_s * 1000 * 4:
                self.db.quality("atrasado", f"Precio con {age / 1000:.0f} s de antigüedad", k[0], k[1])
        if rows:
            self.db.executemany("INSERT INTO tickers_latest VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(market,symbol) DO UPDATE SET "
                                "bid=excluded.bid, ask=excluded.ask, bid_qty=excluded.bid_qty, ask_qty=excluded.ask_qty, "
                                "last=excluded.last, quote_volume_24h=excluded.quote_volume_24h, mark_price=excluded.mark_price, "
                                "index_price=excluded.index_price, funding_rate=excluded.funding_rate, market_ts=excluded.market_ts, "
                                "recv_ts=excluded.recv_ts, source=excluded.source", rows)
            self.db.executemany("INSERT OR IGNORE INTO ticker_snapshots VALUES(?,?,?,?,?,?,?)", snap)

    # ============================================================ universo
    async def t_universe(self):
        if not self.observing:
            self.watch = self.watch_positions()
            return
        # Requiere catálogo, precios y volumen 24 h de ambos mercados antes de seleccionar
        if not self.instruments or not all(self.vol_ready.values()):
            return
        stale = now_ms() - self.last_universe_ts >= self.cfg.universe_refresh_s * 1000
        if stale or not self.watch or self.last_universe_ts < max(self.vol_ready.values()):
            self.refresh_universe()

    def refresh_universe(self) -> dict:
        risk = self.db.get_setting("riesgo")
        budget = D(risk["presupuesto_entrada"]) if risk else None
        ts = now_ms()
        rows = []
        selected = set()
        open_keys = self.watch_positions()
        counts = {}
        for market, limit in (("spot", self.cfg.max_observed_spot), ("futuros", self.cfg.max_observed_futures)):
            cands = []
            for (m, sym), ins in self.instruments.items():
                if m != market:
                    continue
                reason = None
                px = self.px.get((m, sym))
                sp = spread_bps(float(px["bid"]), float(px["ask"])) if px and px.get("bid") and px.get("ask") else None
                vol = float(px.get("quote_volume_24h") or 0) if px else 0.0
                min_cost = None
                if ins["quote"] not in self.cfg.quote_assets:
                    reason = f"Moneda de cotización {ins['quote']} fuera de {self.cfg.quote_assets}"
                elif not ins["tradable"]:
                    r_ = ins["rules"]
                    if m == "spot" and not r_.get("spot_allowed", True):
                        reason = "MEXC no permite operar este par spot (isSpotTradingAllowed=false)"
                    elif m == "spot" and r_.get("trade_side_type", 1) != 1:
                        reason = f"MEXC restringe el lado de negociación (tradeSideType={r_.get('trade_side_type')})"
                    elif m == "futuros" and not r_.get("api_allowed", True):
                        reason = "Contrato no disponible por API en MEXC (apiAllowed=false)"
                    else:
                        reason = f"Suspendido o no operable según MEXC (estado {ins['status']})"
                elif not px or not px.get("bid") or float(px["bid"]) <= 0:
                    reason = "Sin cotización de compra/venta"
                elif sp is None or sp > self.cfg.min_spread_bps_cap:
                    reason = f"Spread {sp if sp is None else round(sp, 1)} pb superior a {self.cfg.min_spread_bps_cap}"
                elif vol < self.cfg.min_quote_volume_24h:
                    reason = f"Volumen 24 h {vol:,.0f} USDT inferior a {self.cfg.min_quote_volume_24h:,.0f}"
                else:
                    min_cost = min_entry_cost(m, ins["rules"], D(px["ask"]))
                    if budget is not None and min_cost > budget:
                        reason = f"Mínimo del instrumento {fmt(min_cost.quantize(Decimal('0.01')))} USDT excede el presupuesto por entrada"
                depth = self.depth_stats.get((m, sym), {}).get("depth_usd")
                score = None
                if reason is None:
                    score = math.log10(max(vol, 1)) - sp / 10.0 + (math.log10(depth) / 2 if depth else 0)
                cands.append([m, sym, reason, score, vol, sp, depth, fmt(min_cost) if min_cost is not None else None])
            eligible = sorted([c for c in cands if c[2] is None], key=lambda c: -c[3])
            for rank, c in enumerate(eligible, start=1):
                if rank <= limit:
                    selected.add((c[0], c[1]))
                else:
                    c[2] = f"Fuera del límite de observación de {market} ({limit}); puesto {rank}"
            for c in cands:
                key = (c[0], c[1])
                if key in open_keys:
                    state, reason = "observado", "Posición abierta (vigilancia permanente)"
                    selected.add(key)
                elif key in selected:
                    state, reason = "observado", None
                else:
                    state, reason = "descartado", c[2]
                rows.append((c[0], c[1], state, reason, c[3], c[4], c[5], c[6], c[7], ts))
            counts[market] = {"descubiertos": len(cands), "observados": sum(1 for c in cands if (c[0], c[1]) in selected)}
        with self.db.tx():
            self.db.execute("DELETE FROM universe")
            self.db.executemany("INSERT INTO universe(market,symbol,state,reason,score,quote_volume_24h,spread_bps,depth_usd,"
                                "min_notional,updated_ts) VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
        added = selected - self.watch
        removed = self.watch - selected
        for k in added:
            if k not in self.candles:
                self._candles_from_db(*k)
        self.watch = selected
        self.last_universe_ts = ts
        if added or removed:
            self.db.log("universo", f"Universo actualizado: +{len(added)} / −{len(removed)} instrumentos", data=counts)
        return counts

    async def t_depth_scoring(self):
        """Muestreo rotativo de profundidad (±0,5 %) para puntuar liquidez."""
        if not self.observing:
            return
        keys = sorted(self.watch)
        if not keys:
            return
        k = keys[self.depth_cursor % len(keys)]
        self.depth_cursor += 1
        book = await self.client.depth(k[0], k[1], 20)
        ins = self.instruments.get(k)
        if not ins or not book["bids"] or not book["asks"]:
            return
        cs = D(ins["rules"].get("contract_size", 1)) if k[0] == "futuros" else Decimal(1)
        mid = (book["bids"][0][0] + book["asks"][0][0]) / 2
        lo, hi = mid * Decimal("0.995"), mid * Decimal("1.005")
        d = sum((p * q * cs for p, q in book["bids"] if p >= lo), D0) + sum((p * q * cs for p, q in book["asks"] if p <= hi), D0)
        self.depth_stats[k] = {"depth_usd": float(d), "ts": now_ms()}

    # ============================================================== velas
    async def t_klines(self):
        keys = self.watch | self.watch_positions()
        if not keys:
            return
        due = []
        for k in keys:
            dq = self.candles.get(k)
            last = dq[-1][0] if dq else None
            srv = self.server_now(k[0])
            if last is None or srv >= last + 120_000 + 2_000:
                lf = self.last_kline_fetch.get(k, 0)
                if time.monotonic() - lf > (20 if last else 60):
                    due.append((last or 0, k))
        due.sort()
        by_market = {"spot": [], "futuros": []}
        for _, k in due:
            by_market[k[0]].append(k)
        await asyncio.gather(*(self._fetch_klines_batch(v[:8]) for v in by_market.values() if v))

    async def _fetch_klines_batch(self, keys):
        for k in keys:
            self.last_kline_fetch[k] = time.monotonic()
            try:
                new = await self.fetch_klines(*k)
            except (ConnectionError, DataFormatError) as e:
                self.db.quality("velas", str(e)[:200], *k)
                continue
            if new and self.observing:
                try:
                    await self.evaluate(*k)
                except Exception as e:
                    self.db.log("error", f"Evaluación {k}: {type(e).__name__}: {e}", "error")

    async def fetch_klines(self, market, symbol) -> int:
        dq = self.candles.get((market, symbol))
        if dq is None:
            dq = self._candles_from_db(market, symbol)
        last = dq[-1][0] if dq else None
        if last is None:
            n = self.cfg.kline_backfill_spot if market == "spot" else self.cfg.kline_backfill_futures
            start = self.server_now(market) - n * 60_000
            ks = await self.client.klines(market, symbol, "1m", start_ms=start, limit=n)
        else:
            ks = await self.client.klines(market, symbol, "1m", start_ms=last + 60_000, limit=1000)
        return self.store_klines(market, symbol, ks, last)

    def store_klines(self, market, symbol, ks: list[dict], last: int | None, source: str = "mexc") -> int:
        dq = self.candles.setdefault((market, symbol), deque(maxlen=400))
        fresh = [k for k in ks if last is None or k["open_time"] > last]
        dups = [k for k in ks if last is not None and k["open_time"] <= last]
        for k in dups[:3]:
            ex = self.db.one("SELECT close FROM klines WHERE market=? AND symbol=? AND interval='1m' AND open_time=?",
                             (market, symbol, k["open_time"]))
            if ex and abs(ex["close"] - k["close"]) > 1e-12 * max(1, abs(k["close"])):
                self.db.quality("duplicado_distinto", f"Vela {k['open_time']} recibida de nuevo con otro cierre", market, symbol)
        if not fresh:
            return 0
        seen = set()
        rows = []
        prev = last
        for k in fresh:
            if k["open_time"] in seen:
                self.db.quality("duplicado", f"Vela {k['open_time']} duplicada en la misma respuesta", market, symbol)
                continue
            seen.add(k["open_time"])
            if prev is not None and k["open_time"] - prev != 60_000:
                missing = (k["open_time"] - prev) // 60_000 - 1
                self.db.quality("hueco", f"Faltan {missing} velas antes de {k['open_time']}", market, symbol)
            if not (k["low"] <= min(k["open"], k["close"]) and k["high"] >= max(k["open"], k["close"])):
                self.db.quality("vela_inconsistente", f"OHLC incoherente en {k['open_time']}", market, symbol)
            prev = k["open_time"]
            rows.append((market, symbol, "1m", k["open_time"], k["open"], k["high"], k["low"], k["close"], k["volume"],
                         k.get("quote_volume"), k.get("recv_ts", now_ms()), source))
            dq.append((k["open_time"], k["close"], k["volume"], k["high"], k["low"]))
        self.db.executemany("INSERT OR IGNORE INTO klines(market,symbol,interval,open_time,open,high,low,close,volume,"
                            "quote_volume,recv_ts,source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        return len(rows)

    # =========================================================== decisiones
    def _arrays(self, market, symbol):
        dq = self.candles.get((market, symbol)) or deque()
        if not dq:
            return None
        a = np.array(dq, dtype=float)
        return a[:, 0].astype(np.int64), a[:, 1], a[:, 2]

    async def evaluate(self, market, symbol, now: int | None = None) -> dict | None:
        """Genera y registra LA decisión para la última vela cerrada; ejecuta si corresponde."""
        arr = self._arrays(market, symbol)
        if arr is None:
            return None
        t, c, v = arr
        candle_ts = int(t[-1])
        now = now or now_ms()
        risk = self.db.get_setting("riesgo")
        pol = self.db.get_setting("politica") or {}
        policy = pol.get("politica", "reglas_tendencia_v1")
        did = decision_id(market, symbol, policy, candle_ts, "vela")
        if self.db.one("SELECT 1 FROM decisions WHERE id=?", (did,)):
            return None  # ya decidida (reinicio / reintento): no se duplica
        ins = self.instruments.get((market, symbol))
        px = self.px.get((market, symbol)) or {}
        bid, ask = float(px.get("bid") or 0), float(px.get("ask") or 0)
        sp = spread_bps(bid, ask)
        ind = indicators(t, c)
        allow_short = bool(risk and risk.get("permitir_cortos"))
        prob, feats = (None, None)
        if self.learning or policy in ("modelo", "hibrida"):
            prob, feats = self.models.predict_live(market, symbol, t, c, v)
        covered = (market, symbol) in self.models.coverage
        pos = next((p for p in self.broker.open_positions() if p["market"] == market and p["symbol"] == symbol), None)
        inputs = {"vela_ts": candle_ts, "bid": px.get("bid"), "ask": px.get("ask"), "spread_bps": sp,
                  "edad_precio_ms": now - px["recv_ts"] if px.get("recv_ts") else None,
                  "indicadores": ind, "prob_sube": prob, "modelo": self.models.selected_version if prob is not None else None}
        params = {"reglas": RULE_PARAMS, "politica": pol, "riesgo": risk}
        outcome = None
        order_id = None
        if pos:
            action, reasons = exit_signal(pos, bid, ask, ind, now)
            if action != "mantener":
                res = await self.exit_position(pos, action, reasons, did, now)
                outcome = res.get("resultado")
                order_id = res.get("order_id")
        else:
            if policy == "modelo":
                action, reasons = model_signal(prob, float(pol.get("umbral_modelo", 0.6)), ind, sp, market, allow_short, covered)
            else:
                action, reasons = rule_signal(ind, sp, market, allow_short)
                if policy == "hibrida" and action.startswith("entrada"):
                    ma, mr = model_signal(prob, float(pol.get("umbral_modelo", 0.6)), ind, sp, market, allow_short, covered)
                    if ma != action:
                        reasons = reasons + ["Sin confirmación del modelo: " + "; ".join(mr)]
                        action = "esperar"
            if action.startswith("entrada"):
                if not ins:
                    action, reasons = "bloqueada", reasons + ["Instrumento sin reglas en el catálogo"]
                elif not risk or not pol:
                    outcome = "no_ejecutada: parámetros de riesgo/política sin guardar"
                elif self.trading != "activas":
                    outcome = f"no_ejecutada: operaciones {self.trading}"
                else:
                    res = await self.enter(market, symbol, ins, action, did, risk, pol, now)
                    if res.get("bloqueos"):
                        reasons = reasons + res["bloqueos"]
                        inputs["senal_original"] = action
                        action = "bloqueada"
                    outcome = res.get("resultado")
                    order_id = res.get("order_id")
        self.db.execute("INSERT OR IGNORE INTO decisions(id,ts,market,symbol,policy,model_version,action,reasons,inputs,params,"
                        "outcome,order_id,candle_ts) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (did, now, market, symbol, policy, inputs["modelo"], action, json.dumps(reasons, ensure_ascii=False),
                         json.dumps(inputs, ensure_ascii=False, default=str), json.dumps(params, ensure_ascii=False, default=str),
                         outcome, order_id, candle_ts))
        return {"id": did, "action": action, "reasons": reasons, "outcome": outcome}

    async def enter(self, market, symbol, ins, action, did, risk, pol, now) -> dict:
        side = "long" if action == "entrada_larga" else "short"
        px = self.px.get((market, symbol)) or {}
        price = D(px.get("ask") if side == "long" else px.get("bid"))
        slip = D(risk["max_deslizamiento_pct"])
        qty, why = size_entry(market, ins["rules"], price, D(risk["presupuesto_entrada"]), slip)
        if qty is None:
            return {"bloqueos": [why], "resultado": "bloqueada"}
        val = valuation(self.db, self.broker, self.price, now, int(self.cfg.stale_ticker_s * 1000))
        closed = self.db.one("SELECT MAX(closed_ts) t FROM positions WHERE market=? AND symbol=?", (market, symbol))
        blocks = check_entry(market=market, symbol=symbol, base=ins["base"], side=side, risk=risk, policy=pol,
                             valuation=val, open_positions=self.broker.open_positions(),
                             pending_orders=self.broker.pending_orders(), qty=qty, price=price, rules=ins["rules"],
                             last_close_ts=closed["t"] if closed else None, now=now,
                             data_fresh=self.fresh(market, symbol), entries_allowed=self.trading == "activas")
        if blocks:
            return {"bloqueos": blocks, "resultado": "bloqueada"}
        book = await self.client.depth(market, symbol, 20)
        lev = min(int(risk["apalancamiento"]), int(ins["rules"].get("max_leverage", 1))) if market == "futuros" else 1
        r = self.broker.execute_ioc(
            oid=f"E-{did}", decision_id=did, position_id=None, market=market, symbol=symbol,
            side="compra" if side == "long" else "venta", intent="apertura", qty=qty, instrument=ins, book=book,
            max_slip_pct=slip, now=now_ms(),
            open_params={"side": side, "leverage": lev, "stop_pct": risk["stop_pct"], "target_pct": risk["objetivo_pct"],
                         "max_minutes": risk["max_minutos"], "unrealized_fut": val.get("unrealized_fut_raw", D0)},
            max_book_age_ms=self.cfg.max_book_age_ms)
        o = r["order"]
        if r.get("position_id") and D(o["filled_qty"]) > 0:
            self.broker.place_target_order(r["position_id"], now_ms())
            self.db.log("operacion", f"Entrada {side} {market} {symbol}: {o['filled_qty']} @ {o['avg_price']} ({o['status']})")
        return {"resultado": o["status"] + (f": {o['reason']}" if o.get("reason") else ""), "order_id": o["id"]}

    async def exit_position(self, pos, action, reasons, did, now) -> dict:
        reason = action.replace("salida_", "")
        for o in self.db.query("SELECT id FROM orders WHERE position_id=? AND type='limite' AND status IN ('aceptada','parcial')",
                               (pos["id"],)):
            self.broker.cancel_order(o["id"], f"Reemplazada por salida ({reason})")
        ins = self.instruments.get((pos["market"], pos["symbol"])) or self._instrument_from_db(pos["market"], pos["symbol"])
        risk = self.db.get_setting("riesgo") or {}
        try:
            book = await self.client.depth(pos["market"], pos["symbol"], 20)
        except Exception as e:
            self.db.execute("UPDATE positions SET exit_pending=? WHERE id=?", (reason, pos["id"]))
            return {"resultado": f"pendiente: sin libro ({type(e).__name__})"}
        oid = self.broker.next_exit_id(pos["id"])
        r = self.broker.execute_ioc(
            oid=oid, decision_id=did, position_id=pos["id"], market=pos["market"], symbol=pos["symbol"],
            side="venta" if pos["side"] == "long" else "compra", intent="cierre", qty=D(pos["qty"]), instrument=ins,
            book=book, max_slip_pct=D(risk.get("max_deslizamiento_pct", "1")), now=now_ms(),
            open_params={"exit_reason": reason}, max_book_age_ms=self.cfg.max_book_age_ms)
        o = r["order"]
        p2 = self.broker.position(pos["id"])
        if p2["status"] == "abierta" and o["status"] != "rechazada":
            self.db.execute("UPDATE positions SET exit_pending=? WHERE id=?", (reason, pos["id"]))
        elif p2["status"] == "abierta":
            self.db.execute("UPDATE positions SET exit_pending=? WHERE id=?", (reason, pos["id"]))
        self.db.log("operacion", f"Salida ({reason}) {pos['market']} {pos['symbol']}: {o['status']} "
                                 f"{o['filled_qty']} @ {o['avg_price']}" + (f" — {o['reason']}" if o.get("reason") else ""))
        return {"resultado": o["status"], "order_id": o["id"]}

    def _instrument_from_db(self, market, symbol):
        r = self.db.one("SELECT * FROM instruments WHERE market=? AND symbol=?", (market, symbol))
        r["rules"] = json.loads(r["rules"])
        return r

    # =========================================================== gestión
    async def t_manage(self):
        """Cada segundo: objetivo en reposo, stops, tiempo, salidas pendientes, liquidación."""
        now = now_ms()
        for pos in self.broker.open_positions():
            k = (pos["market"], pos["symbol"])
            px = self.px.get(k)
            if not px or not px.get("bid") or not self.fresh(*k):
                continue
            ins = self.instruments.get(k) or self._instrument_from_db(*k)
            bid, ask = D(px["bid"]), D(px["ask"])
            self.broker.on_price(k[0], k[1], bid, ask, px.get("bid_qty"), px.get("ask_qty"), ins, now)
            pos = self.broker.position(pos["id"])
            if pos["status"] != "abierta":
                self.db.log("operacion", f"Objetivo alcanzado {k[0]} {k[1]}")
                continue
            if k[0] == "futuros" and pos["liq_price"] and px.get("mark"):
                mark = D(px["mark"])
                liq = D(pos["liq_price"])
                if (pos["side"] == "long" and mark <= liq) or (pos["side"] == "short" and mark >= liq):
                    net = self.broker.liquidate(pos["id"], mark, ins, now)
                    self.db.log("operacion", f"Liquidación APROXIMADA {k[1]} a {pos['liq_price']}: {fmt(net)} USDT", "warn")
                    continue
            if pos["exit_pending"]:
                if time.monotonic() - self.exit_attempts.get(pos["id"], 0) < 5:
                    continue
                self.exit_attempts[pos["id"]] = time.monotonic()
                did = f"reintento-{pos['id']}-{int(time.time())}"
                await self._exit_with_decision(pos, "salida_" + pos["exit_pending"].replace("salida_", ""),
                                               ["Reintento de salida pendiente (ejecución parcial o libro no disponible)"], did, now)
                continue
            action, reasons = exit_signal(pos, float(bid), float(ask), None, now)
            if action in ("salida_stop", "salida_tiempo"):
                if time.monotonic() - self.exit_attempts.get(pos["id"], 0) < 5:
                    continue
                self.exit_attempts[pos["id"]] = time.monotonic()
                did = decision_id(k[0], k[1], "gestion", now // 1000, f"{action}-{pos['id']}")
                await self._exit_with_decision(pos, action, reasons, did, now)

    async def _exit_with_decision(self, pos, action, reasons, did, now):
        res = await self.exit_position(pos, action, reasons, did, now)
        px = self.px.get((pos["market"], pos["symbol"])) or {}
        self.db.execute("INSERT OR IGNORE INTO decisions(id,ts,market,symbol,policy,model_version,action,reasons,inputs,params,"
                        "outcome,order_id,candle_ts) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (did, now, pos["market"], pos["symbol"], "gestion_salidas", None, action,
                         json.dumps(reasons, ensure_ascii=False),
                         json.dumps({"bid": px.get("bid"), "ask": px.get("ask"), "posicion": pos["id"],
                                     "stop": pos["stop_price"], "objetivo": pos["target_price"]}, ensure_ascii=False),
                         json.dumps({}), res.get("resultado"), res.get("order_id"), None))

    async def close_position_manual(self, pid: int) -> dict:
        pos = self.broker.position(pid)
        if not pos or pos["status"] != "abierta":
            raise ValueError("La posición no está abierta")
        now = now_ms()
        did = decision_id(pos["market"], pos["symbol"], "manual", now, f"cierre-{pid}")
        await self._exit_with_decision(pos, "salida_manual", ["Cierre manual del operador"], did, now)
        return {"posicion": self.broker.position(pid)}

    # ============================================================ funding
    async def t_funding(self):
        fut = [p for p in self.broker.open_positions() if p["market"] == "futuros"]
        for p in fut:
            f = self.db.one("SELECT * FROM funding_latest WHERE symbol=?", (p["symbol"],))
            if not f or now_ms() - f["recv_ts"] > 300_000 or (f["next_settle_ts"] and now_ms() >= f["next_settle_ts"]):
                if f and f["next_settle_ts"] and now_ms() >= f["next_settle_ts"] + 5_000:
                    px = self.px.get(("futuros", p["symbol"])) or {}
                    mark = D(px.get("mark") or px.get("bid") or p["entry_price"])
                    amt = self.broker.apply_funding(p["id"], f["next_settle_ts"], D(f["rate"]), mark, "en_vivo")
                    if amt is not None:
                        self.db.log("operacion", f"Funding {p['symbol']}: {fmt(amt)} USDT (tasa {f['rate']})")
                nf = await self.client.funding(p["symbol"])
                self.db.execute("INSERT INTO funding_latest(symbol,rate,next_settle_ts,cycle_h,market_ts,recv_ts) VALUES(?,?,?,?,?,?) "
                                "ON CONFLICT(symbol) DO UPDATE SET rate=excluded.rate, next_settle_ts=excluded.next_settle_ts, "
                                "cycle_h=excluded.cycle_h, market_ts=excluded.market_ts, recv_ts=excluded.recv_ts",
                                (nf["symbol"], nf["rate"], nf["next_settle_ts"], nf["cycle_h"], nf["market_ts"], nf["recv_ts"]))

    async def t_gap_reconcile(self):
        """Una vez al iniciar: reconstruye lo que el exchange habría hecho durante el hueco
        (órdenes límite en reposo y funding). Los stops locales NO se reconstruyen."""
        sess = self.db.one("SELECT gap_from_ts FROM sessions WHERE id=?", (self.session_id,))
        gap = sess and sess["gap_from_ts"]
        if not gap:
            return
        await asyncio.sleep(5)
        for o in self.db.query("SELECT * FROM orders WHERE type='limite' AND status IN ('aceptada','parcial')"):
            ins = self.instruments.get((o["market"], o["symbol"])) or self._instrument_from_db(o["market"], o["symbol"])
            ks = await self.client.klines(o["market"], o["symbol"], "1m", start_ms=gap, limit=1000)
            for k in ks:
                if k["open_time"] >= self.started_ts:
                    break
                fills = self.broker.on_price(o["market"], o["symbol"], D(k["high"]), D(k["low"]), None, None, ins,
                                             k["open_time"] + 60_000, origin="reconstruido")
                if fills:
                    self.db.log("operacion", f"Ejecución RECONSTRUIDA de la orden {o['id']} durante el hueco (vela {k['open_time']})", "warn")
                    break
        for p in self.db.query("SELECT * FROM positions WHERE market='futuros' AND (status='abierta' OR closed_ts>?)", (gap,)):
            hist = await self.client.funding_history(p["symbol"], 30)
            for h in hist:
                if gap < h["settle_ts"] < self.started_ts and h["settle_ts"] > p["opened_ts"]:
                    row = self.db.one("SELECT close FROM klines WHERE market='futuros' AND symbol=? AND interval='1m' "
                                      "AND open_time<=? ORDER BY open_time DESC LIMIT 1", (p["symbol"], h["settle_ts"]))
                    mark = D(row["close"]) if row else D(p["entry_price"])
                    amt = self.broker.apply_funding(p["id"], h["settle_ts"], D(h["rate"]), mark, "reconstruido")
                    if amt is not None:
                        self.db.log("operacion", f"Funding RECONSTRUIDO {p['symbol']} {h['settle_ts']}: {fmt(amt)} USDT", "warn")

    # ========================================================== patrimonio
    async def t_equity(self):
        await self._equity_point()

    async def _equity_point(self):
        val = valuation(self.db, self.broker, self.price, now_ms(), int(self.cfg.stale_ticker_s * 1000))
        record_equity(self.db, val, self.session_id)

    # ========================================================= aprendizaje
    async def t_ml(self):
        ml = self.db.get_setting("aprendizaje")
        self.models.poll_training(ml)
        if not self.learning:
            return
        self.models.resolve_predictions()
        if ml and ml.get("aprendizaje_auto") and not self.models.proc:
            interval = int(ml["intervalo_entrenamiento_h"]) * 3600
            last = self.db.scalar("SELECT MAX(started_ts) FROM training_runs") or 0
            if (now_ms() - last) / 1000 >= interval and self.models.data_status()["suficiente"]:
                self.start_training("automatico")

    def start_training(self, trigger: str) -> str:
        ml = self.db.get_setting("aprendizaje") or {}
        self.db.checkpoint()
        return self.models.start_training(self.paths.db, trigger, int(ml.get("min_operaciones_prueba", 100)))

    # ======================================================= mantenimiento
    async def t_maintenance(self):
        cfg = self.cfg
        day = 86_400_000
        n = now_ms()
        self.db.execute("DELETE FROM decisions WHERE action='esperar' AND ts<?", (n - cfg.retention_decisions_wait_days * day,))
        self.db.execute("DELETE FROM ticker_snapshots WHERE ts<?", (n - cfg.retention_ticker_snapshots_days * day,))
        self.db.execute("DELETE FROM klines WHERE open_time<? AND NOT EXISTS (SELECT 1 FROM positions p WHERE p.symbol=klines.symbol "
                        "AND p.market=klines.market AND p.status='abierta')", (n - cfg.retention_klines_days * day,))
        self.db.execute("DELETE FROM quality_events WHERE ts<?", (n - 30 * day,))
        self.db.checkpoint()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
        dest = self.paths.backups / f"mexcsim-{stamp}.db"
        if not dest.exists():
            await asyncio.to_thread(self.db.backup_to, dest)
            self.db.log("estado", f"Respaldo diario creado: {dest.name}")
            olds = sorted(self.paths.backups.glob("mexcsim-*.db"))
            for o in olds[:-cfg.backup_keep]:
                o.unlink(missing_ok=True)
