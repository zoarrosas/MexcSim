"""API del dashboard (FastAPI) + archivos estáticos + autenticación local."""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import secrets
import shutil
import sys
import time
from collections import Counter
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

import psutil
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .accounting import valuation
from .config import (ML_FIELDS, POLICY_FIELDS, RISK_FIELDS, Paths, SystemConfig, atomic_write_text,
                     load_or_create_token, validate_params)
from .db import Database, now_ms
from .engine import Engine
from .mexc import INTERVAL_MS
from .simulator import D, SimError, fmt
from .strategy import ACTIONS

WEB = Path(__file__).resolve().parent / "web"
SESSION_COOKIE = "mexcsim_sesion"
SESSION_TTL = 7 * 86400


OPERADOR, LECTOR = "operador", "lector"


class Auth:
    """Sesiones en memoria. Rol «operador» (clave principal, control total) o «lector»
    (link de invitado: solo consulta; el servidor rechaza cualquier cambio)."""

    def __init__(self, token: str, guest_key: str | None = None):
        self.token = token
        self.guest_key = guest_key
        self.sessions: dict[str, tuple[float, str]] = {}
        self.nonces: dict[str, float] = {}
        self.failures: list[float] = []

    def _check(self, t: str, secret: str) -> bool:
        now = time.time()
        self.failures = [f for f in self.failures if now - f < 60]
        if len(self.failures) >= 5:
            raise HTTPException(429, "Demasiados intentos fallidos; espera un minuto")
        ok = hmac.compare_digest((t or "").strip().encode(), secret.encode())
        if not ok:
            self.failures.append(now)
        return ok

    def check_token(self, t: str) -> bool:
        return self._check(t, self.token)

    def check_guest(self, t: str) -> bool:
        return bool(self.guest_key) and self._check(t, self.guest_key)

    def new_session(self, role: str = OPERADOR) -> str:
        sid = secrets.token_urlsafe(32)
        self.sessions[sid] = (time.time() + SESSION_TTL, role)
        return sid

    def role(self, sid: str | None) -> str | None:
        s = self.sessions.get(sid or "")
        return s[1] if s and s[0] > time.time() else None

    def valid(self, sid: str | None) -> bool:
        return self.role(sid) is not None


def allowed_hosts() -> set[str]:
    """Hosts aceptados (defensa contra DNS rebinding). Localmente solo la máquina propia;
    en la nube se añaden el dominio público del proveedor y los de MEXCSIM_HOSTS."""
    hosts = {"127.0.0.1", "localhost", "[::1]", "testserver"}
    extra = [os.environ.get("RENDER_EXTERNAL_HOSTNAME", "")] + os.environ.get("MEXCSIM_HOSTS", "").split(",")
    hosts.update(h.strip().lower() for h in extra if h.strip())
    return hosts


def guest_key_from_env() -> str | None:
    k = (os.environ.get("MEXCSIM_CLAVE_LECTOR") or "").strip()
    if not k:
        return None
    if len(k) < 16:
        raise ValueError("MEXCSIM_CLAVE_LECTOR debe tener al menos 16 caracteres")
    return k


