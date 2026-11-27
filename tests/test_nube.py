"""Modo nube: link de invitado de solo lectura, hosts permitidos y arranque desatendido (fixture)."""
import pytest
from fastapi.testclient import TestClient

from mexcsim.config import SystemConfig, load_or_create_token

from .conftest import RISK
from .test_api import make

LECTOR = "clave-de-lector-de-prueba-1234/+="


@pytest.fixture
def nube(monkeypatch):
    monkeypatch.setenv("MEXCSIM_CLAVE_LECTOR", LECTOR)
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", "mexcsim.onrender.com")


def test_link_lector_solo_consulta(paths, nube):
    app, e = make(paths)
    with TestClient(app, base_url="https://mexcsim.onrender.com") as c:
        assert c.get("/ver/clave-incorrecta-xxxxxxxx", follow_redirects=False).headers["location"] == "/login"
        r = c.get("/ver/" + LECTOR, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"
        assert "secure" in r.headers["set-cookie"].lower() and "samesite=lax" in r.headers["set-cookie"].lower()
        c.headers["X-MexcSim"] = "1"
        assert c.get("/api/auth/yo").json() == {"rol": "lector"}
        for url in ("/api/summary", "/api/portfolio", "/api/positions", "/api/history", "/api/status", "/"):
            assert c.get(url).status_code == 200, url
        assert c.post("/api/control/observacion_iniciar").status_code == 403
        assert c.post("/api/control/apagar").status_code == 403
        assert c.put("/api/settings/riesgo", json=RISK).status_code == 403
        assert c.post("/api/positions/1/close").status_code == 403
        assert e.observing is False and e.db.get_setting("riesgo") is None
        assert c.post("/api/auth/logout").status_code == 200


def test_operador_conserva_control_en_la_nube(paths, nube):
    app, e = make(paths)
    with TestClient(app, base_url="https://mexcsim.onrender.com") as c:
        assert c.post("/api/auth/login", json={"token": load_or_create_token(paths)}).status_code == 200
        c.headers["X-MexcSim"] = "1"
        assert c.get("/api/auth/yo").json() == {"rol": "operador"}
        assert c.post("/api/control/observacion_iniciar").status_code == 200


def test_sin_clave_lector_no_hay_link(paths, monkeypatch):
    monkeypatch.delenv("MEXCSIM_CLAVE_LECTOR", raising=False)
    app, e = make(paths)
    with TestClient(app) as c:
        assert c.get("/ver/cualquier-cosa-larga", follow_redirects=False).headers["location"] == "/login"


def test_hosts(paths, nube):
    app, e = make(paths)
    with TestClient(app) as c:
        assert c.get("/login", headers={"Host": "mexcsim.onrender.com"}).status_code == 200
        assert c.get("/login", headers={"Host": "evil.example"}).status_code == 403
        assert c.get("/api/health", headers={"Host": "10.0.0.7:10000"}).status_code == 200


def test_arranque_desatendido(paths, monkeypatch):
    monkeypatch.setenv("MEXCSIM_ARRANQUE", "deploy/arranque_nube.json")
    app, e = make(paths)
    with TestClient(app):
        assert e.db.get_setting("riesgo")["capital_inicial"] == "1000"
        assert e.broker.accounts_exist()
        assert e.observing and e.trading == "activas"


def test_config_nube(paths, monkeypatch):
    with pytest.raises(ValueError):
        SystemConfig(host="0.0.0.0").validate()
    monkeypatch.setenv("MEXCSIM_NUBE", "1")
    monkeypatch.setenv("PORT", "10000")
    monkeypatch.setenv("MEXCSIM_CLAVE", "clave-operadora-nube")
    cfg = SystemConfig.load(paths.system_config)
    assert cfg.host == "0.0.0.0" and cfg.port == 10000
    assert load_or_create_token(paths) == "clave-operadora-nube"
