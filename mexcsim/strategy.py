"""Políticas de decisión. Una sola función produce la decisión que se registra,
se muestra en la interfaz y genera (o no) la orden.

Política «reglas_tendencia_v1» (velas CERRADAS de 1 minuto):
  Indicadores
    ema_r = EMA(cierre, 9), ema_l = EMA(cierre, 21)
    ret15 = cierre[t] / cierre[t-15] − 1
    vol30 = desviación estándar de los retornos logarítmicos de 1 min (30 velas)
    spread_bps = (ask − bid) / precio medio × 10 000
  Calentamiento: al menos 60 velas cerradas contiguas (sin huecos en las últimas 60).
  ENTRADA LARGA  si ema_r > ema_l, cierre > ema_r, ret15 ≥ +RET_MIN,
                 VOL_MIN ≤ vol30 ≤ VOL_MAX, spread_bps ≤ SPREAD_MAX.
  ENTRADA CORTA  (solo futuros, si se permiten cortos) condiciones espejo:
                 ema_r < ema_l, cierre < ema_r, ret15 ≤ −RET_MIN, mismos filtros.
  SALIDAS (posición abierta; se evalúan en este orden)
    stop:      precio ejecutable (bid en largos, ask en cortos) cruza el stop
    objetivo:  orden límite en reposo al precio objetivo (simulada localmente)
    tiempo:    se alcanzó el tiempo máximo de permanencia
    reversión: en largos ema_r < ema_l; en cortos ema_r > ema_l (vela cerrada)
  MANTENER si hay posición y no aplica ninguna salida; ESPERAR si no hay señal.
  BLOQUEADA si hay señal de entrada pero algún control de riesgo la impide.

Política «modelo»: entra en largo si P(sube) ≥ umbral y en corto si
P(sube) ≤ 1 − umbral, con los mismos filtros de calentamiento y spread. Solo se
aplica en instrumentos dentro de la cobertura del modelo seleccionado.
Política «hibrida»: requiere señal de reglas Y confirmación del modelo.
"""
from __future__ import annotations

import hashlib
import math

import numpy as np

RULE_PARAMS = {"ema_rapida": 9, "ema_lenta": 21, "ret_ventana": 15, "ret_min": 0.002, "vol_ventana": 30,
               "vol_min": 0.0003, "vol_max": 0.02, "spread_max_bps": 15.0, "calentamiento": 60}

ACTIONS = {
    "entrada_larga": "Entrada larga", "entrada_corta": "Entrada corta", "mantener": "Mantener",
    "esperar": "Esperar", "salida_stop": "Salida por stop", "salida_objetivo": "Salida por objetivo",
    "salida_tiempo": "Salida por tiempo", "salida_reversion": "Salida por reversión",
    "bloqueada": "Operación bloqueada", "salida_manual": "Salida manual",
}


def ema(x: np.ndarray, n: int) -> np.ndarray:
    a = 2.0 / (n + 1)
    out = np.empty_like(x, dtype=float)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out


def indicators(open_times: np.ndarray, closes: np.ndarray, p: dict = RULE_PARAMS) -> dict | None:
    n = p["calentamiento"]
    if len(closes) < n:
        return {"calentando": True, "velas": int(len(closes))}
    tail_t = open_times[-n:]
    if np.any(np.diff(tail_t) != 60_000):
        return {"calentando": True, "velas": int(len(closes)), "hueco": True}
    c = closes[-max(n * 3, 200):]
    er = ema(c, p["ema_rapida"])[-1]
    el = ema(c, p["ema_lenta"])[-1]
    ret = closes[-1] / closes[-1 - p["ret_ventana"]] - 1
    lr = np.diff(np.log(closes[-(p["vol_ventana"] + 1):]))
    vol = float(np.std(lr))
    return {"calentando": False, "ema_r": float(er), "ema_l": float(el), "ret15": float(ret), "vol30": vol,
            "cierre": float(closes[-1]), "velas": int(len(closes))}


