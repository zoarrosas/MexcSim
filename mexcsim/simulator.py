"""Simulador local de ejecución y contabilidad (todo en Decimal).

Supuestos (ver docs/SIMULADOR.md):
* Entradas y salidas forzadas (stop, tiempo, reversión, manual) se ejecutan como
  órdenes límite "inmediatas o canceladas" (IOC) que recorren el libro de
  profundidad REAL obtenido de MEXC justo antes de ejecutar, con un precio límite
  igual al mejor precio ± deslizamiento máximo. Lo que no se llena se cancela.
* La salida por objetivo es una orden límite en reposo (pendiente). Se considera
  ejecutada cuando el mejor precio contrario alcanza el límite; se llena al precio
  límite con comisión maker, limitada por la cantidad visible en el mejor nivel
  si se conoce (APROXIMACIÓN: se ignora la posición en la cola).
* Futuros: contratos perpetuos lineales en USDT, margen aislado. La liquidación se
  APROXIMA con la tasa de mantenimiento pública del contrato y el precio justo.
* El funding se aplica en cada liquidación de funding con la última tasa conocida
  y el precio justo (APROXIMACIÓN de la fórmula del exchange).
* Cada cambio de efectivo genera un asiento en el libro mayor; orden, ejecuciones,
  posición y asientos se escriben en UNA transacción.
"""
from __future__ import annotations

import json
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING

from .db import Database, now_ms

D0 = Decimal(0)
D1 = Decimal(1)
Q8 = Decimal("0.00000001")
Q12 = Decimal("0.000000000001")

TERMINAL = ("completada", "cancelada", "rechazada")


def D(x) -> Decimal:
    if x is None:
        return D0
    return x if isinstance(x, Decimal) else Decimal(str(x))


def floor_step(x: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        return x
    return (x / step).to_integral_value(rounding=ROUND_FLOOR) * step


def round_price(p: Decimal, tick: Decimal, up: bool) -> Decimal:
    if tick <= 0:
        return p
    return (p / tick).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR) * tick


def fmt(x: Decimal) -> str:
    x = D(x)
    s = format(x.normalize(), "f") if x != 0 else "0"
    return s


class SimError(Exception):
    pass


