"""Controles de riesgo y dimensionamiento.

Regla central: el PRESUPUESTO POR ENTRADA limita la exposición nominal MÁS los
costos previstos (comisión estimada + deslizamiento máximo). El apalancamiento
solo reduce el margen requerido; NO aumenta la exposición permitida.
"""
from __future__ import annotations

from decimal import Decimal

from .simulator import D, D0, D1, floor_step, fmt


def size_entry(market: str, rules: dict, price: Decimal, budget: Decimal, slip_pct: Decimal) -> tuple[Decimal | None, str]:
    """Calcula la cantidad máxima que cabe en el presupuesto. Devuelve (cantidad, motivo)."""
    fee = D(rules.get("taker_fee"))
    worst = price * (D1 + slip_pct / 100)
    per_unit_cost_factor = D1 + fee
    if market == "spot":
        step = D(rules["qty_step"])
        qty = floor_step(budget / (worst * per_unit_cost_factor), step)
        min_notional = D(rules.get("min_notional"))
        if qty <= 0 or qty * price < min_notional or qty < D(rules.get("min_qty") or 0):
            need = max(min_notional, D(rules.get("min_qty") or 0) * price) * per_unit_cost_factor
            return None, f"El mínimo del instrumento (~{fmt(need.quantize(Decimal('0.0001')))} USDT con costos) excede el presupuesto por entrada"
        max_notional = D(rules.get("max_notional"))
        if max_notional > 0 and qty * price > max_notional:
            qty = floor_step(max_notional / price, step)
        return qty, "ok"
    cs = D(rules["contract_size"])
    step = D(rules["vol_step"])
    qty = floor_step(budget / (worst * cs * per_unit_cost_factor), step)
    if qty < D(rules["min_vol"]):
        need = D(rules["min_vol"]) * cs * worst * per_unit_cost_factor
        return None, f"El contrato mínimo (~{fmt(need.quantize(Decimal('0.0001')))} USDT nominal con costos) excede el presupuesto por entrada"
    qty = min(qty, D(rules["max_vol"]))
    return qty, "ok"


def min_entry_cost(market: str, rules: dict, price: Decimal) -> Decimal:
    fee = D(rules.get("taker_fee"))
    if market == "spot":
        return max(D(rules.get("min_notional")), D(rules.get("min_qty") or 0) * price) * (D1 + fee)
    return D(rules["min_vol"]) * D(rules["contract_size"]) * price * (D1 + fee)


def check_entry(*, market: str, symbol: str, base: str, side: str, risk: dict, policy: dict, valuation: dict,
                open_positions: list[dict], pending_orders: list[dict], qty: Decimal, price: Decimal,
                rules: dict, last_close_ts: int | None, now: int, data_fresh: bool, entries_allowed: bool) -> list[str]:
    """Devuelve la lista de bloqueos (vacía si la entrada está permitida)."""
    blocks = []
    if not entries_allowed:
        blocks.append("Entradas pausadas o desactivadas")
    if not data_fresh:
        blocks.append("Datos de precio o velas atrasados")
    mk = policy.get("mercados")
    if mk != "ambos" and ((mk == "spot") != (market == "spot")):
        blocks.append(f"Mercado {market} no habilitado por la política")
    if side == "short" and (market == "spot" or not risk.get("permitir_cortos")):
        blocks.append("Cortos no permitidos" if market == "futuros" else "Spot no admite cortos")
    if len(open_positions) >= int(risk["max_posiciones"]):
        blocks.append(f"Máximo global de posiciones alcanzado ({risk['max_posiciones']})")
    if any(p["market"] == market and p["symbol"] == symbol for p in open_positions):
        blocks.append("Ya existe una posición en este instrumento")
    if any(o["market"] == market and o["symbol"] == symbol and o["intent"] == "apertura" for o in pending_orders):
        blocks.append("Hay una orden de entrada pendiente en este instrumento")
    cool = int(policy.get("enfriamiento_min") or 0) * 60_000
    if last_close_ts and now - last_close_ts < cool:
        blocks.append(f"Enfriamiento activo ({(cool - (now - last_close_ts)) // 60000 + 1} min restantes)")
    cs = D(rules.get("contract_size", 1)) if market == "futuros" else D1
    notional = qty * cs * price
    lim_inst = D(risk["max_exposicion_instrumento"])
    cur_inst = D(valuation["exposicion_instrumento"].get(f"{market}:{symbol}", "0"))
    if cur_inst + notional > lim_inst:
        blocks.append(f"Superaría la exposición máxima por instrumento ({risk['max_exposicion_instrumento']} USDT)")
    lim_base = D(risk["max_exposicion_subyacente"])
    cur_base = D(valuation["exposicion_subyacente"].get(base, "0"))
    if cur_base + notional > lim_base:
        blocks.append(f"Superaría la exposición máxima del subyacente {base} sumando spot y futuros ({risk['max_exposicion_subyacente']} USDT)")
    if any(p["base"] == base and p["market"] != market for p in open_positions):
        # se permite solo si cabe en el límite por subyacente (ya comprobado); se informa
        pass
    lim = risk.get("limite_perdida_diaria")
    if lim is not None and D(valuation["resultado_diario"]) <= -D(lim):
        blocks.append(f"Límite de pérdida diaria alcanzado ({lim} USDT)")
    fee = D(rules.get("taker_fee"))
    slip = D(risk["max_deslizamiento_pct"]) / 100
    if market == "spot":
        need = notional * (D1 + slip) * (D1 + fee)
        avail = D(valuation["spot"]["disponible"])
    else:
        lev = Decimal(min(int(risk["apalancamiento"]), int(rules.get("max_leverage", 1))))
        if int(risk["apalancamiento"]) > int(rules.get("max_leverage", 1)):
            blocks.append(f"Apalancamiento {risk['apalancamiento']} superior al máximo del contrato ({rules.get('max_leverage')})")
        need = notional * (D1 + slip) / lev + notional * (D1 + slip) * fee
        avail = D(valuation["futuros"]["disponible"])
    if need > avail:
        blocks.append(f"Saldo disponible insuficiente: requiere {fmt(need.quantize(Decimal('0.0001')))}, disponible {fmt(avail.quantize(Decimal('0.0001')))}")
    budget = D(risk["presupuesto_entrada"])
    if notional * (D1 + slip) * (D1 + fee) > budget + Decimal("0.00000001"):
        blocks.append("La entrada con costos supera el presupuesto por entrada")
    return blocks
