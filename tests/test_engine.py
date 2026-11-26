"""Flujo completo del motor con datos ARTIFICIALES (fixture), sin red."""
import asyncio
from decimal import Decimal as Dm

from mexcsim.config import SystemConfig
from mexcsim.db import Database, now_ms
from mexcsim.engine import Engine

from .conftest import FUT_INS, POLICY, RISK, SPOT_INS, FixtureClient, book, trend_klines


def make_engine(paths, client=None):
    db = Database(paths.db)
    db.migrate()
    e = Engine(paths, SystemConfig(), db, client=client or FixtureClient(), fixture_mode=True)
    return e


def setup(e: Engine):
    e.apply_catalog("spot", [SPOT_INS] * 1, source="fixture")
    e.apply_catalog("futuros", [FUT_INS], source="fixture")
    e.db.set_setting("riesgo", RISK)
    e.db.set_setting("politica", POLICY)
    e.broker.init_accounts(Dm(RISK["capital_inicial"]), Dm(RISK["fraccion_spot"]))
    now = now_ms()
    e.px[("spot", "FIXUSDT")] = {"bid": "118.14", "ask": "118.16", "bid_qty": "5", "ask_qty": "5", "recv_ts": now,
                                 "quote_volume_24h": 1e7, "source": "fixture"}
    e.px[("futuros", "FIX_USDT")] = {"bid": "1000", "ask": "1000.1", "mark": "1000", "recv_ts": now,
                                     "quote_volume_24h": 1e7, "source": "fixture"}
    e.client.books[("spot", "FIXUSDT")] = book([(118.14, 10)], [(118.16, 10)])
    e.client.books[("futuros", "FIX_USDT")] = book([(1000, 1000)], [(1000.1, 1000)], unit="contratos")


def run(c):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(c)


def test_catalog_events_and_removal(paths):
    e = make_engine(paths)
    e.apply_catalog("spot", [SPOT_INS, dict(SPOT_INS, symbol="OLDUSDT")], source="fixture")
    st = e.apply_catalog("spot", [dict(SPOT_INS, status="2", tradable=False)], source="fixture")
    assert st["retirados"] == 1 and st["cambios"] == 1
    ev = {r["event"] for r in e.db.query("SELECT event FROM instrument_events")}
    assert {"retirado", "cambio_estado"} <= ev


def test_kline_gaps_and_duplicates_detected(paths):
    e = make_engine(paths)
    ks = trend_klines(10)
    del ks[5]
    e.store_klines("spot", "FIXUSDT", ks + [ks[-1]], None, "fixture")
    kinds = [r["kind"] for r in e.db.query("SELECT kind FROM quality_events")]
    assert "hueco" in kinds and "duplicado" in kinds
    assert e.db.scalar("SELECT COUNT(*) FROM klines") == 9


def test_universe_selection_and_explained_discards(paths):
    e = make_engine(paths)
    setup(e)
    e.apply_catalog("spot", [SPOT_INS, dict(SPOT_INS, symbol="CARUSDT", rules=dict(SPOT_INS["rules"], min_notional="500")),
                             dict(SPOT_INS, symbol="ILLUSDT")], source="fixture")
    e.px[("spot", "CARUSDT")] = {"bid": "1", "ask": "1.0001", "recv_ts": now_ms(), "quote_volume_24h": 1e7}
    e.px[("spot", "ILLUSDT")] = {"bid": "1", "ask": "1.0001", "recv_ts": now_ms(), "quote_volume_24h": 10}
    e.refresh_universe()
    u = {r["symbol"]: r for r in e.db.query("SELECT * FROM universe")}
    assert u["FIXUSDT"]["state"] == "observado"
    assert u["CARUSDT"]["state"] == "descartado" and "presupuesto" in u["CARUSDT"]["reason"]
    assert u["ILLUSDT"]["state"] == "descartado" and "Volumen" in u["ILLUSDT"]["reason"]


