from decimal import Decimal as Dm

import pytest

from mexcsim.accounting import valuation
from mexcsim.db import now_ms
from mexcsim.risk import check_entry, size_entry
from mexcsim.simulator import Broker, SimError

from .conftest import FUT_INS, SPOT_INS, book

OPEN = {"side": "long", "leverage": 1, "stop_pct": "1", "target_pct": "2", "max_minutes": 60}


def px_fn(prices):
    return lambda m, s: prices.get((m, s))


def spot_buy(broker, oid="E-1", qty="0.5", bk=None):
    bk = bk or book([(99.9, 5)], [(100, 1), (100.5, 1)])
    return broker.execute_ioc(oid=oid, decision_id=oid, position_id=None, market="spot", symbol="FIXUSDT", side="compra",
                              intent="apertura", qty=Dm(qty), instrument=SPOT_INS, book=bk, max_slip_pct=Dm("1"),
                              now=now_ms(), open_params=OPEN)


def test_accounts_not_reset(broker, db):
    broker.init_accounts(Dm("999999"), Dm("0.1"))  # segunda llamada: no debe reiniciar
    a = {x["name"]: x for x in broker.accounts()}
    assert a["spot"]["cash"] == Dm("500") and a["futuros"]["cash"] == Dm("500")
    assert broker.verify_ledger() == []


def test_spot_buy_is_not_a_loss(broker, db):
    r = spot_buy(broker)
    o = r["order"]
    assert o["status"] == "completada" and Dm(o["filled_qty"]) == Dm("0.5")
    prices = {("spot", "FIXUSDT"): {"bid": "100", "ask": "100.01", "recv_ts": now_ms()}}
    v = valuation(db, broker, px_fn(prices))
    # efectivo 500 - 50 - 0.025 comisión; posición vale 50 al bid → patrimonio 999.975
    assert Dm(v["patrimonio"]) == Dm("999.975")
    assert Dm(v["resultado_no_realizado"]) == Dm("-0.025")  # solo la comisión
    assert Dm(v["patrimonio"]) - Dm(v["capital_aportado"]) == Dm(v["resultado_realizado"]) + Dm(v["resultado_no_realizado"])
    assert broker.verify_ledger() == []


def test_partial_fill_walks_book_and_cancels_rest(broker):
    bk = book([(99.9, 5)], [(100, 0.2), (100.4, 0.1), (102, 10)])  # 102 queda fuera del límite (1 %)
    r = spot_buy(broker, "E-p", "0.5", bk)
    o = r["order"]
    assert o["status"] == "cancelada" and Dm(o["filled_qty"]) == Dm("0.3")
    assert "Resto" in o["reason"]
    evs = [e["status"] for e in broker.db.query("SELECT status FROM order_events WHERE order_id='E-p' ORDER BY id")]
    assert evs == ["creada", "aceptada", "parcial", "cancelada"]
    assert broker.account("spot")["reserved"] == 0


def test_idempotent_order_id(broker):
    spot_buy(broker, "E-dup")
    r2 = spot_buy(broker, "E-dup")
    assert r2["duplicada"]
    assert broker.db.scalar("SELECT COUNT(*) FROM positions") == 1
    assert broker.db.scalar("SELECT COUNT(*) FROM fills WHERE order_id='E-dup'") == 1


def test_reject_insufficient_and_stale_book(broker):
    r = spot_buy(broker, "E-big", "10")  # 1000 USDT > 500 disponibles
    assert r["order"]["status"] == "rechazada" and "Saldo insuficiente" in r["order"]["reason"]
    r = spot_buy(broker, "E-old", "0.1", book([(99, 1)], [(100, 1)], recv=now_ms() - 60_000))
    assert r["order"]["status"] == "rechazada" and "desactualizado" in r["order"]["reason"]
    assert broker.account("spot")["cash"] == Dm("500")


def test_spot_round_trip_pnl(broker, db):
    r = spot_buy(broker)
    pid = r["position_id"]
    r2 = broker.execute_ioc(oid="X-1", decision_id=None, position_id=pid, market="spot", symbol="FIXUSDT", side="venta",
                            intent="cierre", qty=Dm("0.5"), instrument=SPOT_INS, book=book([(110, 10)], [(110.1, 1)]),
                            max_slip_pct=Dm("1"), now=now_ms(), open_params={"exit_reason": "objetivo"})
    assert r2["order"]["status"] == "completada"
    p = broker.position(pid)
    # +5 bruto - 0.025 entrada - 0.0275 salida
    assert p["status"] == "cerrada" and Dm(p["realized_pnl"]) == Dm("4.9475")
    assert broker.account("spot")["cash"] == Dm("504.9475")
    assert broker.verify_ledger() == []


def test_futures_long_margin_leverage_and_close(broker, db):
    bk = book([(999.9, 500)], [(1000, 500)], unit="contratos")
    p = dict(OPEN, leverage=10)
    r = broker.execute_ioc(oid="E-f", decision_id="E-f", position_id=None, market="futuros", symbol="FIX_USDT", side="compra",
                           intent="apertura", qty=Dm("50"), instrument=FUT_INS, book=bk, max_slip_pct=Dm("1"),
                           now=now_ms(), open_params=p)
    pid = r["position_id"]
    pos = broker.position(pid)
    # nominal 50*0.001*1000 = 50 ; margen 5 ; comisión 0.03
    assert Dm(pos["margin"]) == Dm("5") and broker.account("futuros")["margin_used"] == Dm("5")
    assert broker.account("futuros")["cash"] == Dm("499.97")
    prices = {("futuros", "FIX_USDT"): {"bid": "1010", "ask": "1010.1", "mark": "1010", "recv_ts": now_ms()}}
    v = valuation(db, broker, px_fn(prices))
    assert Dm(v["patrimonio"]) == Dm("1000.47")  # 1000 - 0.03 + 0.5 no realizado
    broker.execute_ioc(oid="X-f", decision_id=None, position_id=pid, market="futuros", symbol="FIX_USDT", side="venta",
                       intent="cierre", qty=Dm("50"), instrument=FUT_INS, book=book([(1010, 500)], [(1010.1, 5)]),
                       max_slip_pct=Dm("1"), now=now_ms(), open_params={"exit_reason": "manual"})
    pos = broker.position(pid)
    assert pos["status"] == "cerrada"
    assert Dm(pos["realized_pnl"]) == Dm("0.5") - Dm("0.03") - Dm("0.0303")
    assert broker.account("futuros")["margin_used"] == 0
    assert broker.verify_ledger() == []