class Broker:
    def __init__(self, db: Database):
        self.db = db

    # ------------------------------------------------------------ cuentas
    def accounts_exist(self) -> bool:
        return (self.db.scalar("SELECT COUNT(*) FROM accounts") or 0) > 0

    def init_accounts(self, capital: Decimal, frac_spot: Decimal) -> None:
        """Crea las cuentas una sola vez. Nunca reinicia cuentas existentes."""
        with self.db.tx():
            if self.accounts_exist():
                return
            spot = (capital * frac_spot).quantize(Decimal("0.00000001"))
            fut = capital - spot
            for name, amt in (("spot", spot), ("futuros", fut)):
                self.db.execute("INSERT INTO accounts(name,cash,reserved,margin_used) VALUES(?,?,?,?)",
                                (name, "0", "0", "0"))
                self._cash(name, amt, "deposito_inicial", None, "Capital virtual inicial")
            self.db.log("contabilidad", f"Cuentas creadas: spot {fmt(spot)} USDT, futuros {fmt(fut)} USDT")

    def adjust_capital(self, capital: Decimal, frac_spot: Decimal) -> dict:
        """Ajuste explícito del capital/distribución con asientos trazables.
        Solo sin posiciones ni órdenes pendientes (no altera historiales)."""
        with self.db.tx():
            if not self.accounts_exist():
                self.init_accounts(capital, frac_spot)
                return {"creado": True}
            if self.db.scalar("SELECT COUNT(*) FROM positions WHERE status='abierta'"):
                raise SimError("No se puede ajustar el capital con posiciones abiertas")
            if self.db.scalar("SELECT COUNT(*) FROM orders WHERE status IN ('creada','aceptada','parcial')"):
                raise SimError("No se puede ajustar el capital con órdenes pendientes")
            accs = {a["name"]: a for a in self.accounts()}
            total = accs["spot"]["cash"] + accs["futuros"]["cash"]
            target_spot = (capital * frac_spot).quantize(Decimal("0.00000001"))
            target_fut = capital - target_spot
            # el capital se interpreta como patrimonio objetivo; la diferencia es un ajuste explícito
            for name, target in (("spot", target_spot), ("futuros", target_fut)):
                diff = target - accs[name]["cash"]
                if diff != 0:
                    self._cash(name, diff, "ajuste_capital", None,
                               f"Ajuste explícito del operador (patrimonio previo {fmt(total)})")
            self.db.log("contabilidad", f"Capital ajustado a {fmt(capital)} USDT (spot {fmt(target_spot)}, futuros {fmt(target_fut)})")
            return {"creado": False}

    def accounts(self) -> list[dict]:
        rows = self.db.query("SELECT * FROM accounts ORDER BY name DESC")
        for r in rows:
            for k in ("cash", "reserved", "margin_used"):
                r[k] = D(r[k])
        return rows

    def account(self, name: str) -> dict:
        r = self.db.one("SELECT * FROM accounts WHERE name=?", (name,))
        if not r:
            raise SimError("Cuentas sin inicializar: guarda el capital virtual primero")
        for k in ("cash", "reserved", "margin_used"):
            r[k] = D(r[k])
        return r

    def _cash(self, account: str, amount: Decimal, kind: str, ref: str | None, note: str | None = None,
              ts: int | None = None) -> Decimal:
        a = self.account(account)
        new = a["cash"] + amount
        self.db.execute("UPDATE accounts SET cash=? WHERE name=?", (fmt(new), account))
        self.db.execute("INSERT INTO ledger(ts,account,kind,amount,ref,cash_after,note) VALUES(?,?,?,?,?,?,?)",
                        (ts or now_ms(), account, kind, fmt(amount), ref, fmt(new), note))
        return new

    def _adj(self, account: str, field: str, delta: Decimal) -> None:
        a = self.account(account)
        v = a[field] + delta
        if v < 0 and v > Decimal("-0.000000001"):
            v = D0
        if v < 0:
            raise SimError(f"{field} negativo en {account}")
        self.db.execute(f"UPDATE accounts SET {field}=? WHERE name=?", (fmt(v), account))

    @staticmethod
    def acct_of(market: str) -> str:
        return "spot" if market == "spot" else "futuros"

    def available(self, market: str, unrealized_fut: Decimal = D0) -> Decimal:
        a = self.account(self.acct_of(market))
        if market == "spot":
            return a["cash"] - a["reserved"]
        return a["cash"] + min(unrealized_fut, D0) - a["margin_used"] - a["reserved"]

    # ------------------------------------------------------------- órdenes
    def _event(self, oid: str, status: str, detail: str | None = None, ts: int | None = None) -> None:
        self.db.execute("INSERT INTO order_events(order_id,ts,status,detail) VALUES(?,?,?,?)",
                        (oid, ts or now_ms(), status, detail))

    def _set_order(self, oid: str, **kw) -> None:
        kw["updated_ts"] = kw.get("updated_ts") or now_ms()
        cols = ", ".join(f"{k}=?" for k in kw)
        self.db.execute(f"UPDATE orders SET {cols} WHERE id=?", (*kw.values(), oid))

    def get_order(self, oid: str) -> dict | None:
        return self.db.one("SELECT * FROM orders WHERE id=?", (oid,))

    def _create_order(self, oid, *, decision_id, position_id, market, symbol, side, intent, otype, qty,
                      limit_price, origin="en_vivo", ts=None) -> dict:
        ts = ts or now_ms()
        self.db.execute(
            "INSERT INTO orders(id,decision_id,position_id,market,symbol,side,intent,type,qty,limit_price,status,"
            "created_ts,updated_ts,origin) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (oid, decision_id, position_id, market, symbol, side, intent, otype, fmt(qty),
             fmt(limit_price) if limit_price is not None else None, "creada", ts, ts, origin))
        self._event(oid, "creada", f"{intent} {side} {fmt(qty)} @ {fmt(limit_price) if limit_price else 'mercado'}", ts)
        return self.get_order(oid)

    def _reject(self, oid: str, reason: str) -> dict:
        self._set_order(oid, status="rechazada", reason=reason)
        self._event(oid, "rechazada", reason)
        return self.get_order(oid)

    @staticmethod
    def _walk(book_side, qty: Decimal, limit: Decimal, buy: bool):
        fills = []
        remaining = qty
        for price, avail in book_side:
            if remaining <= 0:
                break
            if (buy and price > limit) or (not buy and price < limit):
                break
            q = min(remaining, avail)
            if q > 0:
                fills.append((price, q))
                remaining -= q
        return fills, remaining

    def execute_ioc(self, *, oid: str, decision_id: str | None, position_id: int | None, market: str,
                    symbol: str, side: str, intent: str, qty: Decimal, instrument: dict, book: dict,
                    max_slip_pct: Decimal, now: int, open_params: dict | None = None,
                    max_book_age_ms: int = 5000) -> dict:
        """Orden IOC idempotente: si `oid` ya existe, devuelve la existente sin re-ejecutar."""
        with self.db.tx():
            existing = self.get_order(oid)
            if existing:
                return {"order": existing, "duplicada": True}
            buy = side == "compra"
            rules = instrument["rules"]
            levels = book["asks"] if buy else book["bids"]
            best = levels[0][0] if levels else None
            limit = None
            if best is not None:
                slip = max_slip_pct / Decimal(100)
                tick = D(rules.get("price_tick"))
                limit = round_price(best * (D1 + slip) if buy else best * (D1 - slip), tick, up=buy)
            o = self._create_order(oid, decision_id=decision_id, position_id=position_id, market=market,
                                   symbol=symbol, side=side, intent=intent, otype="limite_ioc", qty=qty,
                                   limit_price=limit, ts=now)
            # --- validaciones de aceptación
            if best is None:
                return {"order": self._reject(oid, "Libro vacío"), "duplicada": False}
            age = now - int(book["recv_ts"])
            if age > max_book_age_ms:
                return {"order": self._reject(oid, f"Libro desactualizado ({age} ms)"), "duplicada": False}
            if qty <= 0:
                return {"order": self._reject(oid, "Cantidad nula"), "duplicada": False}
            cs = D(rules.get("contract_size", 1)) if market == "futuros" else D1
            fee_rate = D(rules.get("taker_fee"))
            acct = self.acct_of(market)
            reserve = D0
            if intent == "apertura":
                lev = Decimal(open_params["leverage"]) if market == "futuros" else D1
                est_notional = qty * cs * limit
                est_fee = est_notional * fee_rate
                reserve = (est_notional / lev) + est_fee
                if market == "spot":
                    step = D(rules["qty_step"])
                    if floor_step(qty, step) != qty:
                        return {"order": self._reject(oid, "Cantidad fuera del paso permitido"), "duplicada": False}
                    if qty * best < D(rules.get("min_notional")):
                        return {"order": self._reject(oid, "Nominal inferior al mínimo del instrumento"), "duplicada": False}
                else:
                    if qty < D(rules["min_vol"]) or floor_step(qty, D(rules["vol_step"])) != qty:
                        return {"order": self._reject(oid, "Contratos fuera de mínimo/paso"), "duplicada": False}
                    if qty > D(rules["max_vol"]):
                        return {"order": self._reject(oid, "Contratos por encima del máximo"), "duplicada": False}
                avail = self.available(market, open_params.get("unrealized_fut", D0))
                if reserve > avail:
                    return {"order": self._reject(oid, f"Saldo insuficiente: requiere {fmt(reserve)}, disponible {fmt(avail)}"),
                            "duplicada": False}
                self._adj(acct, "reserved", reserve)
            else:
                pos = self.position(position_id)
                if not pos or pos["status"] != "abierta":
                    return {"order": self._reject(oid, "Posición inexistente o cerrada"), "duplicada": False}
                if qty > D(pos["qty"]):
                    return {"order": self._reject(oid, "Cantidad mayor que la posición"), "duplicada": False}
            self._set_order(oid, status="aceptada", accepted_ts=now, reserved=fmt(reserve), updated_ts=now)
            self._event(oid, "aceptada", f"reserva {fmt(reserve)}", now)

            fills, remaining = self._walk(levels, qty, limit, buy)
            if market == "spot" and fills:
                pass
            evidence = json.dumps({"libro_recv_ts": book["recv_ts"], "libro_market_ts": book.get("market_ts"),
                                   "mejor": fmt(best), "limite": fmt(limit),
                                   "niveles": [[fmt(p), fmt(q)] for p, q in levels[:10]],
                                   "unidad": book.get("unit")})
            total_q = D0
            total_notional = D0
            total_fee = D0
            for i, (price, q) in enumerate(fills, start=1):
                notional = q * cs * price
                fee = notional * fee_rate
                self.db.execute(
                    "INSERT INTO fills(order_id,seq,ts,market,symbol,side,price,qty,notional,fee,liquidity,evidence,origin)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (oid, i, now, market, symbol, side, fmt(price), fmt(q), fmt(notional), fmt(fee), "taker",
                     evidence if i == 1 else None, "en_vivo"))
                total_q += q
                total_notional += notional
                total_fee += fee
            if reserve:
                self._adj(acct, "reserved", -reserve)
            if total_q == 0:
                self._set_order(oid, status="cancelada", reason="Sin liquidez dentro del deslizamiento máximo",
                                updated_ts=now)
                self._event(oid, "cancelada", "IOC sin ejecución", now)
                return {"order": self.get_order(oid), "duplicada": False, "position_id": position_id}
            avg = total_notional / (total_q * cs)
            if intent == "apertura":
                pid = self._apply_open(market, symbol, instrument, side, total_q, cs, total_notional, total_fee,
                                       avg, open_params, decision_id, now, oid)
            else:
                pid = position_id
                self._apply_close(pid, total_q, cs, avg, total_notional, total_fee, now, oid,
                                  open_params.get("exit_reason") if open_params else "manual")
            status = "completada" if remaining == 0 else "cancelada"
            if remaining > 0:
                self._event(oid, "parcial", f"ejecutado {fmt(total_q)} de {fmt(qty)}", now)
            self._set_order(oid, status=status, filled_qty=fmt(total_q), avg_price=fmt(avg), fee=fmt(total_fee),
                            position_id=pid, updated_ts=now,
                            reason=None if remaining == 0 else f"Resto {fmt(remaining)} cancelado (IOC, liquidez insuficiente)")
            self._event(oid, status, f"{fmt(total_q)} @ {fmt(avg)} comisión {fmt(total_fee)}", now)
            return {"order": self.get_order(oid), "duplicada": False, "position_id": pid}

    # ------------------------------------------------------------ posiciones
    def position(self, pid: int | None) -> dict | None:
        if pid is None:
            return None
        return self.db.one("SELECT * FROM positions WHERE id=?", (pid,))

    def open_positions(self) -> list[dict]:
        return self.db.query("SELECT * FROM positions WHERE status='abierta' ORDER BY opened_ts")

    def _apply_open(self, market, symbol, instrument, side, q, cs, notional, fee, avg, p, decision_id, now, oid):
        acct = self.acct_of(market)
        pos_side = p["side"]
        lev = int(p["leverage"]) if market == "futuros" else 1
        margin = (notional / Decimal(lev)).quantize(Q8, rounding=ROUND_CEILING) if market == "futuros" else D0
        if market == "spot":
            self._cash(acct, -(notional + fee), "compra", oid, f"Compra {symbol}: nominal {fmt(notional)} + comisión {fmt(fee)}", now)
        else:
            self._cash(acct, -fee, "comision", oid, f"Comisión apertura {symbol}", now)
            self._adj(acct, "margin_used", margin)
        sign = D1 if pos_side == "long" else -D1
        stop = avg * (D1 - sign * D(p["stop_pct"]) / 100)
        target = avg * (D1 + sign * D(p["target_pct"]) / 100)
        tick = D(instrument["rules"].get("price_tick"))
        stop = round_price(stop, tick, up=(pos_side == "short"))
        target = round_price(target, tick, up=(pos_side == "long"))
        liq = None
        if market == "futuros":
            mmr = D(instrument["rules"].get("mmr"))
            liq = avg * (D1 - sign * (D1 / Decimal(lev) - mmr))
        cur = self.db.execute(
            "INSERT INTO positions(market,symbol,base,side,qty,contract_size,entry_price,cost_basis,margin,leverage,"
            "stop_price,target_price,opened_ts,max_hold_until,status,fees,entry_decision_id,liq_price,entry_fees_open,qty_initial)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (market, symbol, instrument["base"], pos_side, fmt(q), fmt(cs), fmt(avg), fmt(notional), fmt(margin), lev,
             fmt(stop), fmt(target), now, now + int(p["max_minutes"]) * 60_000, "abierta", fmt(fee), decision_id,
             fmt(liq) if liq is not None else None, fmt(fee), fmt(q)))
        return cur.lastrowid

    def _apply_close(self, pid, q, cs, avg, notional, fee, now, oid, reason, origin="en_vivo"):
        pos = self.position(pid)
        acct = self.acct_of(pos["market"])
        Q = D(pos["qty"])
        if q >= Q:  # cierre total: se libera exactamente lo que queda
            cost_part, entry_fee_part, margin_part = D(pos["cost_basis"]), D(pos["entry_fees_open"]), D(pos["margin"])
        else:
            frac = q / Q
            cost_part = (D(pos["cost_basis"]) * frac).quantize(Q12)
            entry_fee_part = (D(pos["entry_fees_open"]) * frac).quantize(Q12)
            margin_part = (D(pos["margin"]) * frac).quantize(Q12)
        sign = D1 if pos["side"] == "long" else -D1
        if pos["market"] == "spot":
            gross = notional - cost_part
            self._cash(acct, notional - fee, "venta", oid,
                       f"Venta {pos['symbol']}: nominal {fmt(notional)} - comisión {fmt(fee)}", now)
        else:
            gross = sign * (avg - D(pos["entry_price"])) * q * cs
            self._cash(acct, gross, "resultado_realizado", oid, f"Resultado {pos['symbol']}", now)
            self._cash(acct, -fee, "comision", oid, f"Comisión cierre {pos['symbol']}", now)
            self._adj(acct, "margin_used", -margin_part)
        net = gross - fee - entry_fee_part
        new_q = Q - q
        status = "abierta" if new_q > 0 else "cerrada"
        upd = {
            "qty": fmt(new_q), "cost_basis": fmt(D(pos["cost_basis"]) - cost_part),
            "entry_fees_open": fmt(D(pos["entry_fees_open"]) - entry_fee_part),
            "margin": fmt(D(pos["margin"]) - margin_part),
            "realized_pnl": fmt(D(pos["realized_pnl"]) + net), "fees": fmt(D(pos["fees"]) + fee),
            "proceeds": fmt(D(pos["proceeds"]) + notional), "status": status,
        }
        if status == "cerrada":
            upd.update({"closed_ts": now, "exit_reason": reason, "exit_price": fmt(avg), "exit_pending": None})
        else:
            upd["exit_pending"] = reason
        cols = ", ".join(f"{k}=?" for k in upd)
        self.db.execute(f"UPDATE positions SET {cols} WHERE id=?", (*upd.values(), pid))
        return net

    def next_exit_id(self, pid: int, prefix: str = "X") -> str:
        n = self.db.scalar("SELECT COUNT(*) FROM orders WHERE position_id=? AND id LIKE ?", (pid, f"{prefix}-%")) or 0
        return f"{prefix}-{pid}-{n + 1}"

    # -------------------------------------------------- órdenes en reposo
    def place_target_order(self, pid: int, now: int) -> dict | None:
        """Orden límite de objetivo, pendiente. Idempotente: una activa por posición."""
        with self.db.tx():
            pos = self.position(pid)
            if not pos or pos["status"] != "abierta":
                return None
            active = self.db.one("SELECT * FROM orders WHERE position_id=? AND type='limite' AND status IN ('aceptada','parcial')",
                                 (pid,))
            if active:
                return active
            oid = self.next_exit_id(pid, "T")
            side = "venta" if pos["side"] == "long" else "compra"
            self._create_order(oid, decision_id=pos["entry_decision_id"], position_id=pid, market=pos["market"],
                               symbol=pos["symbol"], side=side, intent="cierre", otype="limite", qty=D(pos["qty"]),
                               limit_price=D(pos["target_price"]), ts=now)
            self._set_order(oid, status="aceptada", accepted_ts=now, updated_ts=now)
            self._event(oid, "aceptada", "Orden objetivo en reposo (simulada localmente)", now)
            return self.get_order(oid)

    def cancel_order(self, oid: str, reason: str, now: int | None = None) -> dict | None:
        with self.db.tx():
            o = self.get_order(oid)
            if not o or o["status"] in TERMINAL:
                return o
            if D(o["reserved"]) > 0:
                self._adj(self.acct_of(o["market"]), "reserved", -D(o["reserved"]))
            self._set_order(oid, status="cancelada", reason=reason, reserved="0", updated_ts=now or now_ms())
            self._event(oid, "cancelada", reason, now)
            return self.get_order(oid)

    def pending_orders(self) -> list[dict]:
        return self.db.query("SELECT * FROM orders WHERE status IN ('creada','aceptada','parcial') ORDER BY created_ts")

    def on_price(self, market: str, symbol: str, bid: Decimal, ask: Decimal, bid_qty, ask_qty, instrument: dict,
                 now: int, origin: str = "en_vivo") -> list[dict]:
        """Revisa órdenes límite en reposo contra el mejor precio. Devuelve ejecuciones."""
        out = []
        orders = self.db.query("SELECT * FROM orders WHERE market=? AND symbol=? AND type='limite' "
                               "AND status IN ('aceptada','parcial')", (market, symbol))
        for o in orders:
            with self.db.tx():
                o = self.get_order(o["id"])
                if o["status"] not in ("aceptada", "parcial"):
                    continue
                limit = D(o["limit_price"])
                sell = o["side"] == "venta"
                crossed = (bid >= limit) if sell else (ask <= limit)
                if not crossed:
                    continue
                pos = self.position(o["position_id"])
                if not pos or pos["status"] != "abierta":
                    self.cancel_order(o["id"], "Posición ya cerrada", now)
                    continue
                remaining = min(D(o["qty"]) - D(o["filled_qty"]), D(pos["qty"]))
                visible = D(bid_qty if sell else ask_qty) if (bid_qty if sell else ask_qty) else None
                q = min(remaining, visible) if visible is not None and visible > 0 else remaining
                if market == "spot":
                    q = floor_step(q, D(instrument["rules"]["qty_step"]))
                else:
                    q = floor_step(q, D(instrument["rules"]["vol_step"]))
                if q <= 0:
                    continue
                cs = D(pos["contract_size"] or 1)
                notional = q * cs * limit
                fee = notional * D(instrument["rules"].get("maker_fee"))
                seq = (self.db.scalar("SELECT COUNT(*) FROM fills WHERE order_id=?", (o["id"],)) or 0) + 1
                self.db.execute(
                    "INSERT INTO fills(order_id,seq,ts,market,symbol,side,price,qty,notional,fee,liquidity,evidence,origin)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (o["id"], seq, now, market, symbol, o["side"], fmt(limit), fmt(q), fmt(notional), fmt(fee), "maker",
                     json.dumps({"bid": fmt(bid), "ask": fmt(ask), "visible": fmt(visible) if visible else None,
                                 "aproximacion": "se ignora la posición en la cola"}), origin))
                self._apply_close(pos["id"], q, cs, limit, notional, fee, now, o["id"], "objetivo", origin)
                filled = D(o["filled_qty"]) + q
                prev_notional = D(o["avg_price"] or 0) * D(o["filled_qty"])
                avg = (prev_notional + limit * q) / filled
                status = "completada" if filled >= D(o["qty"]) or self.position(pos["id"])["status"] == "cerrada" else "parcial"
                self._set_order(o["id"], status=status, filled_qty=fmt(filled), avg_price=fmt(avg),
                                fee=fmt(D(o["fee"]) + fee), updated_ts=now, origin=origin)
                self._event(o["id"], status, f"{fmt(q)} @ {fmt(limit)} ({origin})", now)
                out.append({"order_id": o["id"], "qty": q, "price": limit, "status": status})
        return out

    # ---------------------------------------------------------------- funding
    def apply_funding(self, pid: int, settle_ts: int, rate: Decimal, mark: Decimal, origin: str = "en_vivo") -> Decimal | None:
        with self.db.tx():
            pos = self.position(pid)
            if not pos or pos["market"] != "futuros" or pos["opened_ts"] > settle_ts:
                return None
            if pos["status"] != "abierta" and (pos["closed_ts"] or 0) <= settle_ts:
                return None
            if self.db.one("SELECT 1 FROM funding_applied WHERE position_id=? AND settle_ts=?", (pid, settle_ts)):
                return None
            sign = D1 if pos["side"] == "long" else -D1
            amount = -sign * D(pos["qty"]) * D(pos["contract_size"]) * mark * rate
            self._cash("futuros", amount, "funding", f"pos-{pid}",
                       f"Funding {pos['symbol']} tasa {fmt(rate)} ({origin})", now_ms())
            self.db.execute("INSERT INTO funding_applied(position_id,settle_ts,rate,mark,amount,origin,ts) VALUES(?,?,?,?,?,?,?)",
                            (pid, settle_ts, fmt(rate), fmt(mark), fmt(amount), origin, now_ms()))
            self.db.execute("UPDATE positions SET funding=?, realized_pnl=? WHERE id=?",
                            (fmt(D(pos["funding"]) + amount), fmt(D(pos["realized_pnl"]) + amount), pid))
            return amount

    # -------------------------------------------------------- liquidación
    def liquidate(self, pid: int, mark: Decimal, instrument: dict, now: int) -> Decimal | None:
        """Liquidación APROXIMADA en margen aislado al precio de liquidación estimado."""
        with self.db.tx():
            pos = self.position(pid)
            if not pos or pos["status"] != "abierta" or pos["market"] != "futuros":
                return None
            for o in self.db.query("SELECT id FROM orders WHERE position_id=? AND status IN ('aceptada','parcial')", (pid,)):
                self.cancel_order(o["id"], "Liquidación aproximada", now)
            price = D(pos["liq_price"])
            q = D(pos["qty"])
            cs = D(pos["contract_size"])
            oid = self.next_exit_id(pid, "L")
            self._create_order(oid, decision_id=None, position_id=pid, market="futuros", symbol=pos["symbol"],
                               side="venta" if pos["side"] == "long" else "compra", intent="cierre",
                               otype="liquidacion", qty=q, limit_price=price, ts=now)
            notional = q * cs * price
            fee = notional * D(instrument["rules"].get("taker_fee"))
            self.db.execute(
                "INSERT INTO fills(order_id,seq,ts,market,symbol,side,price,qty,notional,fee,liquidity,evidence,origin)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (oid, 1, now, "futuros", pos["symbol"], "venta" if pos["side"] == "long" else "compra", fmt(price),
                 fmt(q), fmt(notional), fmt(fee), "taker", json.dumps({"precio_justo": fmt(mark), "aproximacion": True}),
                 "en_vivo"))
            net = self._apply_close(pid, q, cs, price, notional, fee, now, oid, "liquidacion_aproximada")
            self._set_order(oid, status="completada", filled_qty=fmt(q), avg_price=fmt(price), fee=fmt(fee), updated_ts=now)
            self._event(oid, "completada", "Liquidación aproximada", now)
            return net

    # ------------------------------------------------------- conciliación
    def reconcile_on_start(self) -> dict:
        """Tras un reinicio: cierra órdenes IOC inconclusas y verifica invariantes."""
        report = {"ioc_canceladas": 0, "reservas_liberadas": "0", "diferencias_libro_mayor": []}
        with self.db.tx():
            for o in self.db.query("SELECT * FROM orders WHERE status IN ('creada','aceptada','parcial') AND type!='limite'"):
                self.cancel_order(o["id"], "Conciliación tras reinicio: orden inconclusa")
                report["ioc_canceladas"] += 1
            # Las reservas deben coincidir con las órdenes activas
            for a in self.accounts():
                active = sum((D(r["reserved"]) for r in self.db.query(
                    "SELECT reserved FROM orders WHERE status IN ('creada','aceptada','parcial') AND market IN (?,?)",
                    ("spot", "spot") if a["name"] == "spot" else ("futuros", "futuros"))), D0)
                if a["reserved"] != active:
                    self.db.execute("UPDATE accounts SET reserved=? WHERE name=?", (fmt(active), a["name"]))
                    report["reservas_liberadas"] = fmt(a["reserved"] - active)
        report["diferencias_libro_mayor"] = self.verify_ledger()
        return report

    def verify_ledger(self) -> list[str]:
        """Invariantes: efectivo == suma del libro mayor; margen == suma de márgenes abiertos."""
        problems = []
        for a in self.accounts():
            s = sum((D(r["amount"]) for r in self.db.query("SELECT amount FROM ledger WHERE account=?", (a["name"],))), D0)
            if s != a["cash"]:
                problems.append(f"{a['name']}: efectivo {fmt(a['cash'])} ≠ libro mayor {fmt(s)}")
        m = sum((D(r["margin"]) for r in self.db.query("SELECT margin FROM positions WHERE status='abierta' AND market='futuros'")), D0)
        fa = self.db.one("SELECT margin_used FROM accounts WHERE name='futuros'")
        if fa and abs(D(fa["margin_used"]) - m) > Decimal("0.00000001"):
            problems.append(f"futuros: margen {fa['margin_used']} ≠ suma de posiciones {fmt(m)}")
        return problems
