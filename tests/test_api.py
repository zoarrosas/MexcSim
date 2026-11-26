"""API del dashboard: autenticación, validación de controles y coherencia interfaz ↔ diarios (fixture)."""
import asyncio

from fastapi.testclient import TestClient

from mexcsim.app import create_app
from mexcsim.config import SystemConfig, load_or_create_token
from mexcsim.db import Database

from .conftest import FixtureClient, RISK, POLICY, trend_klines
from .test_engine import setup


def make(paths):
    db = Database(paths.db)
    db.migrate()
    from mexcsim.engine import Engine
    e = Engine(paths, SystemConfig(), db, client=FixtureClient(), fixture_mode=True)
    app = create_app(paths, SystemConfig(), engine=e, start_engine=False)
    return app, e


def login(c, paths):
    r = c.post("/api/auth/login", json={"token": load_or_create_token(paths)})
    assert r.status_code == 200
    c.headers["X-MexcSim"] = "1"


def test_auth_required_and_csrf(paths):
    app, e = make(paths)
    with TestClient(app) as c:
        assert c.get("/api/summary").status_code == 401
        assert c.get("/").status_code in (200, 303) and "login" in str(c.get("/", follow_redirects=False).headers.get("location", "login"))
        assert c.post("/api/auth/login", json={"token": "malo"}).status_code == 401
        assert c.get("/api/health").status_code == 200
        espacios = " " + load_or_create_token(paths) + chr(13) + chr(10)  # como al copiar del Bloc de notas
        assert c.post("/api/auth/login", json={"token": espacios}).status_code == 200
        r = c.post("/api/auth/login", json={"token": load_or_create_token(paths)})
        assert r.status_code == 200
        assert c.get("/api/summary").status_code == 200
        assert c.post("/api/control/observacion_iniciar").status_code == 403  # sin cabecera CSRF
        assert c.post("/api/control/observacion_iniciar", headers={"X-MexcSim": "1"}).status_code == 200
        assert c.get("/api/summary", headers={"Host": "evil.example"}).status_code == 403


def test_once_nonce_single_use(paths):
    app, e = make(paths)
    with TestClient(app) as c:
        tok = load_or_create_token(paths)
        n = c.post("/api/auth/once", headers={"Authorization": "Bearer " + tok}).json()["nonce"]
        r = c.get(f"/auth/once/{n}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"
        c.cookies.clear()
        r2 = c.get(f"/auth/once/{n}", follow_redirects=False)
        assert r2.headers["location"] == "/login"


def test_settings_validation_and_controls(paths):
    app, e = make(paths)
    with TestClient(app) as c:
        login(c, paths)
        bad = dict(RISK, presupuesto_entrada="5000")
        r = c.put("/api/settings/riesgo", json=bad)
        assert r.status_code == 422 and "presupuesto" in r.json()["detail"]
        r = c.put("/api/settings/riesgo", json={k: v for k, v in RISK.items() if k != "stop_pct"})
        assert r.status_code == 422 and "Falta" in r.json()["detail"]
        r = c.put("/api/settings/riesgo", json=dict(RISK, capital_inicial="", max_posiciones=""))
        assert r.status_code == 422 and "Falta 'Capital virtual total" in r.json()["detail"] and "inválido" not in r.json()["detail"]
        assert c.post("/api/control/operaciones_iniciar").status_code == 409
        r = c.put("/api/settings/riesgo", json=RISK)
        assert r.status_code == 200 and "Cuentas virtuales creadas" in r.json()["mensajes"]
        r = c.put("/api/settings/riesgo", json=RISK)  # repetir no reinicia
        assert r.json()["mensajes"] == []
        assert c.put("/api/settings/politica", json=POLICY).status_code == 200
        assert c.post("/api/control/operaciones_iniciar").status_code == 409  # falta observación
        c.post("/api/control/observacion_iniciar")
        r = c.post("/api/control/operaciones_iniciar")
        assert r.status_code == 200 and r.json()["estados"]["operaciones"] == "activas"
        assert c.post("/api/control/apagar").status_code == 409
        r = c.post("/api/control/entradas_pausar")
        assert r.json()["estados"]["operaciones"] == "pausa_entradas"
        hist = c.get("/api/settings").json()["historial"]
        assert any(h["key"] == "riesgo" for h in hist)


def test_ui_shows_same_decision_as_journal(paths):
    app, e = make(paths)
    with TestClient(app) as c:
        login(c, paths)
        setup(e)
        e.observing = True
        e.trading = "activas"
        e.store_klines("spot", "FIXUSDT", trend_klines(120), None, "fixture")
        e.db.execute("INSERT INTO universe(market,symbol,state,updated_ts) VALUES('spot','FIXUSDT','observado',1)")
        asyncio.run(e.evaluate("spot", "FIXUSDT"))
        dec = e.db.one("SELECT * FROM decisions WHERE market='spot' AND symbol='FIXUSDT'")
        u = c.get("/api/universe?market=spot").json()["filas"][0]
        assert u["decision"] == dec["action"] == "entrada_larga"
        d = c.get("/api/decisions?symbol=FIXUSDT").json()[0]
        assert d["id"] == dec["id"] and d["order_id"] == dec["order_id"]
        o = c.get(f"/api/orders/{dec['order_id']}").json()
        assert [x["status"] for x in o["eventos"]][:2] == ["creada", "aceptada"]
        p = c.get("/api/portfolio").json()
        assert len(p["valoracion"]["posiciones"]) == 1 and p["invariantes"] == []
        cd = c.get("/api/candles?market=spot&symbol=FIXUSDT&interval=5m&limit=20").json()
        assert cd["posicion"] and cd["ejecuciones"] and len(cd["velas"]) <= 20
        pid = cd["posicion"]["id"]
        r = c.post(f"/api/positions/{pid}/close")
        assert r.status_code == 200 and r.json()["posicion"]["status"] == "cerrada"
        assert c.get("/api/positions?status=cerrada").json()[0]["exit_reason"] == "manual"
