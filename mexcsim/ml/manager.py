"""Gestión del ciclo de vida de modelos en el proceso principal.

Estados de modelo: entrenando → rechazado | publicado → seleccionado → retirado.
Estados globales: datos_insuficientes, entrenamiento_pendiente, entrenamiento_en_curso.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import numpy as np
import psutil

from ..db import Database, now_ms
from .features import FEATURES, HORIZON, LOOKBACK, build_features
from .train import MIN_SAMPLES, load_artifact, predict


class ModelManager:
    def __init__(self, db: Database, models_dir: Path, runs_dir: Path, cfg):
        self.db = db
        self.models_dir = models_dir
        self.runs_dir = runs_dir
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None
        self.run_id: str | None = None
        self.run_started = 0.0
        self.selected: dict | None = None
        self.selected_version: str | None = None
        self.coverage: set = set()
        self.last_progress = ""

    # ------------------------------------------------------------ selección
    def load_selected(self) -> None:
        row = self.db.one("SELECT * FROM models WHERE status='seleccionado' ORDER BY selected_ts DESC LIMIT 1")
        if not row:
            self.selected = None
            self.selected_version = None
            self.coverage = set()
            return
        try:
            art = load_artifact(row["artifact_path"], row["artifact_sha256"])
            self.selected = art
            self.selected_version = row["version"]
            self.coverage = {(m, s) for m, s, _ in art["coverage"]}
        except Exception as e:
            self.db.log("modelo", f"No se pudo cargar el modelo seleccionado {row['version']}: {e}", "error")
            self.selected = None
            self.selected_version = None
            self.coverage = set()

    def select(self, version: str | None, actor: str = "operador") -> None:
        with self.db.tx():
            if version is None:
                self.db.execute("UPDATE models SET status='publicado' WHERE status='seleccionado'")
                self.db.log("modelo", "Sin modelo seleccionado (decisiones solo con reglas)", data={"actor": actor})
            else:
                row = self.db.one("SELECT status FROM models WHERE version=?", (version,))
                if not row or row["status"] not in ("publicado", "seleccionado"):
                    raise ValueError("Solo se pueden seleccionar modelos publicados")
                self.db.execute("UPDATE models SET status='publicado' WHERE status='seleccionado'")
                self.db.execute("UPDATE models SET status='seleccionado', selected_ts=? WHERE version=?", (now_ms(), version))
                self.db.log("modelo", f"Modelo {version} seleccionado para decisiones", data={"actor": actor})
        self.load_selected()

    def publish(self, version: str, actor: str = "operador") -> None:
        row = self.db.one("SELECT status, metrics FROM models WHERE version=?", (version,))
        if not row:
            raise ValueError("Versión inexistente")
        if row["status"] not in ("candidato", "retirado"):
            raise ValueError(f"No se puede publicar un modelo en estado {row['status']}")
        self.db.execute("UPDATE models SET status='publicado' WHERE version=?", (version,))
        self.db.log("modelo", f"Modelo {version} publicado", data={"actor": actor})

    def retire(self, version: str) -> None:
        self.db.execute("UPDATE models SET status='retirado' WHERE version=? AND status IN ('publicado','candidato')", (version,))
        self.db.log("modelo", f"Modelo {version} retirado")

    # --------------------------------------------------------- entrenamiento
    def data_status(self) -> dict:
        n = self.db.scalar("SELECT COUNT(*) FROM klines WHERE interval='1m'") or 0
        est = n // 5
        return {"velas_1m": n, "muestras_estimadas": est, "minimo": MIN_SAMPLES, "suficiente": est >= MIN_SAMPLES * 1.3}

    def state(self) -> str:
        if self.proc and self.proc.poll() is None:
            return "entrenamiento_en_curso"
        if not self.data_status()["suficiente"]:
            return "datos_insuficientes"
        if not self.db.scalar("SELECT COUNT(*) FROM models"):
            return "entrenamiento_pendiente"
        if self.selected_version:
            return "modelo_seleccionado"
        if self.db.scalar("SELECT COUNT(*) FROM models WHERE status='publicado'"):
            return "publicado_sin_seleccionar"
        return "sin_modelo_publicado"

    def start_training(self, db_path: Path, trigger: str, min_trades: int) -> str:
        if self.proc and self.proc.poll() is None:
            raise RuntimeError("Ya hay un entrenamiento en curso")
        run_id = time.strftime("r%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        out = self.runs_dir / run_id
        out.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        th = str(self.cfg.train_threads)
        env.update({"OMP_NUM_THREADS": th, "OPENBLAS_NUM_THREADS": th, "MKL_NUM_THREADS": th,
                    "PYTHONIOENCODING": "utf-8"})
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW
        log = open(out / "train.log", "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "mexcsim.ml.train", "--db", str(db_path), "--out", str(out),
             "--run-id", run_id, "--min-trades", str(min_trades)],
            cwd=str(Path(__file__).resolve().parents[2]), env=env, stdout=log, stderr=subprocess.STDOUT,
            creationflags=flags)
        self.run_id = run_id
        self.run_started = time.time()
        self.db.execute("INSERT INTO training_runs(id,started_ts,status,pid,trigger) VALUES(?,?,?,?,?)",
                        (run_id, now_ms(), "en_curso", self.proc.pid, trigger))
        self.db.log("aprendizaje", f"Entrenamiento {run_id} iniciado ({trigger}) en proceso {self.proc.pid}")
        return run_id

    def stop_training(self, reason: str) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)
            self.db.execute("UPDATE training_runs SET status='cancelado', ended_ts=?, message=? WHERE id=?",
                            (now_ms(), reason, self.run_id))
            self.db.log("aprendizaje", f"Entrenamiento {self.run_id} detenido: {reason}", "warn")
        self.proc = None

    def poll_training(self, ml_settings: dict | None) -> dict | None:
        """Vigila límites y registra el resultado al terminar."""
        if not self.proc:
            return None
        out = self.runs_dir / self.run_id
        try:
            self.last_progress = (out / "train.log").read_text(encoding="utf-8").strip().splitlines()[-1]
        except Exception:
            pass
        if self.proc.poll() is None:
            try:
                rss = psutil.Process(self.proc.pid).memory_info().rss / 2**20
            except psutil.Error:
                rss = 0
            if rss > self.cfg.train_max_memory_mb:
                self.stop_training(f"Memoria {rss:.0f} MB > límite {self.cfg.train_max_memory_mb} MB")
            elif time.time() - self.run_started > self.cfg.train_max_minutes * 60:
                self.stop_training(f"Tiempo > {self.cfg.train_max_minutes} min")
            return None
        run_id = self.run_id
        self.proc = None
        res_path = out / "result.json"
        if not res_path.exists():
            self.db.execute("UPDATE training_runs SET status='error', ended_ts=?, message=? WHERE id=?",
                            (now_ms(), "El proceso terminó sin resultado", run_id))
            return {"estado": "error"}
        res = json.loads(res_path.read_text(encoding="utf-8"))
        st = res.get("estado")
        if st in ("aceptado", "rechazado"):
            ver = res["version"]
            dest = self.models_dir / ver
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(res["artefacto"], dest / "model.pkl")
            shutil.copy2(res_path, dest / "result.json")
            blob = (dest / "model.pkl").read_bytes()
            if hashlib.sha256(blob).hexdigest() != res["sha256"]:
                raise RuntimeError("Huella del artefacto alterada durante la copia")
            status = "candidato" if st == "aceptado" else "rechazado"
            reason = None if st == "aceptado" else "No supera: " + ", ".join(k for k, v in res["controles"].items() if not v)
            self.db.execute(
                "INSERT INTO models(version,created_ts,status,kind,spec,metrics,coverage,artifact_path,artifact_sha256,reason)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (ver, now_ms(), status, res["tipo"], json.dumps(res["especificacion"], ensure_ascii=False),
                 json.dumps({k: res[k] for k in ("modelos", "referencia_apriori", "referencia_reglas", "controles",
                                                 "muestras", "duracion_s", "cobertura_por_mercado")}, ensure_ascii=False, default=float),
                 json.dumps(res["cobertura"]), str(dest / "model.pkl"), res["sha256"], reason))
            self.db.execute("UPDATE training_runs SET status=?, ended_ts=?, version=?, message=? WHERE id=?",
                            (status, now_ms(), ver, reason or "Candidato aceptado por los controles", run_id))
            self.db.log("aprendizaje", f"Entrenamiento {run_id}: modelo {ver} {status}", "info" if status == "candidato" else "warn")
            if status == "candidato" and ml_settings and ml_settings.get("publicacion_auto"):
                self.publish(ver, actor="automatico")
                if ml_settings.get("seleccion_auto"):
                    self.select(ver, actor="automatico")
        else:
            self.db.execute("UPDATE training_runs SET status=?, ended_ts=?, message=? WHERE id=?",
                            (st, now_ms(), res.get("mensaje"), run_id))
            self.db.log("aprendizaje", f"Entrenamiento {run_id}: {st} — {res.get('mensaje')}", "warn")
        return res

    # ------------------------------------------------------- inferencia
    def features_for(self, market: str, symbol: str, t: np.ndarray, c: np.ndarray, v: np.ndarray):
        if len(c) < LOOKBACK + 1:
            return None
        X, valid = build_features(t[-(LOOKBACK * 3):], c[-(LOOKBACK * 3):], v[-(LOOKBACK * 3):], market == "futuros")
        if not valid[-1]:
            return None
        return X[-1]

    def predict_live(self, market: str, symbol: str, t, c, v) -> tuple[float | None, list | None]:
        if not self.selected or (market, symbol) not in self.coverage:
            return None, None
        x = self.features_for(market, symbol, t, c, v)
        if x is None:
            return None, None
        p = float(predict(self.selected, x.reshape(1, -1))[0])
        candle_ts = int(t[-1])
        pid = hashlib.sha1(f"{self.selected_version}|{market}|{symbol}|{candle_ts}".encode()).hexdigest()[:20]
        self.db.execute("INSERT OR IGNORE INTO predictions(id,ts,model_version,market,symbol,candle_ts,horizon_min,prob_up,target_ts)"
                        " VALUES(?,?,?,?,?,?,?,?,?)",
                        (pid, now_ms(), self.selected_version, market, symbol, candle_ts, HORIZON, p,
                         candle_ts + HORIZON * 60_000))
        return p, x.tolist()

    def resolve_predictions(self) -> int:
        """Etiqueta pronósticos cuyo horizonte ya transcurrió (seguimiento posterior)."""
        rows = self.db.query("SELECT * FROM predictions WHERE resolved_ts IS NULL AND target_ts < ? LIMIT 2000",
                             (now_ms() - 120_000,))
        n = 0
        for p in rows:
            a = self.db.one("SELECT close FROM klines WHERE market=? AND symbol=? AND interval='1m' AND open_time=?",
                            (p["market"], p["symbol"], p["candle_ts"]))
            b = self.db.one("SELECT close FROM klines WHERE market=? AND symbol=? AND interval='1m' AND open_time=?",
                            (p["market"], p["symbol"], p["target_ts"]))
            if a and b:
                r = b["close"] / a["close"] - 1
                self.db.execute("UPDATE predictions SET label=?, realized_return=?, resolved_ts=? WHERE id=?",
                                (1 if r > 0 else 0, r, now_ms(), p["id"]))
                n += 1
            elif p["target_ts"] < now_ms() - 3 * 3_600_000:
                self.db.execute("UPDATE predictions SET resolved_ts=?, label=NULL WHERE id=?", (now_ms(), p["id"]))
        return n

    def live_tracking(self, version: str | None = None) -> dict:
        version = version or self.selected_version
        if not version:
            return {}
        rows = self.db.query("SELECT prob_up, label, realized_return FROM predictions WHERE model_version=? AND label IS NOT NULL",
                             (version,))
        pend = self.db.scalar("SELECT COUNT(*) FROM predictions WHERE model_version=? AND resolved_ts IS NULL", (version,))
        if not rows:
            return {"resueltos": 0, "pendientes": pend}
        p = np.array([r["prob_up"] for r in rows])
        y = np.array([r["label"] for r in rows])
        pc = np.clip(p, 1e-6, 1 - 1e-6)
        return {"resueltos": len(rows), "pendientes": pend,
                "logloss": float(-np.mean(y * np.log(pc) + (1 - y) * np.log(1 - pc))),
                "brier": float(np.mean((p - y) ** 2)), "frecuencia_subida": float(y.mean()),
                "p_media": float(p.mean())}

    # ------------------------------------------------------- visualización
    def network(self, version: str | None, x: list | None = None) -> dict:
        row = self.db.one("SELECT * FROM models WHERE version=?", (version,)) if version else None
        if not row:
            return {"disponible": False}
        art = load_artifact(row["artifact_path"], row["artifact_sha256"])
        pipe = art["pipeline"]
        scaler, clf = pipe.steps[0][1], pipe.steps[-1][1]
        if hasattr(clf, "coefs_"):
            W = [w.tolist() for w in clf.coefs_]
            B = [b.tolist() for b in clf.intercepts_]
        else:
            W = [clf.coef_.T.tolist()]
            B = [clf.intercept_.tolist()]
        acts = None
        if x is not None:
            a = scaler.transform(np.array(x).reshape(1, -1))[0]
            acts = [a.tolist()]
            for i, (w, b) in enumerate(zip(W, B)):
                z = np.array(a) @ np.array(w) + np.array(b)
                a = np.maximum(z, 0) if i < len(W) - 1 else 1 / (1 + np.exp(-z))
                acts.append(a.tolist())
        return {"disponible": True, "version": row["version"], "estado": row["status"], "tipo": row["kind"],
                "capas": [len(W[0])] + [len(w[0]) for w in W], "pesos": W, "sesgos": B,
                "activaciones": acts, "caracteristicas": FEATURES}
