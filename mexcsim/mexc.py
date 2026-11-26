"""Cliente de SOLO LECTURA para los endpoints públicos de MEXC.

Revisión de la documentación oficial y verificación contra respuestas reales:
2026-11-26 (ver docs/MEXC_API.md). Este módulo no tiene funciones de firma ni
de envío de órdenes: es imposible operar con dinero real a través de él.

Normaliza las respuestas a estructuras internas y detecta cambios de formato.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from decimal import Decimal
from typing import Any

import httpx

log = logging.getLogger("mexcsim.mexc")

SPOT_BASE = "https://api.mexc.com"
FUT_BASE = "https://contract.mexc.com"
FUT_WS = "wss://contract.mexc.com/edge"

# Intervalos de velas verificados el 2026-11-26 contra la API real.
SPOT_INTERVALS = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "60m", "4h": "4h", "1d": "1d"}
FUT_INTERVALS = {"1m": "Min1", "5m": "Min5", "15m": "Min15", "30m": "Min30", "1h": "Min60", "4h": "Hour4", "1d": "Day1"}
INTERVAL_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000,
               "4h": 14_400_000, "1d": 86_400_000}


class DataFormatError(Exception):
    """La respuesta no tiene la forma documentada (posible cambio de formato)."""


class RateLimited(Exception):
    pass


class RateLimiter:
    """Cubeta de fichas: distribuye las consultas en el tiempo."""

    def __init__(self, per_s: float, burst: int | None = None):
        self.rate = per_s
        self.capacity = burst or max(1, int(per_s))
        self.tokens = float(self.capacity)
        self.t = time.monotonic()
        self.lock = asyncio.Lock()
        self.blocked_until = 0.0

    async def acquire(self, cost: float = 1.0) -> None:
        cost = min(cost, float(self.capacity))  # una consulta pesada nunca puede bloquear para siempre
        async with self.lock:
            while True:
                now = time.monotonic()
                if now < self.blocked_until:
                    await asyncio.sleep(self.blocked_until - now)
                    continue
                self.tokens = min(self.capacity, self.tokens + (now - self.t) * self.rate)
                self.t = now
                if self.tokens >= cost:
                    self.tokens -= cost
                    return
                await asyncio.sleep((cost - self.tokens) / self.rate)

    def penalize(self, seconds: float) -> None:
        self.blocked_until = max(self.blocked_until, time.monotonic() + seconds)


def _req(d: dict, keys: tuple, ctx: str) -> None:
    missing = [k for k in keys if k not in d]
    if missing:
        raise DataFormatError(f"{ctx}: faltan campos {missing}")


def _dec(x) -> Decimal:
    return Decimal(str(x))


def _step_from_precision(p) -> Decimal:
    return Decimal(1).scaleb(-int(p))


class MexcClient:
    def __init__(self, timeout: float = 10.0, retries: int = 3, spot_rps: float = 8.0,
                 fut_rps: float = 6.0, on_event=None):
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=5.0),
                                      headers={"User-Agent": "mexcsim/1.0 (solo-lectura)"})
        self.retries = retries
        self.limit = {"spot": RateLimiter(spot_rps), "futuros": RateLimiter(fut_rps)}
        self.on_event = on_event or (lambda kind, detail, market=None: None)
        self.clock_offset_ms = {"spot": None, "futuros": None}
        self.last_ok = {"spot": 0, "futuros": 0}
        self.errors = {"spot": 0, "futuros": 0}
        self.requests = {"spot": 0, "futuros": 0}

    async def close(self):
        await self.http.aclose()

    async def _get(self, market: str, url: str, params: dict | None = None, cost: float = 1.0) -> Any:
        delay = 0.5
        last_exc: Exception | None = None
        for attempt in range(self.retries + 1):
            await self.limit[market].acquire(cost)
            try:
                self.requests[market] += 1
                r = await self.http.get(url, params=params)
                if r.status_code in (418, 429, 403):
                    ra = float(r.headers.get("Retry-After", "0") or 0)
                    wait = max(ra, 10.0 * (attempt + 1))
                    self.limit[market].penalize(wait)
                    self.on_event("limite_consultas", f"HTTP {r.status_code} en {url}; pausa {wait:.0f}s", market)
                    raise RateLimited(f"HTTP {r.status_code}")
                if r.status_code >= 500:
                    raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                if r.status_code >= 400:
                    raise DataFormatError(f"HTTP {r.status_code}: {r.text[:200]}")
                data = r.json()
                if market == "futuros":
                    if not isinstance(data, dict) or "success" not in data:
                        raise DataFormatError(f"{url}: respuesta sin 'success'")
                    if not data["success"]:
                        code = data.get("code")
                        if code == 510:
                            self.limit[market].penalize(10)
                            raise RateLimited("código 510")
                        raise DataFormatError(f"{url}: error {code} {data.get('message')}")
                    data = data.get("data")
                self.last_ok[market] = int(time.time() * 1000)
                return data
            except (httpx.TransportError, httpx.HTTPStatusError, RateLimited, json.JSONDecodeError) as e:
                last_exc = e
                self.errors[market] += 1
                if attempt < self.retries:
                    await asyncio.sleep(delay + random.uniform(0, delay / 2))
                    delay = min(delay * 2, 8.0)
                    continue
            except DataFormatError as e:
                self.errors[market] += 1
                self.on_event("formato", str(e), market)
                raise
        raise ConnectionError(f"{market}: sin respuesta válida tras {self.retries + 1} intentos ({last_exc})")

    # ------------------------------------------------------------------ reloj
    async def sync_clock(self, market: str) -> int | None:
        t0 = time.time() * 1000
        if market == "spot":
            d = await self._get("spot", SPOT_BASE + "/api/v3/time")
            server = int(d["serverTime"])
        else:
            server = int(await self._get("futuros", FUT_BASE + "/api/v1/contract/ping"))
        t1 = time.time() * 1000
        offset = int(server - (t0 + t1) / 2)  # positivo: proveedor adelantado
        self.clock_offset_ms[market] = offset
        return offset

    # -------------------------------------------------------------- catálogos
    async def spot_catalog(self) -> list[dict]:
        d = await self._get("spot", SPOT_BASE + "/api/v3/exchangeInfo", cost=10)
        if not isinstance(d, dict) or "symbols" not in d:
            raise DataFormatError("exchangeInfo sin 'symbols'")
        out = []
        for s in d["symbols"]:
            _req(s, ("symbol", "status", "baseAsset", "quoteAsset", "baseAssetPrecision", "quotePrecision"),
                 "exchangeInfo")
            size_prec = _dec(s.get("baseSizePrecision") or "0")
            qty_step = size_prec if size_prec > 0 else _step_from_precision(s["baseAssetPrecision"])
            tradable = (str(s["status"]) in ("1", "ENABLED") and bool(s.get("isSpotTradingAllowed"))
                        and int(s.get("tradeSideType", 1)) == 1 and "MARKET" in (s.get("orderTypes") or []))
            out.append({
                "market": "spot", "symbol": s["symbol"], "base": s["baseAsset"], "quote": s["quoteAsset"],
                "status": str(s["status"]), "tradable": tradable,
                "rules": {
                    "price_tick": str(_step_from_precision(s["quotePrecision"])),
                    "qty_step": str(qty_step),
                    "min_qty": str(qty_step),
                    "min_notional": str(_dec(s.get("quoteAmountPrecisionMarket") or s.get("quoteAmountPrecision") or "0")),
                    "max_notional": str(_dec(s.get("maxQuoteAmountMarket") or s.get("maxQuoteAmount") or "0")),
                    "taker_fee": str(_dec(s.get("takerCommission") or "0")),
                    "maker_fee": str(_dec(s.get("makerCommission") or "0")),
                    "trade_side_type": s.get("tradeSideType"),
                    "spot_allowed": bool(s.get("isSpotTradingAllowed")),
                    "st": bool(s.get("st", False)),
                    "nota": "qty_step=baseSizePrecision (interpretación); comisiones públicas del símbolo",
                },
            })
        return out

    async def futures_catalog(self) -> list[dict]:
        d = await self._get("futuros", FUT_BASE + "/api/v1/contract/detail", cost=5)
        if not isinstance(d, list):
            raise DataFormatError("contract/detail no es una lista")
        out = []
        for s in d:
            _req(s, ("symbol", "baseCoin", "quoteCoin", "contractSize", "priceUnit", "volUnit", "minVol",
                     "maxVol", "minLeverage", "maxLeverage", "state"), "contract/detail")
            tradable = int(s["state"]) == 0 and bool(s.get("apiAllowed", True)) and not s.get("isHidden", False) \
                and int(s.get("futureType", 1)) == 1
            out.append({
                "market": "futuros", "symbol": s["symbol"], "base": s["baseCoin"], "quote": s["quoteCoin"],
                "status": str(s["state"]), "tradable": tradable,
                "rules": {
                    "contract_size": str(_dec(s["contractSize"])),
                    "price_tick": str(_dec(s["priceUnit"])),
                    "vol_step": str(_dec(s["volUnit"])),
                    "min_vol": str(_dec(s["minVol"])),
                    "max_vol": str(_dec(s["maxVol"])),
                    "min_leverage": int(s["minLeverage"]),
                    "max_leverage": int(s["maxLeverage"]),
                    "taker_fee": str(_dec(s.get("takerFeeRate", 0))),
                    "maker_fee": str(_dec(s.get("makerFeeRate", 0))),
                    "mmr": str(_dec(s.get("maintenanceMarginRate", 0))),
                    "imr": str(_dec(s.get("initialMarginRate", 0))),
                    "settle": s.get("settleCoin"),
                    "api_allowed": bool(s.get("apiAllowed", True)),
                    "nota": "Contratos perpetuos; comisiones públicas por contrato (pueden diferir por nivel de usuario)",
                },
            })
        return out

    # ---------------------------------------------------------------- precios
    async def spot_book_tickers(self) -> list[dict]:
        d = await self._get("spot", SPOT_BASE + "/api/v3/ticker/bookTicker", cost=1)
        if not isinstance(d, list):
            raise DataFormatError("bookTicker no es una lista")
        recv = int(time.time() * 1000)
        out = []
        for t in d:
            if not all(k in t for k in ("symbol", "bidPrice", "askPrice")):
                continue
            out.append({"market": "spot", "symbol": t["symbol"], "bid": t["bidPrice"], "ask": t["askPrice"],
                        "bid_qty": t.get("bidQty"), "ask_qty": t.get("askQty"), "market_ts": None,
                        "recv_ts": recv, "source": "rest:bookTicker"})
        return out

    async def spot_24h(self) -> list[dict]:
        d = await self._get("spot", SPOT_BASE + "/api/v3/ticker/24hr", cost=40)
        if not isinstance(d, list):
            raise DataFormatError("ticker/24hr no es una lista")
        out = []
        for t in d:
            if "symbol" not in t:
                continue
            out.append({"symbol": t["symbol"], "last": t.get("lastPrice"),
                        "quote_volume_24h": float(t.get("quoteVolume") or 0),
                        "market_ts": int(t["closeTime"]) if t.get("closeTime") else None})
        return out

    @staticmethod
    def normalize_futures_ticker(t: dict, recv: int, source: str) -> dict:
        return {"market": "futuros", "symbol": t["symbol"], "bid": str(t.get("bid1")), "ask": str(t.get("ask1")),
                "bid_qty": None, "ask_qty": None, "last": str(t.get("lastPrice")),
                "quote_volume_24h": float(t.get("amount24") or 0),
                "mark_price": str(t.get("fairPrice")) if t.get("fairPrice") is not None else None,
                "index_price": str(t.get("indexPrice")) if t.get("indexPrice") is not None else None,
                "funding_rate": str(t.get("fundingRate")) if t.get("fundingRate") is not None else None,
                "market_ts": int(t["timestamp"]) if t.get("timestamp") else None, "recv_ts": recv,
                "source": source}

    async def futures_tickers(self) -> list[dict]:
        d = await self._get("futuros", FUT_BASE + "/api/v1/contract/ticker")
        if not isinstance(d, list):
            raise DataFormatError("contract/ticker no es una lista")
        recv = int(time.time() * 1000)
        return [self.normalize_futures_ticker(t, recv, "rest:ticker") for t in d
                if "symbol" in t and t.get("bid1") is not None and t.get("ask1") is not None]

    async def depth(self, market: str, symbol: str, limit: int = 20) -> dict:
        recv = int(time.time() * 1000)
        if market == "spot":
            d = await self._get("spot", SPOT_BASE + "/api/v3/depth", {"symbol": symbol, "limit": limit})
            _req(d, ("bids", "asks"), "depth")
            bids = [(_dec(p), _dec(q)) for p, q, *_ in d["bids"]]
            asks = [(_dec(p), _dec(q)) for p, q, *_ in d["asks"]]
            mts = None
        else:
            d = await self._get("futuros", FUT_BASE + f"/api/v1/contract/depth/{symbol}", {"limit": limit})
            _req(d, ("bids", "asks"), "contract/depth")
            bids = [(_dec(r[0]), _dec(r[1])) for r in d["bids"]]
            asks = [(_dec(r[0]), _dec(r[1])) for r in d["asks"]]
            mts = d.get("timestamp")
        if bids and asks and bids[0][0] >= asks[0][0]:
            raise DataFormatError(f"libro cruzado en {symbol}")
        # En futuros la cantidad está en contratos; en spot en unidades del activo base.
        return {"market": market, "symbol": symbol, "bids": bids, "asks": asks, "market_ts": mts,
                "recv_ts": recv, "unit": "contratos" if market == "futuros" else "base"}

    async def klines(self, market: str, symbol: str, interval: str = "1m", start_ms: int | None = None,
                     limit: int = 500) -> list[dict]:
        """Devuelve SOLO velas cerradas, ordenadas, con open_time en ms."""
        now = int(time.time() * 1000)
        ims = INTERVAL_MS[interval]
        recv = now
        out = []
        if market == "spot":
            p = {"symbol": symbol, "interval": SPOT_INTERVALS[interval], "limit": min(limit, 1000)}
            if start_ms is not None:
                p["startTime"] = start_ms
            d = await self._get("spot", SPOT_BASE + "/api/v3/klines", p)
            if not isinstance(d, list):
                raise DataFormatError("klines no es una lista")
            for r in d:
                if len(r) < 6:
                    raise DataFormatError("vela spot incompleta")
                out.append({"open_time": int(r[0]), "open": float(r[1]), "high": float(r[2]), "low": float(r[3]),
                            "close": float(r[4]), "volume": float(r[5]),
                            "quote_volume": float(r[7]) if len(r) > 7 and r[7] is not None else None})
        else:
            p = {"interval": FUT_INTERVALS[interval]}
            if start_ms is not None:
                p["start"] = start_ms // 1000
            else:
                p["start"] = (now - ims * min(limit, 2000)) // 1000
            d = await self._get("futuros", FUT_BASE + f"/api/v1/contract/kline/{symbol}", p)
            _req(d, ("time", "open", "close", "high", "low", "vol"), "contract/kline")
            n = len(d["time"])
            if any(len(d[k]) != n for k in ("open", "close", "high", "low", "vol")):
                raise DataFormatError("vela de futuros con columnas de distinto largo")
            for i in range(n):
                out.append({"open_time": int(d["time"][i]) * 1000, "open": float(d["open"][i]),
                            "high": float(d["high"][i]), "low": float(d["low"][i]), "close": float(d["close"][i]),
                            "volume": float(d["vol"][i]),
                            "quote_volume": float(d["amount"][i]) if "amount" in d else None})
        # velas cerradas: open_time + intervalo <= ahora (con reloj del proveedor si se conoce)
        off = self.clock_offset_ms.get(market) or 0
        closed = [k for k in out if k["open_time"] + ims <= now + off]
        for k in closed:
            k["recv_ts"] = recv
        closed.sort(key=lambda k: k["open_time"])
        return closed

    async def funding(self, symbol: str) -> dict:
        d = await self._get("futuros", FUT_BASE + f"/api/v1/contract/funding_rate/{symbol}")
        _req(d, ("fundingRate", "nextSettleTime"), "funding_rate")
        return {"symbol": symbol, "rate": str(d["fundingRate"]), "next_settle_ts": int(d["nextSettleTime"]),
                "cycle_h": int(d.get("collectCycle") or 8), "market_ts": d.get("timestamp"),
                "recv_ts": int(time.time() * 1000)}

    async def funding_history(self, symbol: str, page_size: int = 50) -> list[dict]:
        d = await self._get("futuros", FUT_BASE + "/api/v1/contract/funding_rate/history",
                            {"symbol": symbol, "page_num": 1, "page_size": page_size})
        rows = d.get("resultList", []) if isinstance(d, dict) else []
        return [{"rate": str(r["fundingRate"]), "settle_ts": int(r["settleTime"])} for r in rows
                if "fundingRate" in r and "settleTime" in r]