def create_app(paths: Paths | None = None, cfg: SystemConfig | None = None, engine: Engine | None = None,
               start_engine: bool = True) -> FastAPI:
    if paths is None:
        from .config import default_data_dir
        paths = Paths(default_data_dir())
    paths.ensure()
    cfg = cfg or SystemConfig.load(paths.system_config)
    auth = Auth(load_or_create_token(paths), guest_key_from_env())
    hosts = allowed_hosts()
    state = {"engine": engine, "shutdown": None, "candle_cache": {}}

    def apply_settings(e: Engine, group: str, body: dict, actor: str = "operador") -> tuple[dict, list]:
        spec = {"riesgo": RISK_FIELDS, "politica": POLICY_FIELDS, "aprendizaje": ML_FIELDS}.get(group)
        if not spec:
            raise HTTPException(404, "Grupo desconocido")
        try:
            vals = validate_params(body, spec)
        except ValueError as ex:
            raise HTTPException(422, str(ex))
        msg = []
        if group == "riesgo":
            try:
                if not e.broker.accounts_exist():
                    e.broker.init_accounts(D(vals["capital_inicial"]), D(vals["fraccion_spot"]))
                    msg.append("Cuentas virtuales creadas")
                else:
                    prev = e.db.get_setting("riesgo") or {}
                    if prev.get("capital_inicial") != vals["capital_inicial"] or prev.get("fraccion_spot") != vals["fraccion_spot"]:
                        e.broker.adjust_capital(D(vals["capital_inicial"]), D(vals["fraccion_spot"]))
                        msg.append("Capital ajustado con asientos trazables")
            except SimError as ex:
                raise HTTPException(409, str(ex))
        if group == "politica" and vals["politica"] in ("modelo", "hibrida") and not e.models.selected and e.trading == "activas":
            raise HTTPException(409, "No hay modelo seleccionado para esa política mientras operas")
        e.db.set_setting(group, vals, actor=actor)
        e.db.log("configuracion", f"Parámetros de {group} guardados por {actor}", data=vals)
        if group == "riesgo":
            e.last_universe_ts = 0
        return vals, msg

    def bootstrap(e: Engine) -> None:
        """Arranque desatendido (nube): MEXCSIM_ARRANQUE apunta a un JSON versionado con los
        parámetros que la operadora eligió. Solo actúa si la base aún no tiene parámetros."""
        src = os.environ.get("MEXCSIM_ARRANQUE")
        if not src or e.db.get_setting("riesgo"):
            return
        p = Path(src) if Path(src).is_absolute() else Path(__file__).resolve().parent.parent / src
        conf = json.loads(p.read_text(encoding="utf-8"))
        for group in ("riesgo", "politica", "aprendizaje"):
            if group in conf:
                apply_settings(e, group, conf[group], actor="arranque_nube")
        for action in conf.get("acciones", []):
            e.control(action, actor="arranque_nube")

    @asynccontextmanager
    async def lifespan(app):
        if state["engine"] is None:
            db = Database(paths.db)
            db.migrate()
            state["engine"] = Engine(paths, cfg, db)
        if start_engine:
            await state["engine"].start()
            atomic_write_text(paths.instance, json.dumps({"pid": os.getpid(), "port": cfg.port,
                                                         "inicio": now_ms(), **state["engine"].version}))
        bootstrap(state["engine"])
        yield
        if start_engine:
            await state["engine"].stop(clean=True)
            try:
                paths.instance.unlink(missing_ok=True)
            except Exception:
                pass

    app = FastAPI(title="MexcSim", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.auth = auth
    app.state.paths = paths

    def E() -> Engine:
        return state["engine"]

    PUBLIC = ("/api/health", "/api/auth/login", "/api/auth/once", "/auth/once/", "/ver/", "/login", "/static/", "/favicon")

    @app.middleware("http")
    async def security(request: Request, call_next):
        path = request.url.path
        host = (request.headers.get("host") or "").lower()
        host = host[:host.find("]") + 1] if host.startswith("[") else host.split(":")[0]
        # /api/health queda fuera para la comprobación de salud del proveedor (no expone datos).
        if host not in hosts and path != "/api/health":
            return JSONResponse({"detail": "Host no permitido"}, 403)
        if not any(path.startswith(p) for p in PUBLIC) and path != "/":
            role = auth.role(request.cookies.get(SESSION_COOKIE))
            if not role:
                return JSONResponse({"detail": "No autenticado"}, 401)
            if request.method in ("POST", "PUT", "DELETE", "PATCH"):
                if request.headers.get("x-mexcsim") != "1":
                    return JSONResponse({"detail": "Falta la cabecera de protección CSRF"}, 403)
                if role == LECTOR and path != "/api/auth/logout":
                    return JSONResponse({"detail": "Modo solo lectura: este acceso no puede modificar el sistema"}, 403)
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; style-src 'self'; "
                                                   "script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
        resp.headers["Cache-Control"] = "no-store"
        return resp

    # ------------------------------------------------------------------ auth
    def _set_cookie(resp, sid, request: Request | None = None):
        # Lax (no Strict) para que el link abierto desde correo/Teams conserve la sesión tras la
        # redirección; los cambios siguen protegidos por la cabecera X-MexcSim. Secure si llega por HTTPS.
        https = bool(request) and (request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https")
        resp.set_cookie(SESSION_COOKIE, sid, httponly=True, samesite="lax", secure=https, max_age=SESSION_TTL, path="/")

    @app.post("/api/auth/login")
    async def login(body: dict, request: Request):
        if not auth.check_token(str(body.get("token", ""))):
            raise HTTPException(401, "Clave de acceso incorrecta")
        resp = JSONResponse({"ok": True})
        _set_cookie(resp, auth.new_session(), request)
        return resp

    @app.get("/ver/{clave:path}")
    async def guest_entry(clave: str, request: Request):
        """Link de invitado (solo lectura): https://<dominio>/ver/<MEXCSIM_CLAVE_LECTOR>.
        `:path` admite claves con «/» (las que genera Render están en base64)."""
        if not auth.check_guest(clave):
            return RedirectResponse("/login", 303)
        resp = RedirectResponse("/", 303)
        _set_cookie(resp, auth.new_session(LECTOR), request)
        return resp

    @app.get("/api/auth/yo")
    async def whoami(request: Request):
        return {"rol": auth.role(request.cookies.get(SESSION_COOKIE))}

    @app.post("/api/auth/once")
    async def once(request: Request):
        tok = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
        if not auth.check_token(tok):
            raise HTTPException(401, "Clave incorrecta")
        n = secrets.token_urlsafe(24)
        auth.nonces[n] = time.time() + 60
        return {"nonce": n}

    @app.get("/auth/once/{nonce}")
    async def once_use(nonce: str, request: Request):
        exp = auth.nonces.pop(nonce, None)
        if not exp or exp < time.time():
            return RedirectResponse("/login", 303)
        resp = RedirectResponse("/", 303)
        _set_cookie(resp, auth.new_session(), request)
        return resp

    @app.post("/api/auth/logout")
    async def logout(request: Request):
        auth.sessions.pop(request.cookies.get(SESSION_COOKIE, ""), None)
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE)
        return resp

    # --------------------------------------------------------------- páginas
    @app.get("/")
    async def index(request: Request):
        if not auth.valid(request.cookies.get(SESSION_COOKIE)):
            return RedirectResponse("/login", 303)
        return FileResponse(WEB / "index.html")

    @app.get("/login")
    async def login_page():
        return FileResponse(WEB / "login.html")

    app.mount("/static", StaticFiles(directory=str(WEB)), name="static")

    @app.get("/api/health")
    async def health():
        e = E()
        return {"ok": True, "app": "mexcsim", "pid": os.getpid(), **(e.version if e else {}),
                "inicio": e.started_ts if e else None}

    # ------------------------------------------------------------- resumen
    def _val():
        e = E()
        return valuation(e.db, e.broker, e.price, now_ms(), int(e.cfg.stale_ticker_s * 1000))

    def _universe_counts():
        e = E()
        rows = e.db.query("SELECT market, state, COUNT(*) n FROM universe GROUP BY market, state")
        out = {m: {"descubiertos": 0, "observados": 0, "descartados": 0, "operables": 0, "con_senal": 0,
                   "cobertura_neuronal": 0} for m in ("spot", "futuros")}
        for m in ("spot", "futuros"):
            out[m]["descubiertos"] = sum(1 for k in e.instruments if k[0] == m)
        for r in rows:
            out[r["market"]]["observados" if r["state"] == "observado" else "descartados"] += r["n"]
        since = now_ms() - 3 * 60_000
        sig = e.db.query("SELECT market, COUNT(DISTINCT symbol) n FROM decisions WHERE ts>? AND "
                         "(action LIKE 'entrada%' OR action='bloqueada') GROUP BY market", (since,))
        for r in sig:
            out[r["market"]]["con_senal"] = r["n"]
        for k in e.watch:
            dq = e.candles.get(k)
            if dq and len(dq) >= 60 and e.fresh(*k) and e.instruments.get(k, {}).get("tradable"):
                out[k[0]]["operables"] += 1
            if k in e.models.coverage:
                out[k[0]]["cobertura_neuronal"] += 1
        return out

    @app.get("/api/summary")
    async def summary():
        e = E()
        v = _val()
        v.pop("unrealized_fut_raw", None)
        pos = v.pop("posiciones", []) if v.get("inicializada") else []
        ages = [now_ms() - p["recv_ts"] for k, p in e.px.items() if k in e.watch and p.get("recv_ts")]
        return {
            "ts": now_ms(), "estados": e.states(), "cartera": v, "posiciones_abiertas": len(pos),
            "ordenes_pendientes": len(e.broker.pending_orders()), "universo": _universe_counts(),
            "frescura": {"precio_max_ms": max(ages) if ages else None,
                         "precio_mediana_ms": sorted(ages)[len(ages) // 2] if ages else None,
                         "ws_futuros": e.ws_state},
            "modelo": {"seleccionado": e.models.selected_version, "estado": e.models.state(),
                       "progreso": e.models.last_progress if e.models.proc else None},
            "configurado": {k: v is not None for k, v in e.settings().items()},
            "cuentas_iniciadas": e.broker.accounts_exist(),
            "version": e.version, "fixture": e.fixture_mode,
        }

    # -------------------------------------------------------------- ajustes
    @app.get("/api/settings")
    async def get_settings():
        e = E()
        specs = {k: {"tipo": v[0], "min": v[1] if v[0] != "enum" else None, "max": v[2],
                     "opciones": v[1] if v[0] == "enum" else None, "descripcion": v[3]}
                 for spec in (RISK_FIELDS, POLICY_FIELDS, ML_FIELDS) for k, v in spec.items()}
        return {"valores": e.settings(), "campos": specs,
                "grupos": {"riesgo": list(RISK_FIELDS), "politica": list(POLICY_FIELDS), "aprendizaje": list(ML_FIELDS)},
                "historial": e.db.query("SELECT * FROM config_changes ORDER BY id DESC LIMIT 30")}

    @app.put("/api/settings/{group}")
    async def put_settings(group: str, body: dict):
        vals, msg = apply_settings(E(), group, body)
        return {"ok": True, "valores": vals, "mensajes": msg}

    # ------------------------------------------------------------- controles
    @app.post("/api/control/{action}")
    async def control(action: str):
        e = E()
        if action == "entrenar":
            try:
                rid = e.start_training("manual")
            except RuntimeError as ex:
                raise HTTPException(409, str(ex))
            return {"ok": True, "mensaje": f"Entrenamiento {rid} iniciado en un proceso separado", "estados": e.states()}
        if action == "entrenamiento_detener":
            e.models.stop_training("Detenido por el operador")
            return {"ok": True, "mensaje": "Entrenamiento detenido", "estados": e.states()}
        if action == "apagar":
            if e.trading == "activas":
                raise HTTPException(409, "Prepara el cierre (o pausa entradas) antes de apagar")
            e.db.log("control", "Apagado solicitado desde el dashboard")
            asyncio.get_running_loop().call_later(0.5, lambda: state["shutdown"] and state["shutdown"]())
            return {"ok": True, "mensaje": "Apagando el sistema de forma ordenada"}
        try:
            return e.control(action)
        except ValueError as ex:
            raise HTTPException(409, str(ex))

    @app.post("/api/positions/{pid}/close")
    async def close_position(pid: int):
        try:
            r = await E().close_position_manual(pid)
        except ValueError as ex:
            raise HTTPException(409, str(ex))
        return {"ok": True, "posicion": r["posicion"]}

    @app.post("/api/orders/{oid}/cancel")
    async def cancel_order(oid: str):
        o = E().broker.cancel_order(oid, "Cancelada por el operador")
        if not o:
            raise HTTPException(404, "Orden inexistente")
        return {"ok": True, "orden": o}

    # ------------------------------------------------------------- mercado
    @app.get("/api/universe")
    async def universe(market: str | None = None, state_: str | None = None, q: str | None = None,
                       limit: int = 500):
        e = E()
        sql = "SELECT * FROM universe WHERE 1=1"
        p = []
        if market:
            sql += " AND market=?"; p.append(market)
        if state_:
            sql += " AND state=?"; p.append(state_)
        if q:
            sql += " AND symbol LIKE ?"; p.append(f"%{q.upper()}%")
        sql += " ORDER BY state DESC, score DESC LIMIT ?"
        p.append(min(limit, 2000))
        rows = e.db.query(sql, p)
        last = {(r["market"], r["symbol"]): r for r in e.db.query(
            "SELECT d.market, d.symbol, d.action, d.reasons, d.outcome, d.ts FROM decisions d JOIN "
            "(SELECT market, symbol, MAX(ts) mt FROM decisions WHERE ts>? GROUP BY market, symbol) x "
            "ON d.market=x.market AND d.symbol=x.symbol AND d.ts=x.mt", (now_ms() - 3_600_000,))}
        for r in rows:
            k = (r["market"], r["symbol"])
            px = e.px.get(k) or {}
            d = last.get(k)
            dq = e.candles.get(k)
            r.update({"bid": px.get("bid"), "ask": px.get("ask"), "edad_ms": now_ms() - px["recv_ts"] if px.get("recv_ts") else None,
                      "velas": len(dq) if dq else 0, "cobertura": k in e.models.coverage,
                      "decision": d["action"] if d else None, "decision_txt": ACTIONS.get(d["action"]) if d else None,
                      "motivos": json.loads(d["reasons"]) if d else None, "resultado": d["outcome"] if d else None,
                      "decision_ts": d["ts"] if d else None})
        return {"filas": rows, "conteos": _universe_counts()}

    @app.get("/api/candles")
    async def candles(market: str, symbol: str, interval: str = "1m", limit: int = 300):
        e = E()
        if interval not in INTERVAL_MS:
            raise HTTPException(422, "Intervalo no soportado")
        limit = max(10, min(limit, 1000))
        ims = INTERVAL_MS[interval]
        if interval in ("1m", "5m", "15m", "1h"):
            n1 = limit * (ims // 60000)
            rows = e.db.query("SELECT open_time t, open o, high h, low l, close c, volume v FROM klines WHERE market=? AND symbol=? "
                              "AND interval='1m' ORDER BY open_time DESC LIMIT ?", (market, symbol, min(n1, 60000)))
            rows.reverse()
            if ims > 60000:
                agg = {}
                for r in rows:
                    b = r["t"] - r["t"] % ims
                    a = agg.get(b)
                    if not a:
                        agg[b] = dict(r, t=b)
                    else:
                        a["h"] = max(a["h"], r["h"]); a["l"] = min(a["l"], r["l"]); a["c"] = r["c"]; a["v"] += r["v"]
                rows = list(agg.values())[-limit:]
            source = "base local (velas cerradas de 1 min)"
        else:
            key = (market, symbol, interval)
            cached = state["candle_cache"].get(key)
            if cached and time.time() - cached[0] < 300:
                rows = cached[1]
            else:
                ks = await e.client.klines(market, symbol, interval, start_ms=now_ms() - ims * limit, limit=limit)
                rows = [{"t": k["open_time"], "o": k["open"], "h": k["high"], "l": k["low"], "c": k["close"], "v": k["volume"]} for k in ks]
                state["candle_cache"][key] = (time.time(), rows)
            source = "MEXC en caché de 5 min (velas cerradas)"
        t0 = rows[0]["t"] if rows else 0
        fills = e.db.query("SELECT f.ts, f.price, f.qty, f.side, f.origin, o.intent, o.id order_id FROM fills f JOIN orders o "
                           "ON o.id=f.order_id WHERE f.market=? AND f.symbol=? AND f.ts>=? ORDER BY f.ts", (market, symbol, t0))
        pos = e.db.one("SELECT * FROM positions WHERE market=? AND symbol=? AND status='abierta'", (market, symbol))
        pend = e.db.query("SELECT id, side, limit_price, qty, filled_qty, status FROM orders WHERE market=? AND symbol=? "
                          "AND status IN ('aceptada','parcial')", (market, symbol))
        decs = e.db.query("SELECT ts, action, reasons, outcome, candle_ts FROM decisions WHERE market=? AND symbol=? AND ts>=? "
                          "AND action!='esperar' AND action!='mantener' ORDER BY ts", (market, symbol, t0))
        return {"velas": rows, "fuente": source, "ejecuciones": fills, "posicion": pos, "pendientes": pend,
                "decisiones": decs, "precio": e.px.get((market, symbol))}

    @app.get("/api/decisions")
    async def decisions(market: str | None = None, symbol: str | None = None, action: str | None = None,
                        limit: int = 200, include_wait: bool = False):
        sql = "SELECT * FROM decisions WHERE 1=1"
        p = []
        if market:
            sql += " AND market=?"; p.append(market)
        if symbol:
            sql += " AND symbol=?"; p.append(symbol)
        if action:
            sql += " AND action=?"; p.append(action)
        elif not include_wait:
            sql += " AND action NOT IN ('esperar','mantener')"
        sql += " ORDER BY ts DESC LIMIT ?"
        p.append(min(limit, 2000))
        rows = E().db.query(sql, p)
        for r in rows:
            r["reasons"] = json.loads(r["reasons"])
            r["inputs"] = json.loads(r["inputs"])
            r["params"] = None
            r["accion_txt"] = ACTIONS.get(r["action"], r["action"])
        return rows

    # --------------------------------------------------------------- cartera
    @app.get("/api/portfolio")
    async def portfolio():
        e = E()
        v = _val()
        v.pop("unrealized_fut_raw", None)
        return {"valoracion": v, "pendientes": e.broker.pending_orders(),
                "invariantes": e.broker.verify_ledger() if e.broker.accounts_exist() else []}

    @app.get("/api/orders")
    async def orders(limit: int = 300, status: str | None = None, q: str | None = None):
        sql = "SELECT * FROM orders WHERE 1=1"
        p = []
        if status:
            sql += " AND status=?"; p.append(status)
        if q:
            sql += " AND symbol LIKE ?"; p.append(f"%{q.upper()}%")
        sql += " ORDER BY created_ts DESC LIMIT ?"
        p.append(min(limit, 2000))
        return E().db.query(sql, p)

    @app.get("/api/orders/{oid}")
    async def order_detail(oid: str):
        e = E()
        o = e.broker.get_order(oid)
        if not o:
            raise HTTPException(404, "Orden inexistente")
        return {"orden": o, "eventos": e.db.query("SELECT * FROM order_events WHERE order_id=? ORDER BY id", (oid,)),
                "ejecuciones": e.db.query("SELECT * FROM fills WHERE order_id=? ORDER BY seq", (oid,))}

    @app.get("/api/fills")
    async def fills(limit: int = 300):
        return E().db.query("SELECT * FROM fills ORDER BY ts DESC, id DESC LIMIT ?", (min(limit, 2000),))

    @app.get("/api/positions")
    async def positions(status: str = "todas", limit: int = 300):
        sql = "SELECT * FROM positions"
        p = []
        if status in ("abierta", "cerrada"):
            sql += " WHERE status=?"; p.append(status)
        sql += " ORDER BY opened_ts DESC LIMIT ?"
        p.append(min(limit, 2000))
        return E().db.query(sql, p)

    @app.get("/api/equity")
    async def equity(hours: float = 24 * 7):
        since = now_ms() - int(hours * 3_600_000)
        rows = E().db.query("SELECT ts, equity, unrealized, realized_cum, fees_cum, funding_cum, drawdown, stale_positions, session_id "
                            "FROM equity_curve WHERE ts>=? ORDER BY ts", (since,))
        if len(rows) > 1500:
            step = len(rows) // 1500 + 1
            rows = rows[::step] + [rows[-1]]
        return rows

    @app.get("/api/ledger")
    async def ledger(limit: int = 300):
        return E().db.query("SELECT * FROM ledger ORDER BY id DESC LIMIT ?", (min(limit, 2000),))

    # ---------------------------------------------------------------- modelo
    @app.get("/api/models")
    async def models():
        e = E()
        rows = e.db.query("SELECT version, created_ts, status, kind, spec, metrics, coverage, reason, selected_ts, artifact_sha256 "
                          "FROM models ORDER BY created_ts DESC")
        for r in rows:
            for k in ("spec", "metrics", "coverage"):
                r[k] = json.loads(r[k]) if r[k] else None
            r["n_cobertura"] = len(r["coverage"] or [])
            r["coverage"] = (r["coverage"] or [])[:300]
        return {"modelos": rows, "estado": e.models.state(), "datos": e.models.data_status(),
                "seleccionado": e.models.selected_version, "seguimiento": e.models.live_tracking(),
                "entrenamientos": e.db.query("SELECT * FROM training_runs ORDER BY started_ts DESC LIMIT 20"),
                "progreso": e.models.last_progress if e.models.proc else None}

    @app.post("/api/models/{version}/{action}")
    async def model_action(version: str, action: str):
        e = E()
        try:
            if action == "seleccionar":
                e.models.select(version)
            elif action == "deseleccionar":
                pol = e.db.get_setting("politica") or {}
                if e.trading == "activas" and pol.get("politica") in ("modelo", "hibrida"):
                    raise ValueError("La política activa usa el modelo: pausa entradas o cambia la política primero")
                e.models.select(None)
            elif action == "publicar":
                e.models.publish(version)
            elif action == "retirar":
                if e.models.selected_version == version:
                    raise ValueError("No se puede retirar el modelo seleccionado")
                e.models.retire(version)
            else:
                raise HTTPException(404, "Acción desconocida")
        except ValueError as ex:
            raise HTTPException(409, str(ex))
        return {"ok": True, "seleccionado": e.models.selected_version}

    @app.get("/api/brain")
    async def brain(version: str | None = None, market: str | None = None, symbol: str | None = None):
        e = E()
        version = version or e.models.selected_version or e.db.scalar(
            "SELECT version FROM models ORDER BY created_ts DESC LIMIT 1")
        x = None
        if market and symbol:
            arr = e._arrays(market, symbol)
            if arr is not None:
                f = e.models.features_for(market, symbol, *arr)
                x = f.tolist() if f is not None else None
        try:
            net = e.models.network(version, x)
        except Exception as ex:
            net = {"disponible": False, "error": str(ex)}
        net["seleccionado"] = e.models.selected_version
        net["entrada_instrumento"] = f"{market}:{symbol}" if x is not None else None
        preds = e.db.query("SELECT market, symbol, prob_up, candle_ts, label FROM predictions WHERE model_version=? "
                           "ORDER BY ts DESC LIMIT 60", (version,)) if version else []
        net["pronosticos"] = preds
        return net

    # ------------------------------------------------------------- actividad
    @app.get("/api/activity")
    async def activity(kind: str | None = None, level: str | None = None, limit: int = 300):
        sql = "SELECT * FROM activity WHERE 1=1"
        p = []
        if kind:
            sql += " AND kind=?"; p.append(kind)
        if level:
            sql += " AND level=?"; p.append(level)
        sql += " ORDER BY id DESC LIMIT ?"
        p.append(min(limit, 2000))
        return E().db.query(sql, p)

    @app.get("/api/history")
    async def history():
        e = E()
        sessions = e.db.query("SELECT * FROM sessions ORDER BY id DESC LIMIT 50")
        closed = e.db.query("SELECT * FROM positions WHERE status='cerrada' ORDER BY closed_ts DESC LIMIT 500")
        stats = e.db.one("SELECT COUNT(*) n, SUM(CASE WHEN CAST(realized_pnl AS REAL)>0 THEN 1 ELSE 0 END) g FROM positions WHERE status='cerrada'")
        data = {t: e.db.scalar(f"SELECT COUNT(*) FROM {t}") for t in
                ("klines", "decisions", "orders", "fills", "positions", "ledger", "equity_curve", "predictions",
                 "ticker_snapshots", "quality_events", "activity")}
        span = e.db.one("SELECT MIN(open_time) a, MAX(open_time) b, COUNT(DISTINCT market||symbol) n FROM klines")
        return {"sesiones": sessions, "cerradas": closed, "estadisticas": stats, "datos": data, "velas": span}

    @app.get("/api/status")
    async def status():
        e = E()
        proc = psutil.Process()
        db_size = sum(f.stat().st_size for f in paths.db.parent.glob("mexcsim.db*"))
        du = shutil.disk_usage(paths.data)
        q = e.db.query("SELECT kind, COUNT(*) n FROM quality_events WHERE ts>? GROUP BY kind", (now_ms() - 3_600_000,))
        last_q = e.db.query("SELECT * FROM quality_events ORDER BY id DESC LIMIT 40")
        return {
            "version": e.version, "pid": os.getpid(), "inicio": e.started_ts, "python": sys.version.split()[0],
            "carpeta_datos": str(paths.data), "estados": e.states(),
            "tareas": e.health, "ws_futuros": e.ws_state,
            "mexc": {"desfase_reloj_ms": e.client.clock_offset_ms, "ultimo_ok": e.client.last_ok,
                     "errores": e.client.errors, "consultas": e.client.requests},
            "calidad_1h": q, "calidad_recientes": last_q,
            "recursos": {"memoria_mb": round(proc.memory_info().rss / 2**20, 1), "cpu_pct": proc.cpu_percent(None),
                         "hilos": proc.num_threads(), "bd_mb": round(db_size / 2**20, 1),
                         "disco_libre_gb": round(du.free / 2**30, 1),
                         "respaldos": sorted(p.name for p in paths.backups.glob("*.db"))[-7:],
                         "modelos_mb": round(sum(f.stat().st_size for f in paths.models.rglob("*") if f.is_file()) / 2**20, 2)},
            "sesiones": e.db.query("SELECT * FROM sessions ORDER BY id DESC LIMIT 5"),
            "invariantes_contables": e.broker.verify_ledger() if e.broker.accounts_exist() else [],
            "instrumentos_eventos": e.db.query("SELECT * FROM instrument_events ORDER BY id DESC LIMIT 20"),
        }

    app.state.set_shutdown = lambda fn: state.__setitem__("shutdown", fn)
    app.state.engine = lambda: state["engine"]
    return app
