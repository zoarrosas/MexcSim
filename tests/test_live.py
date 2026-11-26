"""Comprobaciones con DATOS PÚBLICOS ACTUALES de MEXC (requieren red).

Se ejecutan solo con:  python -m pytest -m live tests/test_live.py
No usan fixtures artificiales ni escriben en la carpeta de datos habitual.
"""
import asyncio
import time

import pytest

from mexcsim.mexc import INTERVAL_MS, MexcClient

pytestmark = pytest.mark.live


def run(coro):
    return asyncio.run(coro)


async def _with_client(fn):
    c = MexcClient(timeout=15, retries=2)
    try:
        return await fn(c)
    finally:
        await c.close()


def test_live_catalogs_and_rules():
    async def go(c):
        s = await c.spot_catalog()
        f = await c.futures_catalog()
        return s, f
    s, f = run(_with_client(go))
    assert len(s) > 500 and len(f) > 300
    btc = next(x for x in s if x["symbol"] == "BTCUSDT")
    assert btc["tradable"] and float(btc["rules"]["qty_step"]) > 0 and float(btc["rules"]["min_notional"]) >= 0
    fb = next(x for x in f if x["symbol"] == "BTC_USDT")
    assert float(fb["rules"]["contract_size"]) > 0 and fb["rules"]["max_leverage"] >= 1


def test_live_prices_depth_and_clock():
    async def go(c):
        off = await c.sync_clock("spot")
        bt = await c.spot_book_tickers()
        ft = await c.futures_tickers()
        d1 = await c.depth("spot", "BTCUSDT", 10)
        d2 = await c.depth("futuros", "BTC_USDT", 10)
        return off, bt, ft, d1, d2
    off, bt, ft, d1, d2 = run(_with_client(go))
    assert abs(off) < 120_000
    assert len(bt) > 500 and len(ft) > 300
    assert d1["bids"][0][0] < d1["asks"][0][0] and d2["bids"][0][0] < d2["asks"][0][0]
    assert any(t.get("mark_price") for t in ft)


def test_live_klines_closed_only_both_markets():
    async def go(c):
        await c.sync_clock("spot"); await c.sync_clock("futuros")
        a = await c.klines("spot", "BTCUSDT", "1m", limit=30)
        b = await c.klines("futuros", "BTC_USDT", "1m", limit=30)
        h = await c.klines("spot", "BTCUSDT", "1h", limit=5)
        return a, b, h
    a, b, h = run(_with_client(go))
    now = time.time() * 1000
    for ks in (a, b):
        assert ks and all(k["open_time"] + 60_000 <= now + 10_000 for k in ks)
        assert all(y["open_time"] - x["open_time"] == 60_000 for x, y in zip(ks, ks[1:]))
    assert h and h[1]["open_time"] - h[0]["open_time"] == INTERVAL_MS["1h"]


def test_live_funding():
    async def go(c):
        return await c.funding("BTC_USDT"), await c.funding_history("BTC_USDT", 3)
    f, hist = run(_with_client(go))
    assert f["next_settle_ts"] > time.time() * 1000 - 60_000
    assert hist and "settle_ts" in hist[0]
