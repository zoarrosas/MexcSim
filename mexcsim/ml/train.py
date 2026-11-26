"""Entrenamiento y evaluación. Se ejecuta en un PROCESO SEPARADO:

    python -m mexcsim.ml.train --db RUTA --out CARPETA --run-id ID [--min-trades N]

Lee la base de datos en modo solo lectura y escribe un artefacto + result.json en
--out (escrituras atómicas). El proceso principal registra el resultado.

Protocolo:
 1. Recopilación: velas cerradas de 1 min de todos los instrumentos con datos.
 2. Características (features.py) y etiquetas con horizonte H (solo si transcurrió).
 3. Separación CRONOLÓGICA global: 60 % entrenamiento, 20 % validación, 20 % prueba,
    con purga de H minutos en cada frontera (horizontes superpuestos) y paso de
    muestreo de 5 min para reducir solapamiento.
 4. Modelos: referencia a priori, regresión logística y MLP (32,16).
 5. Calibración Platt en validación; umbral elegido en validación; prueba intacta.
 6. Métricas de prueba: log-loss, Brier, AUC, ECE, expectativa NETA de costos por
    operación con IC 95 % bootstrap, drawdown, rotación, estabilidad en 3 bloques
    temporales, comparación contra la política de reglas sobre las mismas muestras.
 7. Controles de aceptación explícitos; si no se cumplen: candidato rechazado.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pickle
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np

from .features import FEATURES, HORIZON, build_features, build_labels, rule_signal_vector

STRIDE = 5
MIN_SAMPLES = 5000
MIN_SYMBOL_SAMPLES = 200
SPREAD_COST = 0.0002  # supuesto: 2 pb de costo de spread por operación ida y vuelta (aprox.)
MAX_SAMPLES = 400_000


def atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load_dataset(db_path: str, symbols: list[tuple[str, str]] | None = None, min_candles: int = 300,
                 progress=print):
    conn = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        fees = {}
        for m, s, rules in conn.execute("SELECT market, symbol, rules FROM instruments"):
            r = json.loads(rules)
            fees[(m, s)] = float(r.get("taker_fee") or 0)
        pairs = symbols or [(m, s) for m, s, n in conn.execute(
            "SELECT market, symbol, COUNT(*) FROM klines WHERE interval='1m' GROUP BY market, symbol") if n >= min_candles]
        Xs, rs, ts, mk, sy, costs = [], [], [], [], [], []
        for m, s in pairs:
            rows = conn.execute("SELECT open_time, close, volume FROM klines WHERE market=? AND symbol=? AND interval='1m' "
                                "ORDER BY open_time", (m, s)).fetchall()
            if len(rows) < min_candles:
                continue
            a = np.array(rows, dtype=float)
            t, c, v = a[:, 0].astype(np.int64), a[:, 1], a[:, 2]
            X, fv = build_features(t, c, v, m == "futuros")
            r, lv = build_labels(t, c)
            idx = np.where(fv & lv)[0]
            idx = idx[(t[idx] // 60_000) % STRIDE == 0]
            if len(idx) == 0:
                continue
            Xs.append(X[idx]); rs.append(r[idx]); ts.append(t[idx])
            mk += [m] * len(idx); sy += [s] * len(idx)
            costs.append(np.full(len(idx), 2 * fees.get((m, s), 0.001) + SPREAD_COST))
        if not Xs:
            return None
        X = np.vstack(Xs); r = np.concatenate(rs); t = np.concatenate(ts); cost = np.concatenate(costs)
        mk = np.array(mk); sy = np.array(sy)
        order = np.argsort(t, kind="stable")
        X, r, t, cost, mk, sy = X[order], r[order], t[order], cost[order], mk[order], sy[order]
        if len(t) > MAX_SAMPLES:
            sl = slice(len(t) - MAX_SAMPLES, None)
            X, r, t, cost, mk, sy = X[sl], r[sl], t[sl], cost[sl], mk[sl], sy[sl]
        return {"X": X, "r": r, "y": (r > 0).astype(int), "t": t, "cost": cost, "market": mk, "symbol": sy}
    finally:
        conn.close()


def chrono_split(t: np.ndarray, h: int = HORIZON, fr=(0.6, 0.8)):
    c1 = np.quantile(t, fr[0]); c2 = np.quantile(t, fr[1])
    purge = h * 60_000
    tr = t < c1 - purge
    va = (t >= c1) & (t < c2 - purge)
    te = t >= c2
    return tr, va, te, int(c1), int(c2)


def logloss(y, p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def brier(y, p):
    return float(np.mean((p - y) ** 2))


def auc(y, p):
    from sklearn.metrics import roc_auc_score
    return float(roc_auc_score(y, p)) if len(np.unique(y)) == 2 else float("nan")


def ece(y, p, bins=10):
    edges = np.linspace(0, 1, bins + 1)
    e = 0.0
    table = []
    for i in range(bins):
        m = (p >= edges[i]) & (p < edges[i + 1] if i < bins - 1 else p <= edges[i + 1])
        if m.sum():
            e += m.mean() * abs(p[m].mean() - y[m].mean())
            table.append({"desde": round(edges[i], 2), "n": int(m.sum()), "p_media": float(p[m].mean()),
                          "frecuencia": float(y[m].mean())})
    return float(e), table


def trade_returns(p, r, cost, mk, thr, allow_short=True):
    side = np.zeros(len(p))
    side[p >= thr] = 1
    if allow_short:
        side[(p <= 1 - thr) & (mk == "futuros")] = -1
    m = side != 0
    return side[m] * r[m] - cost[m], m


def strategy_stats(net: np.ndarray, t_sel: np.ndarray, days: float, rng=None):
    n = len(net)
    if n == 0:
        return {"operaciones": 0}
    rng = rng or np.random.default_rng(7)
    boots = [rng.choice(net, n, replace=True).mean() for _ in range(500)]
    eq = np.cumsum(net)
    dd = float(np.max(np.maximum.accumulate(eq) - eq)) if n else 0.0
    thirds = np.array_split(net, 3)
    return {"operaciones": int(n), "expectativa_neta": float(net.mean()), "desv": float(net.std()),
            "ic95": [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))],
            "aciertos": float((net > 0).mean()), "retorno_suma": float(net.sum()), "max_drawdown_suma": dd,
            "rotacion_por_dia": float(n / max(days, 1e-9)),
            "estabilidad_bloques": [float(x.mean()) if len(x) else None for x in thirds]}


class Platt:
    def __init__(self, a=1.0, b=0.0):
        self.a, self.b = a, b

    def fit(self, p, y):
        from sklearn.linear_model import LogisticRegression
        z = np.log(np.clip(p, 1e-6, 1 - 1e-6) / (1 - np.clip(p, 1e-6, 1 - 1e-6))).reshape(-1, 1)
        lr = LogisticRegression(C=1e6).fit(z, y)
        self.a, self.b = float(lr.coef_[0, 0]), float(lr.intercept_[0])
        return self

    def __call__(self, p):
        p = np.clip(p, 1e-6, 1 - 1e-6)
        z = np.log(p / (1 - p))
        return 1 / (1 + np.exp(-(self.a * z + self.b)))


class PriorModel:
    def __init__(self, p):
        self.p = p

    def predict_proba(self, X):
        return np.column_stack([np.full(len(X), 1 - self.p), np.full(len(X), self.p)])


def make_models(seed=0):
    from sklearn.linear_model import LogisticRegression
    from sklearn.neural_network import MLPClassifier
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    return {
        "logistica": make_pipeline(StandardScaler(), LogisticRegression(C=0.5, max_iter=500)),
        "mlp": make_pipeline(StandardScaler(), MLPClassifier(hidden_layer_sizes=(32, 16), alpha=1e-3,
                                                             early_stopping=True, validation_fraction=0.15,
                                                             max_iter=200, random_state=seed)),
    }


def run(db_path: str, out: Path, run_id: str, min_trades: int = 100, progress=print) -> dict:
    t0 = time.time()
    out.mkdir(parents=True, exist_ok=True)
    progress("Cargando datos")
    ds = load_dataset(db_path, progress=progress)
    if ds is None or len(ds["y"]) < MIN_SAMPLES:
        n = 0 if ds is None else int(len(ds["y"]))
        return {"estado": "datos_insuficientes", "muestras": n, "minimo": MIN_SAMPLES,
                "mensaje": f"Hay {n} muestras etiquetadas; se requieren {MIN_SAMPLES}"}
    X, y, r, t, cost, mk, sy = ds["X"], ds["y"], ds["r"], ds["t"], ds["cost"], ds["market"], ds["symbol"]
    tr, va, te, c1, c2 = chrono_split(t)
    if va.sum() < 500 or te.sum() < 500:
        return {"estado": "datos_insuficientes", "muestras": int(len(y)), "mensaje": "Validación o prueba demasiado pequeñas"}
    days_te = (t[te].max() - t[te].min()) / 86_400_000
    results = {}
    prior = PriorModel(float(y[tr].mean()))
    p_prior_te = prior.predict_proba(X[te])[:, 1]
    rule_s = rule_signal_vector(X[te])
    rule_net = (rule_s * r[te] - cost[te])[rule_s != 0]
    rules_ref = strategy_stats(rule_net, t[te][rule_s != 0], days_te)
    rules_ref["nota"] = "Reconstrucción de reglas con velas (sin filtro de spread histórico, volatilidad de 60 velas)"
    models = make_models()
    fitted = {}
    for name, mdl in models.items():
        progress(f"Entrenando {name}")
        mdl.fit(X[tr], y[tr])
        p_va_raw = mdl.predict_proba(X[va])[:, 1]
        cal = Platt().fit(p_va_raw, y[va])
        p_va = cal(p_va_raw)
        best = None
        for thr in np.arange(0.51, 0.66, 0.01):
            net, _ = trade_returns(p_va, r[va], cost[va], mk[va], thr)
            if len(net) >= max(30, min_trades // 3):
                score = net.mean()
                if best is None or score > best[1]:
                    best = (float(thr), float(score), int(len(net)))
        thr = best[0] if best else 0.6
        p_te = cal(mdl.predict_proba(X[te])[:, 1])
        net_te, sel = trade_returns(p_te, r[te], cost[te], mk[te], thr)
        e, table = ece(y[te], p_te)
        stats = strategy_stats(net_te, t[te][sel], days_te)
        per_market = {}
        for m in ("spot", "futuros"):
            mm = mk[te] == m
            if mm.sum() > 0:
                nm, _ = trade_returns(p_te[mm], r[te][mm], cost[te][mm], mk[te][mm], thr)
                per_market[m] = {"muestras": int(mm.sum()), "operaciones": int(len(nm)),
                                 "expectativa_neta": float(nm.mean()) if len(nm) else None}
        results[name] = {
            "umbral": thr, "validacion": {"umbral_elegido": best,
                                          "logloss": logloss(y[va], p_va)},
            "prueba": {"logloss": logloss(y[te], p_te), "brier": brier(y[te], p_te), "auc": auc(y[te], p_te),
                       "ece": e, "calibracion": table, **stats, "por_mercado": per_market},
            "platt": [cal.a, cal.b],
        }
        fitted[name] = (mdl, cal)
    base = {"logloss": logloss(y[te], p_prior_te), "brier": brier(y[te], p_prior_te), "p": prior.p}
    # Selección del candidato por validación (no por prueba)
    cand = max(results, key=lambda k: (results[k]["validacion"]["umbral_elegido"] or (0, -1e9))[1])
    R = results[cand]["prueba"]
    checks = {
        "operaciones_minimas": R.get("operaciones", 0) >= min_trades,
        "ic95_expectativa_positivo": bool(R.get("ic95") and R["ic95"][0] > 0),
        "mejor_que_referencia_logloss": R["logloss"] < base["logloss"],
        "calibracion_ece_menor_0_05": R["ece"] < 0.05,
        "supera_reglas": (R.get("expectativa_neta") or -1) > (rules_ref.get("expectativa_neta") or -1e9),
    }
    accepted = all(checks.values())
    counts = {}
    for m, s in zip(mk[tr], sy[tr]):
        counts[(m, s)] = counts.get((m, s), 0) + 1
    coverage = sorted([[m, s, n] for (m, s), n in counts.items() if n >= MIN_SYMBOL_SAMPLES])
    version = time.strftime("m%Y%m%d-%H%M%S", time.gmtime()) + f"-{cand}"
    mdl, cal = fitted[cand]
    artifact = {"version": version, "kind": cand, "pipeline": mdl, "platt": [cal.a, cal.b],
                "features": FEATURES, "horizon": HORIZON, "threshold": results[cand]["umbral"],
                "coverage": coverage, "created": time.time()}
    blob = pickle.dumps(artifact, protocol=pickle.HIGHEST_PROTOCOL)
    sha = hashlib.sha256(blob).hexdigest()
    atomic_write(out / "model.pkl", blob)
    res = {
        "estado": "aceptado" if accepted else "rechazado", "version": version, "tipo": cand,
        "artefacto": str(out / "model.pkl"), "sha256": sha,
        "especificacion": {"objetivo": "P(cierre[t+15m] > cierre[t])", "horizonte_min": HORIZON,
                           "caracteristicas": FEATURES, "paso_muestreo_min": STRIDE,
                           "separacion": {"entrenamiento_hasta": c1, "validacion_hasta": c2, "purga_min": HORIZON},
                           "costos": f"2×comisión taker pública + {SPREAD_COST * 1e4:.0f} pb spread (aprox.)",
                           "semilla": 0},
        "muestras": {"total": int(len(y)), "entrenamiento": int(tr.sum()), "validacion": int(va.sum()),
                     "prueba": int(te.sum()), "positivos_entrenamiento": float(y[tr].mean()),
                     "instrumentos": int(len(set(zip(mk, sy))))},
        "modelos": results, "referencia_apriori": base, "referencia_reglas": rules_ref,
        "controles": checks, "cobertura": coverage,
        "cobertura_por_mercado": {m: sum(1 for c in coverage if c[0] == m) for m in ("spot", "futuros")},
        "duracion_s": round(time.time() - t0, 1),
    }
    atomic_write(out / "result.json", json.dumps(res, ensure_ascii=False, indent=1, default=float).encode("utf-8"))
    return res


def load_artifact(path: str, expected_sha: str | None = None) -> dict:
    blob = Path(path).read_bytes()
    if expected_sha and hashlib.sha256(blob).hexdigest() != expected_sha:
        raise ValueError("El artefacto del modelo no coincide con su huella SHA-256 registrada")
    return pickle.loads(blob)  # artefacto propio, generado localmente y verificado por huella


def predict(artifact: dict, X: np.ndarray) -> np.ndarray:
    p = artifact["pipeline"].predict_proba(X)[:, 1]
    return Platt(*artifact["platt"])(p)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--min-trades", type=int, default=100)
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    def progress(msg):
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    try:
        res = run(a.db, out, a.run_id, a.min_trades, progress)
    except Exception as e:  # el proceso principal registra el fallo
        res = {"estado": "error", "mensaje": f"{type(e).__name__}: {e}"}
    if not (out / "result.json").exists() or res.get("estado") in ("datos_insuficientes", "error"):
        atomic_write(out / "result.json", json.dumps(res, ensure_ascii=False, default=float).encode("utf-8"))
    progress(f"Fin: {res.get('estado')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