def rule_signal(ind: dict, spread_bps: float | None, market: str, allow_short: bool, p: dict = RULE_PARAMS):
    """Devuelve (acción, motivos)."""
    if ind is None or ind.get("calentando"):
        why = "Hueco en las últimas velas" if ind and ind.get("hueco") else f"Calentamiento: {ind.get('velas', 0) if ind else 0}/{p['calentamiento']} velas"
        return "esperar", [why]
    reasons = []
    filt_ok = True
    if spread_bps is None or spread_bps > p["spread_max_bps"]:
        filt_ok = False
        reasons.append(f"Spread {spread_bps if spread_bps is None else round(spread_bps, 2)} bps > {p['spread_max_bps']}")
    if not (p["vol_min"] <= ind["vol30"] <= p["vol_max"]):
        filt_ok = False
        reasons.append(f"Volatilidad {ind['vol30']:.5f} fuera de [{p['vol_min']}, {p['vol_max']}]")
    up = ind["ema_r"] > ind["ema_l"] and ind["cierre"] > ind["ema_r"] and ind["ret15"] >= p["ret_min"]
    dn = ind["ema_r"] < ind["ema_l"] and ind["cierre"] < ind["ema_r"] and ind["ret15"] <= -p["ret_min"]
    trend = f"EMA9 {'>' if ind['ema_r'] > ind['ema_l'] else '<'} EMA21, ret15 {ind['ret15'] * 100:.3f}%"
    if up and filt_ok:
        return "entrada_larga", [f"Tendencia alcista: {trend}", "Filtros de spread y volatilidad superados"]
    if dn and filt_ok:
        if market == "futuros" and allow_short:
            return "entrada_corta", [f"Tendencia bajista: {trend}", "Filtros de spread y volatilidad superados"]
        return "esperar", [f"Señal bajista ({trend}) sin cortos permitidos en {market}"]
    return "esperar", reasons + [f"Sin señal: {trend}"]


def model_signal(prob_up: float | None, threshold: float, ind: dict, spread_bps, market: str, allow_short: bool,
                 covered: bool, p: dict = RULE_PARAMS):
    if not covered:
        return "esperar", ["Instrumento fuera de la cobertura del modelo seleccionado"]
    if prob_up is None:
        return "esperar", ["Sin pronóstico disponible"]
    if ind is None or ind.get("calentando"):
        return "esperar", ["Calentamiento de datos incompleto"]
    if spread_bps is None or spread_bps > p["spread_max_bps"]:
        return "esperar", [f"Spread fuera de límite ({spread_bps})"]
    if prob_up >= threshold:
        return "entrada_larga", [f"P(sube)={prob_up:.3f} ≥ {threshold}"]
    if prob_up <= 1 - threshold:
        if market == "futuros" and allow_short:
            return "entrada_corta", [f"P(sube)={prob_up:.3f} ≤ {1 - threshold:.2f}"]
        return "esperar", [f"P(sube)={prob_up:.3f} bajista sin cortos permitidos"]
    return "esperar", [f"P(sube)={prob_up:.3f} dentro de la zona neutral"]


def exit_signal(pos: dict, bid: float, ask: float, ind: dict | None, now: int):
    """Salidas que dependen de precio/tiempo/reversión (el objetivo lo gestiona la orden en reposo)."""
    long = pos["side"] == "long"
    px = bid if long else ask
    stop = float(pos["stop_price"])
    if (long and px <= stop) or ((not long) and px >= stop):
        return "salida_stop", [f"Precio ejecutable {px} cruzó el stop {stop}"]
    if pos.get("max_hold_until") and now >= int(pos["max_hold_until"]):
        return "salida_tiempo", ["Tiempo máximo de permanencia alcanzado"]
    if ind and not ind.get("calentando"):
        if long and ind["ema_r"] < ind["ema_l"]:
            return "salida_reversion", ["Reversión: EMA9 cruzó por debajo de EMA21"]
        if (not long) and ind["ema_r"] > ind["ema_l"]:
            return "salida_reversion", ["Reversión: EMA9 cruzó por encima de EMA21"]
    return "mantener", ["Posición abierta sin condición de salida"]


def decision_id(market: str, symbol: str, policy: str, candle_ts: int, kind: str) -> str:
    raw = f"{market}|{symbol}|{policy}|{candle_ts}|{kind}"
    return hashlib.sha1(raw.encode()).hexdigest()[:20]


def spread_bps(bid: float, ask: float) -> float | None:
    if not bid or not ask or bid <= 0 or ask <= 0 or ask < bid:
        return None
    mid = (bid + ask) / 2
    return (ask - bid) / mid * 10_000


def finite(x) -> bool:
    try:
        return math.isfinite(float(x))
    except Exception:
        return False
