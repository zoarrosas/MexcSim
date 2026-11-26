"""Exportación de evidencia (operaciones y PnL) con datos ARTIFICIALES (fixture)."""
import asyncio
import json
from decimal import Decimal

from scripts.exportar_reporte import main

from .conftest import trend_klines
from .test_engine import make_engine, setup


def test_export_report(paths, tmp_path):
    e = make_engine(paths)
    setup(e)
    e.observing = True
    e.trading = "activas"
    e.store_klines("spot", "FIXUSDT", trend_klines(120), None, "fixture")
    asyncio.run(e.evaluate("spot", "FIXUSDT"))
    pid = e.broker.open_positions()[0]["id"]
    asyncio.run(e.close_position_manual(pid))
    e.db.execute("INSERT INTO tickers_latest(market,symbol,bid,ask,recv_ts,source) VALUES('spot','FIXUSDT','118','118.1',1,'fixture')")
    e.db.close()
    out = tmp_path / "ev"
    assert main(["--data-dir", str(paths.data), "--out", str(out)]) == 0
    r = json.loads((out / "resumen.json").read_text(encoding="utf-8"))
    assert r["operaciones_cerradas"] == 1 and r["invariantes_contables"] == "correctos"
    assert Decimal(r["patrimonio"]) - Decimal(r["capital_aportado"]) == Decimal(r["pnl_total"])
    for f in ("operaciones.csv", "ejecuciones.csv", "decisiones.csv", "patrimonio.csv", "patrimonio.svg", "resumen.md"):
        assert (out / f).exists()
    assert "manual" in (out / "operaciones.csv").read_text(encoding="utf-8-sig")
