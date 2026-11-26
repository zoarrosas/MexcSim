"""Valoración de la cartera simulada.

Definiciones:
* Spot (solo largos): valor = cantidad × mejor precio de compra (bid), es decir,
  lo que se obtendría al vender ahora sin deslizamiento adicional.
* Futuros: resultado no realizado = lado × (precio justo − entrada) × contratos ×
  tamaño de contrato. Si falta el precio justo se usa el precio medio (bid+ask)/2.
* Patrimonio = efectivo spot + reservado spot + valor de posiciones spot
  + efectivo futuros + resultado no realizado de futuros.
  (El margen de futuros es parte del efectivo de futuros: no se suma dos veces.)
* El resultado no realizado incluye las comisiones de entrada ya pagadas, de modo
  que comprar no aparece como pérdida salvo por los costos reales.
* Un precio con más de `stale_ms` de antigüedad marca la posición como ATRASADA.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

from .db import Database, now_ms
from .simulator import Broker, D, D0, Q8, fmt


def f8(x) -> str:
    return fmt(D(x).quantize(Q8))


def day_start_ms(ts: int) -> int:
    d = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)


def valuation(db: Database, broker: Broker, price_fn, now: int | None = None, stale_ms: int = 15000) -> dict:
    now = now or now_ms()
    if not broker.accounts_exist():
        return {"inicializada": False}
    accs = {a["name"]: a for a in broker.accounts()}
    positions = []
    spot_value = D0
    unreal_fut = D0
    unreal_net_total = D0
    stale = 0
    exposure_sym = defaultdict(lambda: D0)
    exposure_base = defaultdict(lambda: D0)
    for p in broker.open_positions():
        px = price_fn(p["market"], p["symbol"]) or {}
        qty = D(p["qty"])
        cs = D(p["contract_size"] or 1)
        bid, ask = D(px.get("bid")), D(px.get("ask"))
        age = now - px["recv_ts"] if px.get("recv_ts") else None
        is_stale = age is None or age > stale_ms
        stale += 1 if is_stale else 0
        if p["market"] == "spot":
            mark = bid if bid > 0 else D(p["entry_price"])
            value = qty * mark
            unreal = value - D(p["cost_basis"]) - D(p["entry_fees_open"])
            spot_value += value
            notional = value
        else:
            mp = D(px.get("mark")) if px.get("mark") else ((bid + ask) / 2 if bid > 0 and ask > 0 else D(p["entry_price"]))
            mark = mp
            sign = 1 if p["side"] == "long" else -1
            gross = sign * (mark - D(p["entry_price"])) * qty * cs
            unreal = gross - D(p["entry_fees_open"])
            unreal_fut += gross  # la comisión de entrada ya se descontó del efectivo
            notional = qty * cs * mark
        unreal_net_total += unreal
        exposure_sym[f"{p['market']}:{p['symbol']}"] += notional
        exposure_base[p["base"]] += notional
        positions.append({**p, "mark": f8(mark), "unrealized": f8(unreal), "notional": f8(notional),
                          "stale": is_stale, "price_age_ms": age,
                          "pnl_pct": f8((unreal / (D(p["cost_basis"]) if p["market"] == "spot" else D(p["margin"]) or 1) * 100)
                                         .quantize(Decimal("0.01"))) if (D(p["cost_basis"]) or D(p["margin"])) else "0"})
    s, f = accs["spot"], accs["futuros"]
    equity = s["cash"] + s["reserved"] + spot_value + f["cash"] + unreal_fut
    realized = sum((D(r["realized_pnl"]) for r in db.query("SELECT realized_pnl FROM positions")), D0)
    fees = sum((D(r["fee"]) for r in db.query("SELECT fee FROM fills")), D0)
    funding = sum((D(r["amount"]) for r in db.query("SELECT amount FROM funding_applied")), D0)
    deposits = sum((D(r["amount"]) for r in db.query(
        "SELECT amount FROM ledger WHERE kind IN ('deposito_inicial','ajuste_capital')")), D0)
    peak_row = db.one("SELECT MAX(CAST(equity AS REAL)) m FROM equity_curve")
    peak = max(D(peak_row["m"]) if peak_row and peak_row["m"] is not None else equity, equity)
    dd = (D(1) - equity / peak) if peak > 0 else D0
    ds = day_start_ms(now)
    first_today = db.one("SELECT equity FROM equity_curve WHERE ts>=? ORDER BY ts LIMIT 1", (ds,))
    prev_close = db.one("SELECT equity FROM equity_curve WHERE ts<? ORDER BY ts DESC LIMIT 1", (ds,))
    day_ref = D(prev_close["equity"]) if prev_close else (D(first_today["equity"]) if first_today else deposits)
    adj_today = sum((D(r["amount"]) for r in db.query(
        "SELECT amount FROM ledger WHERE kind='ajuste_capital' AND ts>=?", (ds,))), D0)
    daily = equity - day_ref - adj_today
    return {
        "inicializada": True, "ts": now,
        "patrimonio": f8(equity), "capital_aportado": f8(deposits),
        "resultado_acumulado": f8(equity - deposits),
        "resultado_diario": f8(daily), "dia_utc_desde": ds,
        "resultado_realizado": f8(realized),
        "resultado_no_realizado": f8(unreal_net_total),
        "comisiones": f8(fees), "funding": f8(funding),
        "spot": {"efectivo": f8(s["cash"]), "reservado": f8(s["reserved"]), "valor_posiciones": f8(spot_value),
                 "disponible": f8(s["cash"] - s["reserved"])},
        "futuros": {"efectivo": f8(f["cash"]), "reservado": f8(f["reserved"]), "margen_usado": f8(f["margin_used"]),
                    "no_realizado": f8(unreal_fut),
                    "disponible": f8(f["cash"] + min(unreal_fut, D0) - f["margin_used"] - f["reserved"])},
        "exposicion_total": f8(sum(exposure_sym.values(), D0)),
        "exposicion_instrumento": {k: f8(v) for k, v in exposure_sym.items()},
        "exposicion_subyacente": {k: f8(v) for k, v in exposure_base.items()},
        "drawdown_pct": f8((dd * 100).quantize(Decimal("0.01"))),
        "posiciones": positions, "posiciones_atrasadas": stale,
        "unrealized_fut_raw": unreal_fut,
    }


def record_equity(db: Database, val: dict, session_id: int | None) -> None:
    if not val.get("inicializada"):
        return
    peak = db.scalar("SELECT MAX(CAST(equity AS REAL)) FROM equity_curve")
    eq = D(val["patrimonio"])
    peak = max(D(peak) if peak is not None else eq, eq)
    dd = (1 - eq / peak) if peak > 0 else D0
    realized_cum = val["resultado_realizado"]
    db.execute(
        "INSERT OR REPLACE INTO equity_curve(ts,equity,cash,positions_value,margin_used,unrealized,realized_cum,fees_cum,"
        "funding_cum,stale_positions,drawdown,session_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (val["ts"], val["patrimonio"],
         f8(D(val["spot"]["efectivo"]) + D(val["futuros"]["efectivo"])),
         val["spot"]["valor_posiciones"], val["futuros"]["margen_usado"], val["resultado_no_realizado"],
         realized_cum, val["comisiones"], val["funding"], val["posiciones_atrasadas"], f8(dd), session_id))