def test_short_funding_once_and_liquidation(broker):
    bk = book([(1000, 500)], [(1000.1, 500)], unit="contratos")
    r = broker.execute_ioc(oid="E-s", decision_id="E-s", position_id=None, market="futuros", symbol="FIX_USDT", side="venta",
                           intent="apertura", qty=Dm("100"), instrument=FUT_INS, book=bk, max_slip_pct=Dm("1"),
                           now=now_ms() - 1000, open_params=dict(OPEN, side="short", leverage=20))
    pid = r["position_id"]
    settle = now_ms()
    a1 = broker.apply_funding(pid, settle, Dm("0.001"), Dm("1000"))
    a2 = broker.apply_funding(pid, settle, Dm("0.001"), Dm("1000"))
    assert a1 == Dm("0.1") and a2 is None  # el corto cobra con tasa positiva; no se duplica
    pos = broker.position(pid)
    assert Dm(pos["liq_price"]) > Dm("1000")
    net = broker.liquidate(pid, Dm(pos["liq_price"]) + 1, FUT_INS, now_ms())
    assert broker.position(pid)["status"] == "cerrada" and net < 0
    assert broker.account("futuros")["margin_used"] == 0
    assert broker.verify_ledger() == []


def test_resting_target_partial_then_complete(broker):
    r = spot_buy(broker, "E-t", "0.5")
    pid = r["position_id"]
    o = broker.place_target_order(pid, now_ms())
    assert o["status"] == "aceptada"
    assert broker.place_target_order(pid, now_ms())["id"] == o["id"]  # una sola activa
    target = Dm(broker.position(pid)["target_price"])
    f = broker.on_price("spot", "FIXUSDT", target, target + 1, "0.2", "1", SPOT_INS, now_ms())
    assert f and f[0]["status"] == "parcial"
    assert Dm(broker.position(pid)["qty"]) == Dm("0.3")
    f = broker.on_price("spot", "FIXUSDT", target + 1, target + 2, "5", "1", SPOT_INS, now_ms())
    assert f[0]["status"] == "completada" and broker.position(pid)["status"] == "cerrada"
    assert broker.verify_ledger() == []


def test_reconcile_cancels_inconclusive(broker, db):
    db.execute("INSERT INTO orders(id,market,symbol,side,intent,type,qty,status,created_ts,updated_ts,reserved) "
               "VALUES('E-x','spot','FIXUSDT','compra','apertura','limite_ioc','1','aceptada',1,1,'10')")
    db.execute("UPDATE accounts SET reserved='10' WHERE name='spot'")
    rep = broker.reconcile_on_start()
    assert rep["ioc_canceladas"] == 1
    assert broker.get_order("E-x")["status"] == "cancelada"
    assert broker.account("spot")["reserved"] == 0


def test_adjust_capital_requires_flat(broker):
    spot_buy(broker)
    with pytest.raises(SimError):
        broker.adjust_capital(Dm("2000"), Dm("0.5"))


def test_sizing_budget_includes_costs_and_leverage_does_not_expand():
    q, _ = size_entry("spot", SPOT_INS["rules"], Dm("100"), Dm("100"), Dm("0.5"))
    assert q * Dm("100") * Dm("1.005") * Dm("1.0005") <= Dm("100")
    qf, _ = size_entry("futuros", FUT_INS["rules"], Dm("1000"), Dm("100"), Dm("0.5"))
    assert qf * Dm("0.001") * Dm("1000") <= Dm("100")  # misma exposición sin importar apalancamiento
    q2, why = size_entry("spot", dict(SPOT_INS["rules"], min_notional="500"), Dm("100"), Dm("100"), Dm("0.5"))
    assert q2 is None and "excede el presupuesto" in why


def test_check_entry_blocks(broker, db):
    from .conftest import RISK, POLICY
    prices = {}
    v = valuation(db, broker, px_fn(prices))
    blocks = check_entry(market="spot", symbol="FIXUSDT", base="FIX", side="short", risk=RISK, policy=POLICY, valuation=v,
                         open_positions=[], pending_orders=[], qty=Dm("0.9"), price=Dm("100"), rules=SPOT_INS["rules"],
                         last_close_ts=None, now=now_ms(), data_fresh=False, entries_allowed=False)
    txt = " ".join(blocks)
    assert "pausadas" in txt and "atrasados" in txt and "Spot no admite cortos" in txt
    v["exposicion_subyacente"] = {"FIX": "290"}
    blocks = check_entry(market="futuros", symbol="FIX_USDT", base="FIX", side="long", risk=RISK, policy=POLICY, valuation=v,
                         open_positions=[], pending_orders=[], qty=Dm("20"), price=Dm("1000"), rules=FUT_INS["rules"],
                         last_close_ts=None, now=now_ms(), data_fresh=True, entries_allowed=True)
    assert any("subyacente" in b for b in blocks)
