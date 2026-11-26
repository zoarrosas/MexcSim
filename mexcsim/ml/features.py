"""Características y etiquetas (definidas ANTES de evaluar; ver docs/APRENDIZAJE.md).

Objetivo: probabilidad de que el cierre de 1 min suba en el horizonte H=15 min.
Etiqueta y = 1 si cierre[t+H] / cierre[t] − 1 > 0, solo cuando las velas t..t+H
existen, están cerradas y son contiguas (sin huecos). Nunca se usa información
posterior a t para construir las características de t.

Este mismo código se usa en entrenamiento y en inferencia en vivo.
"""
from __future__ import annotations

import math

import numpy as np

HORIZON = 15
LOOKBACK = 60
STEP_MS = 60_000
FEATURES = ["ret1", "ret5", "ret15", "ret30", "ret60", "vol15", "vol60", "ema9_21", "ema21_60",
            "rango60", "volz60", "hora_sin", "hora_cos", "es_futuros"]


def _ema(x: np.ndarray, n: int) -> np.ndarray:
    a = 2.0 / (n + 1)
    out = np.empty(len(x))
    acc = x[0]
    for i, v in enumerate(x):
        acc = a * v + (1 - a) * acc
        out[i] = acc
    return out


def contiguous_ok(t: np.ndarray) -> np.ndarray:
    """ok[i] = True si las velas i-LOOKBACK..i son contiguas."""
    d = np.diff(t) == STEP_MS
    bad = np.concatenate([[1], (~d).astype(int)])
    cs = np.cumsum(bad)
    ok = np.zeros(len(t), dtype=bool)
    for i in range(LOOKBACK, len(t)):
        ok[i] = cs[i] - cs[i - LOOKBACK] == 0
    return ok


def build_features(t: np.ndarray, c: np.ndarray, v: np.ndarray, is_fut: bool) -> tuple[np.ndarray, np.ndarray]:
    """Devuelve (X, válido) para cada índice. Solo usa datos ≤ i."""
    n = len(c)
    X = np.full((n, len(FEATURES)), np.nan)
    if n <= LOOKBACK:
        return X, np.zeros(n, dtype=bool)
    lc = np.log(np.maximum(c, 1e-12))
    lr = np.concatenate([[0.0], np.diff(lc)])
    e9, e21, e60 = _ema(c, 9), _ema(c, 21), _ema(c, 60)
    lv = np.log1p(np.maximum(v, 0))
    ok = contiguous_ok(t)
    for i in range(LOOKBACK, n):
        if not ok[i]:
            continue
        w = c[i - LOOKBACK + 1:i + 1]
        hi, lo = w.max(), w.min()
        lvw = lv[i - LOOKBACK + 1:i + 1]
        sd = lvw.std()
        hour = (t[i] // 3_600_000) % 24
        X[i] = [
            lc[i] - lc[i - 1], lc[i] - lc[i - 5], lc[i] - lc[i - 15], lc[i] - lc[i - 30], lc[i] - lc[i - 60],
            lr[i - 14:i + 1].std(), lr[i - 59:i + 1].std(),
            e9[i] / e21[i] - 1, e21[i] / e60[i] - 1,
            (c[i] - lo) / (hi - lo) if hi > lo else 0.5,
            (lv[i] - lvw.mean()) / sd if sd > 0 else 0.0,
            math.sin(2 * math.pi * hour / 24), math.cos(2 * math.pi * hour / 24),
            1.0 if is_fut else 0.0,
        ]
    valid = ok & np.all(np.isfinite(X), axis=1)
    return X, valid


def build_labels(t: np.ndarray, c: np.ndarray, h: int = HORIZON) -> tuple[np.ndarray, np.ndarray]:
    """Retorno futuro y validez. Inválido si el horizonte no ha transcurrido o hay huecos."""
    n = len(c)
    r = np.full(n, np.nan)
    valid = np.zeros(n, dtype=bool)
    for i in range(n - h):
        if t[i + h] - t[i] == h * STEP_MS:
            r[i] = c[i + h] / c[i] - 1
            valid[i] = True
    return r, valid


def rule_signal_vector(X: np.ndarray, ret_min: float = 0.002, vol_min: float = 0.0003, vol_max: float = 0.02):
    """Señal de la política de reglas reconstruida con las mismas características
    (sin filtro de spread, que no existe en el histórico de velas). +1 / −1 / 0."""
    ema_up = X[:, FEATURES.index("ema9_21")] > 0
    ret15 = np.expm1(X[:, FEATURES.index("ret15")])
    vol = X[:, FEATURES.index("vol60")]
    ok = (vol >= vol_min) & (vol <= vol_max)
    s = np.zeros(len(X))
    s[ema_up & (ret15 >= ret_min) & ok] = 1
    s[(~ema_up) & (ret15 <= -ret_min) & ok] = -1
    return s
