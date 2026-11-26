"""Cadena de aprendizaje con velas ARTIFICIALES (fixture)."""
import json
import time

import numpy as np

from mexcsim.config import SystemConfig
from mexcsim.ml.features import HORIZON, build_features, build_labels
from mexcsim.ml.manager import ModelManager
from mexcsim.ml.train import chrono_split, load_artifact, predict, run


def synth_db(db, n_sym=8, n=4200, seed=1):
    rng = np.random.default_rng(seed)
    t0 = (int(time.time() * 1000) // 60000 - n - 5) * 60000
    rows = []
    for s in range(n_sym):
        m = "spot" if s % 2 == 0 else "futuros"
        sym = f"SYN{s}USDT" if m == "spot" else f"SYN{s}_USDT"
        db.execute("INSERT INTO instruments VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (m, sym, f"SYN{s}", "USDT", "1", 1, json.dumps({"taker_fee": "0.0002"}), 0, 0, None, "fixture"))
        r = np.zeros(n)
        e = rng.normal(0, 0.002, n)
        for i in range(1, n):
            r[i] = 0.25 * r[i - 1] + e[i]  # autocorrelación: patrón aprendible
        c = 100 * np.exp(np.cumsum(r))
        for i in range(n):
            rows.append((m, sym, "1m", t0 + i * 60000, c[i], c[i] * 1.001, c[i] * 0.999, c[i], 10.0, None, 0, "fixture"))
    db.executemany("INSERT INTO klines VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)


def test_labels_require_elapsed_horizon_and_no_gaps():
    t = np.arange(100, dtype=np.int64) * 60000
    c = np.linspace(1, 2, 100)
    r, v = build_labels(t, c)
    assert not v[-HORIZON:].any() and v[0]
    t2 = t.copy(); t2[50:] += 60000  # hueco
    _, v2 = build_labels(t2, c)
    assert not v2[40] and v2[51]
    t3 = np.arange(200, dtype=np.int64) * 60000
    t3[50:] += 60000
    X, fv = build_features(t3, np.linspace(1, 2, 200), np.ones(200), False)
    assert not fv[109] and fv[110]  # la ventana de 60 velas no puede cruzar el hueco


def test_features_are_causal():
    rng = np.random.default_rng(0)
    t = np.arange(200, dtype=np.int64) * 60000
    c = 100 + np.cumsum(rng.normal(0, 0.1, 200))
    X1, _ = build_features(t, c, np.ones(200), False)
    c2 = c.copy(); c2[150:] *= 1.5  # alterar el futuro no cambia el pasado
    X2, _ = build_features(t, c2, np.ones(200), False)
    assert np.allclose(X1[:150], X2[:150], equal_nan=True)


def test_chrono_split_purged():
    t = np.arange(10000, dtype=np.int64) * 60000
    tr, va, te, c1, c2 = chrono_split(t)
    assert t[tr].max() < c1 - HORIZON * 60000 + 1
    assert t[va].min() >= c1 and t[va].max() < c2 - HORIZON * 60000 + 1 and t[te].min() >= c2


def test_training_pipeline_and_registry(db, paths, tmp_path):
    synth_db(db)
    res = run(str(paths.db), tmp_path / "run1", "r1", min_trades=50, progress=lambda m: None)
    assert res["estado"] in ("aceptado", "rechazado"), res
    for k in ("logistica", "mlp"):
        pr = res["modelos"][k]["prueba"]
        assert {"logloss", "brier", "auc", "ece", "operaciones"} <= set(pr)
    assert res["referencia_reglas"]["operaciones"] >= 0
    assert res["muestras"]["entrenamiento"] > res["muestras"]["prueba"] > 0
    art = load_artifact(res["artefacto"], res["sha256"])
    p = predict(art, np.zeros((2, len(art["features"]))))
    assert ((p > 0) & (p < 1)).all()
    try:
        load_artifact(res["artefacto"], "0" * 64)
        assert False
    except ValueError:
        pass


def test_manager_subprocess_publish_select(db, paths):
    synth_db(db)
    cfg = SystemConfig()
    mm = ModelManager(db, paths.models, paths.runs, cfg)
    db.checkpoint()
    mm.start_training(paths.db, "prueba", 50)
    assert mm.state() == "entrenamiento_en_curso"
    t0 = time.time()
    res = None
    while time.time() - t0 < 240:
        res = mm.poll_training({"publicacion_auto": False, "seleccion_auto": False})
        if res is not None:
            break
        time.sleep(1)
    assert res and res["estado"] in ("aceptado", "rechazado"), res
    row = db.one("SELECT * FROM models")
    assert row["status"] in ("candidato", "rechazado")
    if row["status"] == "rechazado":
        try:
            mm.select(row["version"])
            assert False, "no debe seleccionarse un rechazado"
        except ValueError:
            pass
        db.execute("UPDATE models SET status='candidato' WHERE version=?", (row["version"],))  # forzado SOLO en prueba
    mm.publish(row["version"])
    mm.select(row["version"])
    assert mm.selected_version == row["version"] and len(mm.coverage) > 0
    m, s = next(iter(mm.coverage))
    k = db.query("SELECT open_time, close, volume FROM klines WHERE market=? AND symbol=? ORDER BY open_time", (m, s))
    a = np.array([[r["open_time"], r["close"], r["volume"]] for r in k])
    p, x = mm.predict_live(m, s, a[:, 0].astype(np.int64), a[:, 1], a[:, 2])
    assert 0 < p < 1 and db.scalar("SELECT COUNT(*) FROM predictions") == 1
    mm.predict_live(m, s, a[:, 0].astype(np.int64), a[:, 1], a[:, 2])
    assert db.scalar("SELECT COUNT(*) FROM predictions") == 1  # sin duplicar
    net = mm.network(row["version"], x)
    assert net["disponible"] and net["capas"][0] == len(x) and len(net["activaciones"]) == len(net["capas"])
    assert ("spot", "NOEXISTE") not in mm.coverage
    assert mm.predict_live("spot", "NOEXISTE", a[:, 0].astype(np.int64), a[:, 1], a[:, 2]) == (None, None)
