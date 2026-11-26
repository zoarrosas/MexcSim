"""Exporta la evidencia de operaciones y PnL de una carpeta de datos de MexcSim.

Uso:
    .venv\\Scripts\\python.exe scripts\\exportar_reporte.py [--data-dir RUTA] [--out docs\\evidencia]

Lee la base de datos en SOLO LECTURA (se puede ejecutar con el sistema en marcha) y
genera en --out:
    resumen.json      patrimonio, PnL realizado/no realizado, comisiones, funding, estadísticas
    resumen.md        tabla Markdown lista para el README o la presentación
    operaciones.csv   posiciones abiertas y cerradas
    ejecuciones.csv   cada ejecución (fill) con precio, cantidad, comisión y origen
    decisiones.csv    entradas, salidas y bloqueos con sus motivos
    patrimonio.csv    curva de patrimonio
    patrimonio.svg    gráfica de la curva de patrimonio
La valoración de posiciones abiertas usa los últimos precios guardados (tickers_latest)
y marca cuántos estaban atrasados.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mexcsim.accounting import valuation  # noqa: E402
from mexcsim.config import default_data_dir  # noqa: E402
from mexcsim.db import Database  # noqa: E402
from mexcsim.simulator import Broker, D  # noqa: E402


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if ms else ""


def sig(x, n=10):
    """Precio legible: 10 cifras significativas (los promedios de varias ejecuciones tienen muchos decimales)."""
    if x in (None, ""):
        return x
    return format(Decimal(str(x)), f".{n}g")


def money6(x):
    return x if x in (None, "") else str(Decimal(str(x)).quantize(Decimal("0.000001")))


def write_csv(path: Path, rows: list[dict], cols: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def equity_svg(rows: list[dict], base: float, w=900, h=320) -> str:
    if len(rows) < 2:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}"><text x="20" y="40">Sin datos suficientes</text></svg>'
    xs = [r["ts"] for r in rows]
    ys = [float(r["equity"]) for r in rows]
    lo, hi = min(ys + [base]), max(ys + [base])
    pad = (hi - lo) * 0.1 or 1
    lo, hi = lo - pad, hi + pad
    L, R, T, B = 70, 20, 30, 40
    X = lambda t: L + (t - xs[0]) / ((xs[-1] - xs[0]) or 1) * (w - L - R)
    Y = lambda v: T + (hi - v) / (hi - lo) * (h - T - B)
    pts = " ".join(f"{X(t):.1f},{Y(v):.2f}" for t, v in zip(xs, ys))
    color = "#1f9d55" if ys[-1] >= base else "#d64545"
    grid = ""
    for i in range(5):
        v = lo + (hi - lo) * i / 4
        grid += (f'<line x1="{L}" x2="{w - R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" stroke="#e5e7eb"/>'
                 f'<text x="{L - 8}" y="{Y(v) + 4:.1f}" font-size="11" text-anchor="end" fill="#6b7280">{v:.2f}</text>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" font-family="Segoe UI, sans-serif">'
            f'<rect width="100%" height="100%" fill="#ffffff"/>{grid}'
            f'<line x1="{L}" x2="{w - R}" y1="{Y(base):.1f}" y2="{Y(base):.1f}" stroke="#9ca3af" stroke-dasharray="5 4"/>'
            f'<text x="{w - R}" y="{Y(base) - 6:.1f}" font-size="11" text-anchor="end" fill="#6b7280">capital aportado {base:.2f}</text>'
            f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="2"/>'
            f'<text x="{L}" y="18" font-size="13" fill="#111827">Patrimonio simulado (USDT) — datos reales de MEXC</text>'
            f'<text x="{L}" y="{h - 12}" font-size="11" fill="#6b7280">{iso(xs[0])}</text>'
            f'<text x="{w - R}" y="{h - 12}" font-size="11" text-anchor="end" fill="#6b7280">{iso(xs[-1])}</text></svg>')


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(default_data_dir()))
    ap.add_argument("--out", default="docs/evidencia")
    a = ap.parse_args(argv)
    dbp = Path(a.data_dir) / "db" / "mexcsim.db"
    if not dbp.exists():
        print(f"No existe {dbp}", file=sys.stderr)
        return 2
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    db = Database(dbp, readonly=True)
    broker = Broker(db)
    if not broker.accounts_exist():
        print("La carpeta de datos no tiene cuentas simuladas (parámetros sin guardar)", file=sys.stderr)
        return 3
    px = {}
    for r in db.query("SELECT * FROM tickers_latest"):
        px[(r["market"], r["symbol"])] = {"bid": r["bid"], "ask": r["ask"], "mark": r["mark_price"], "recv_ts": r["recv_ts"]}
    last_ts = max([p["recv_ts"] for p in px.values()] or [0])
    val = valuation(db, broker, lambda m, s: px.get((m, s)), now=last_ts or None, stale_ms=60_000)
    pos = db.query("SELECT * FROM positions ORDER BY opened_ts")
    closed = [p for p in pos if p["status"] == "cerrada"]
    wins = [p for p in closed if D(p["realized_pnl"]) > 0]
    gross_win = sum((D(p["realized_pnl"]) for p in wins), Decimal(0))
    gross_loss = -sum((D(p["realized_pnl"]) for p in closed if D(p["realized_pnl"]) <= 0), Decimal(0))
    by_reason, by_market = {}, {}
    for p in closed:
        for key, dct in ((p["exit_reason"], by_reason), (p["market"], by_market)):
            d = dct.setdefault(key, {"n": 0, "pnl": Decimal(0)})
            d["n"] += 1
            d["pnl"] += D(p["realized_pnl"])
    fills = db.query("SELECT * FROM fills ORDER BY ts, id")
    sessions = db.query("SELECT * FROM sessions ORDER BY id")
    eq = db.query("SELECT * FROM equity_curve ORDER BY ts")
    peak, max_dd = None, Decimal(0)
    for e in eq:
        v = D(e["equity"])
        peak = v if peak is None or v > peak else peak
        if peak > 0:
            max_dd = max(max_dd, (peak - v) / peak)
    kl = db.one("SELECT COUNT(*) n, COUNT(DISTINCT market||symbol) s, MIN(open_time) a, MAX(open_time) b FROM klines")
    dec = {r["action"]: r["n"] for r in db.query("SELECT action, COUNT(*) n FROM decisions GROUP BY action")}
    inst = {r["market"]: r["n"] for r in db.query("SELECT market, COUNT(*) n FROM instruments WHERE removed_ts IS NULL GROUP BY market")}
    risk = db.get_setting("riesgo")
    pol = db.get_setting("politica")
    resumen = {
        "generado_utc": iso(int(datetime.now(timezone.utc).timestamp() * 1000)),
        "fuente_datos": "MEXC API pública (spot v3 y contratos v1); ejecuciones SIMULADAS localmente",
        "periodo": {"desde": iso(sessions[0]["started_ts"]) if sessions else "", "hasta": iso(last_ts), "sesiones": len(sessions)},
        "parametros_demo": {"riesgo": risk, "politica": pol},
        "patrimonio": val["patrimonio"], "capital_aportado": val["capital_aportado"],
        "pnl_total": val["resultado_acumulado"],
        "pnl_total_pct": f"{(D(val['resultado_acumulado']) / D(val['capital_aportado']) * 100):.4f}",
        "pnl_realizado": val["resultado_realizado"], "pnl_no_realizado": val["resultado_no_realizado"],
        "comisiones": val["comisiones"], "funding": val["funding"], "drawdown_pct": f"{max_dd * 100:.4f}",
        "operaciones_cerradas": len(closed), "operaciones_abiertas": len(pos) - len(closed),
        "ganadoras": len(wins), "tasa_acierto_pct": f"{(len(wins) / len(closed) * 100):.1f}" if closed else None,
        "factor_beneficio": f"{(gross_win / gross_loss):.3f}" if gross_loss > 0 else None,
        "ejecuciones": len(fills), "ejecuciones_reconstruidas": sum(1 for f in fills if f["origin"] == "reconstruido"),
        "por_motivo_salida": {k: {"n": v["n"], "pnl": str(v["pnl"].quantize(Decimal("0.0001")))} for k, v in by_reason.items()},
        "por_mercado": {k: {"n": v["n"], "pnl": str(v["pnl"].quantize(Decimal("0.0001")))} for k, v in by_market.items()},
        "decisiones": dec, "instrumentos_catalogo": inst,
        "velas_1m": {"total": kl["n"], "instrumentos": kl["s"], "desde": iso(kl["a"]), "hasta": iso(kl["b"])},
        "posiciones_con_precio_atrasado": val["posiciones_atrasadas"],
        "invariantes_contables": broker.verify_ledger() or "correctos",
    }
    (out / "resumen.json").write_text(json.dumps(resumen, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    ops = []
    vpos = {p["id"]: p for p in val["posiciones"]}
    for p in pos:
        v = vpos.get(p["id"], {})
        p = {**p, "exit_price": sig(p["exit_price"]), "entry_price": sig(p["entry_price"]), "fees": money6(p["fees"]),
             "funding": money6(p["funding"])}
        ops.append({**p, "apertura_utc": iso(p["opened_ts"]), "cierre_utc": iso(p["closed_ts"]),
                    "pnl_neto": money6(p["realized_pnl"] if p["status"] == "cerrada" else v.get("unrealized", "")),
                    "tipo_pnl": "realizado" if p["status"] == "cerrada" else "no realizado"})
    write_csv(out / "operaciones.csv", ops, ["id", "market", "symbol", "side", "status", "apertura_utc", "cierre_utc",
                                              "qty_initial", "entry_price", "exit_price", "stop_price", "target_price",
                                              "leverage", "exit_reason", "fees", "funding", "pnl_neto", "tipo_pnl"])
    for f in fills:
        f["hora_utc"] = iso(f["ts"])
    write_csv(out / "ejecuciones.csv", fills, ["hora_utc", "order_id", "market", "symbol", "side", "price", "qty",
                                               "notional", "fee", "liquidity", "origin"])
    decs = db.query("SELECT * FROM decisions WHERE action NOT IN ('esperar','mantener') ORDER BY ts")
    for d in decs:
        d["hora_utc"] = iso(d["ts"])
        d["motivos"] = " | ".join(json.loads(d["reasons"]))
    write_csv(out / "decisiones.csv", decs, ["hora_utc", "market", "symbol", "policy", "action", "motivos", "outcome", "order_id"])
    for e in eq:
        e["hora_utc"] = iso(e["ts"])
    write_csv(out / "patrimonio.csv", eq, ["hora_utc", "equity", "unrealized", "realized_cum", "fees_cum", "funding_cum",
                                           "drawdown", "stale_positions", "session_id"])
    (out / "patrimonio.svg").write_text(equity_svg(eq, float(val["capital_aportado"])), encoding="utf-8")
    md = ["| Métrica | Valor |", "|---|---|"]
    for k, lab in (("patrimonio", "Patrimonio (USDT)"), ("capital_aportado", "Capital virtual aportado"),
                   ("pnl_total", "PnL total"), ("pnl_total_pct", "PnL total %"), ("pnl_realizado", "PnL realizado"),
                   ("pnl_no_realizado", "PnL no realizado"), ("comisiones", "Comisiones pagadas"), ("funding", "Funding"),
                   ("drawdown_pct", "Drawdown máximo de la curva %"), ("operaciones_cerradas", "Operaciones cerradas"),
                   ("operaciones_abiertas", "Operaciones abiertas"), ("tasa_acierto_pct", "Tasa de acierto %"),
                   ("factor_beneficio", "Factor de beneficio"), ("ejecuciones", "Ejecuciones (fills)")):
        md.append(f"| {lab} | {resumen[k]} |")
    md += ["", "| Motivo de salida | Operaciones | PnL |", "|---|---|---|"]
    md += [f"| {k} | {v['n']} | {v['pnl']} |" for k, v in resumen["por_motivo_salida"].items()]
    md += ["", "| ID | Mercado | Símbolo | Lado | Apertura (UTC) | Cierre (UTC) | Entrada | Salida | Motivo | PnL neto |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for o in ops:
        md.append(f"| {o['id']} | {o['market']} | {o['symbol']} | {o['side']} | {o['apertura_utc']} | {o['cierre_utc'] or 'abierta'} | "
                  f"{o['entry_price']} | {o['exit_price'] or '—'} | {o['exit_reason'] or '—'} | {o['pnl_neto']} ({o['tipo_pnl']}) |")
    (out / "resumen.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    db.close()
    print(json.dumps({k: resumen[k] for k in ("patrimonio", "pnl_total", "pnl_realizado", "pnl_no_realizado",
                                               "operaciones_cerradas", "operaciones_abiertas", "tasa_acierto_pct")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
