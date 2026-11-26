"""Fixtures de prueba. TODOS los datos aquí son ARTIFICIALES (marcados como
'fixture') y viven en carpetas temporales separadas del uso habitual."""
from __future__ import annotations

import time
from decimal import Decimal

import pytest

from mexcsim.config import Paths, SystemConfig
from mexcsim.db import Database, now_ms
from mexcsim.simulator import Broker

SPOT_RULES = {"price_tick": "0.01", "qty_step": "0.0001", "min_qty": "0.0001", "min_notional": "1",
              "max_notional": "4000000", "taker_fee": "0.0005", "maker_fee": "0", "nota": "fixture"}
FUT_RULES = {"contract_size": "0.001", "price_tick": "0.1", "vol_step": "1", "min_vol": "1", "max_vol": "100000",
             "min_leverage": 1, "max_leverage": 100, "taker_fee": "0.0006", "maker_fee": "0.0002", "mmr": "0.005",
             "imr": "0.01", "nota": "fixture"}

SPOT_INS = {"market": "spot", "symbol": "FIXUSDT", "base": "FIX", "quote": "USDT", "status": "1", "tradable": True,
            "rules": SPOT_RULES}
FUT_INS = {"market": "futuros", "symbol": "FIX_USDT", "base": "FIX", "quote": "USDT", "status": "0", "tradable": True,
           "rules": FUT_RULES}


def book(bids, asks, recv=None, unit="base"):
    return {"bids": [(Decimal(str(p)), Decimal(str(q))) for p, q in bids],
            "asks": [(Decimal(str(p)), Decimal(str(q))) for p, q in asks],
            "recv_ts": recv or now_ms(), "market_ts": None, "unit": unit, "fixture": True}


@pytest.fixture
def paths(tmp_path):
    p = Paths(tmp_path / "datos_prueba")
    p.ensure()
    return p


@pytest.fixture
def db(paths):
    d = Database(paths.db)
    d.migrate()
    yield d
    d.close()


@pytest.fixture
def broker(db):
    b = Broker(db)
    b.init_accounts(Decimal("1000"), Decimal("0.5"))
    return b


RISK = {"capital_inicial": "1000", "fraccion_spot": "0.5", "presupuesto_entrada": "100", "max_posiciones": 3,
        "stop_pct": "1", "objetivo_pct": "2", "max_minutos": 60, "apalancamiento": 5, "permitir_cortos": True,
        "limite_perdida_diaria": None, "max_exposicion_instrumento": "200", "max_exposicion_subyacente": "300",
        "max_deslizamiento_pct": "0.5"}
POLICY = {"politica": "reglas_tendencia_v1", "mercados": "ambos", "enfriamiento_min": 0, "umbral_modelo": "0.6",
          "al_reabrir": "pausa_entradas"}


class FixtureClient:
    """Sustituye a MexcClient en pruebas. No hace ninguna conexión de red."""

    def __init__(self):
        self.books = {}
        self.klines_data = {}
        self.clock_offset_ms = {"spot": 0, "futuros": 0}
        self.last_ok = {"spot": 0, "futuros": 0}
        self.errors = {"spot": 0, "futuros": 0}
        self.requests = {"spot": 0, "futuros": 0}
        self.fail_depth = False

    async def depth(self, market, symbol, limit=20):
        if self.fail_depth:
            raise ConnectionError("fixture: desconexión simulada")
        b = dict(self.books[(market, symbol)])
        b["recv_ts"] = now_ms()
        return b

    async def klines(self, market, symbol, interval="1m", start_ms=None, limit=500):
        return [k for k in self.klines_data.get((market, symbol), []) if start_ms is None or k["open_time"] >= start_ms]

    async def funding(self, symbol):
        return {"symbol": symbol, "rate": "0.0001", "next_settle_ts": now_ms() + 3_600_000, "cycle_h": 8,
                "market_ts": now_ms(), "recv_ts": now_ms()}

    async def funding_history(self, symbol, page_size=50):
        return []

    async def close(self):
        pass


def trend_klines(n=120, start=100.0, step=0.15, t_end=None):
    """Velas ARTIFICIALES con tendencia alcista suave."""
    t_end = t_end or (now_ms() // 60000) * 60000 - 60000
    out = []
    for i in range(n):
        c = start + step * i + (0.3 if (n - 1 - i) % 2 == 0 else -0.3)  # zigzag: volatilidad realista
        out.append({"open_time": t_end - (n - 1 - i) * 60000, "open": c - step / 2, "high": c + 0.05, "low": c - step / 2 - 0.05,
                    "close": c, "volume": 10 + i % 7, "quote_volume": None, "recv_ts": now_ms()})
    return out