def test_decision_entry_and_no_duplicate_after_restart(paths):
    e = make_engine(paths)
    setup(e)
    e.observing = True
    e.trading = "activas"
    e.store_klines("spot", "FIXUSDT", trend_klines(120), None, "fixture")
    d = run(e.evaluate("spot", "FIXUSDT"))
    assert d["action"] == "entrada_larga", d
    assert e.db.scalar("SELECT COUNT(*) FROM positions WHERE status='abierta'") == 1
    assert e.db.scalar("SELECT COUNT(*) FROM orders WHERE type='limite' AND status='aceptada'") == 1
    dec = e.db.one("SELECT * FROM decisions")
    assert dec["order_id"].startswith("E-") and dec["outcome"].startswith("completada")
    # Reinicio: mismo DB, misma vela â†’ no se re-decide ni se duplica la orden
    e.db.close()
    e2 = make_engine(paths)
    setup(e2)
    e2._load_candles()
    e2.store_klines("spot", "FIXUSDT", trend_klines(120), None, "fixture")
    e2.trading = "activas"
    assert run(e2.evaluate("spot", "FIXUSDT")) is None
    assert e2.db.scalar("SELECT COUNT(*) FROM positions") == 1
    assert e2.db.scalar("SELECT COUNT(*) FROM orders WHERE intent='apertura'") == 1


def test_paused_entries_keep_exit_management(paths):
    e = make_engine(paths)
    setup(e)
    e.observing = True
    e.trading = "activas"
    e.store_klines("spot", "FIXUSDT", trend_klines(120), None, "fixture")
    run(e.evaluate("spot", "FIXUSDT"))
    e.control("entradas_pausar")
    assert e.trading == "pausa_entradas"
    pos = e.broker.open_positions()[0]
    stop = Dm(pos["stop_price"])
    e.px[("spot", "FIXUSDT")].update({"bid": str(stop - 1), "ask": str(stop - Dm("0.98")), "recv_ts": now_ms()})
    e.client.books[("spot", "FIXUSDT")] = book([(float(stop - 1), 10)], [(float(stop - Dm("0.98")), 10)])
    run(e.t_manage())
    p = e.broker.position(pos["id"])
    assert p["status"] == "cerrada" and p["exit_reason"] == "stop"
    assert e.db.scalar("SELECT COUNT(*) FROM orders WHERE type='limite' AND status='cancelada'") == 1
    assert e.broker.verify_ledger() == []
    # nueva seÃ±al con entradas en pausa â†’ no ejecuta
    e.store_klines("spot", "FIXUSDT", trend_klines(1, start=200, t_end=e.candles[("spot", "FIXUSDT")][-1][0] + 60000),
                   e.candles[("spot", "FIXUSDT")][-1][0], "fixture")
    d = run(e.evaluate("spot", "FIXUSDT"))
    assert d["outcome"] is None or "no_ejecutada" in (d["outcome"] or "") or d["action"] != "entrada_larga"


def test_disconnect_during_exit_keeps_pending_and_retries(paths):
    e = make_engine(paths)
    setup(e)
    e.observing = True
    e.trading = "activas"
    e.store_klines("spot", "FIXUSDT", trend_klines(120), None, "fixture")
    run(e.evaluate("spot", "FIXUSDT"))
    pos = e.broker.open_positions()[0]
    e.client.fail_depth = True
    e.px[("spot", "FIXUSDT")].update({"bid": "100", "ask": "100.02", "recv_ts": now_ms()})
    run(e.t_manage())
    assert e.broker.position(pos["id"])["exit_pending"] == "stop"
    e.client.fail_depth = False
    e.client.books[("spot", "FIXUSDT")] = book([(100, 10)], [(100.02, 10)])
    e.exit_attempts.clear()
    run(e.t_manage())
    assert e.broker.position(pos["id"])["status"] == "cerrada"


def test_controls_require_explicit_settings(paths):
    e = make_engine(paths)
    try:
        e.control("operaciones_iniciar")
        assert False
    except ValueError as ex:
        assert "Guarda primero" in str(ex)
    run(e.start())
    assert e.trading == "inactivas"


def test_restart_restores_states_per_operator_choice(paths):
    e = make_engine(paths)
    setup(e)
    run(e.start())
    e.control("observacion_iniciar")
    e.control("operaciones_iniciar")
    e.db.execute("UPDATE sessions SET ended_ts=NULL")  # simula caÃ­da
    e.db.close()
    e2 = make_engine(paths)
    run(e2.start())
    assert e2.observing and e2.trading == "pausa_entradas"
    s = e2.db.query("SELECT * FROM sessions ORDER BY id")
    assert s[0]["end_kind"] == "interrumpida" and s[1]["gap_from_ts"]
