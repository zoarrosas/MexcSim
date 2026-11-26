"""Lista las posiciones abiertas y los instrumentos observados (solo lectura).

Uso:  .venv\\Scripts\\python.exe scripts\\listar_activos.py [--data-dir RUTA] [--todos]
Se puede ejecutar con MexcSim en marcha.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mexcsim.config import default_data_dir  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(default_data_dir()))
    ap.add_argument("--todos", action="store_true", help="Lista todos los observados (por defecto, los 20 de mayor puntuación por mercado)")
    a = ap.parse_args(argv)
    db = Path(a.data_dir) / "db" / "mexcsim.db"
    if not db.exists():
        print(f"No existe {db}")
        return 2
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=10)
    c.row_factory = sqlite3.Row
    pos = c.execute("SELECT p.*, t.bid, t.ask, t.mark_price FROM positions p LEFT JOIN tickers_latest t "
                    "ON t.market=p.market AND t.symbol=p.symbol WHERE p.status='abierta' ORDER BY p.opened_ts").fetchall()
    print(f"\n=== POSICIONES ABIERTAS ({len(pos)}) ===")
    print(f"{'Mercado':8} {'Símbolo':16} {'Lado':6} {'Entrada':>12} {'Actual':>12} {'Stop':>12} {'Objetivo':>12}")
    for p in pos:
        actual = p["mark_price"] if p["market"] == "futuros" and p["mark_price"] else p["bid"]
        print(f"{p['market']:8} {p['symbol']:16} {('Larga' if p['side'] == 'long' else 'Corta'):6} "
              f"{float(p['entry_price']):>12.6g} {float(actual or 0):>12.6g} {float(p['stop_price']):>12.6g} {float(p['target_price']):>12.6g}")
    pend = c.execute("SELECT symbol, side, limit_price, status FROM orders WHERE status IN ('aceptada','parcial') ORDER BY symbol").fetchall()
    print(f"\n=== ÓRDENES PENDIENTES ({len(pend)}) ===")
    for o in pend:
        print(f"{o['symbol']:16} {o['side']:7} límite {float(o['limit_price']):.6g}  ({o['status']})")
    for m in ("spot", "futuros"):
        rows = c.execute("SELECT symbol, score, spread_bps, quote_volume_24h FROM universe WHERE market=? AND state='observado' "
                         "ORDER BY score DESC", (m,)).fetchall()
        shown = rows if a.todos else rows[:20]
        print(f"\n=== OBSERVADOS {m.upper()} ({len(rows)}){'' if a.todos else ' — los 20 primeros; usa --todos para verlos todos'} ===")
        print(", ".join(r["symbol"] for r in shown))
    c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
