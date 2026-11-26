/* Gráficas en canvas sin dependencias externas. */
(function () {
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

  function setup(canvas) {
    const r = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, Math.round(r.width * dpr));
    canvas.height = Math.max(1, Math.round(r.height * dpr));
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w: r.width, h: r.height };
  }

  function niceTicks(lo, hi, n) {
    const span = hi - lo || Math.abs(hi) || 1;
    const step0 = span / n;
    const mag = Math.pow(10, Math.floor(Math.log10(step0)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0) || step0;
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-12; v += step) out.push(v);
    return out;
  }

  function fmtP(v) {
    const a = Math.abs(v);
    const d = a >= 1000 ? 1 : a >= 1 ? 4 : a >= 0.01 ? 6 : 8;
    return Number(v).toFixed(d).replace(/\.?0+$/, "");
  }

  function fmtT(t, long) {
    const d = new Date(t);
    const p = (x) => String(x).padStart(2, "0");
    return long ? `${p(d.getDate())}/${p(d.getMonth() + 1)} ${p(d.getHours())}:${p(d.getMinutes())}`
                : `${p(d.getHours())}:${p(d.getMinutes())}`;
  }

  class Candles {
    constructor(canvas, tip) {
      this.c = canvas; this.tip = tip; this.data = null;
      canvas.addEventListener("mousemove", (e) => this.hover(e));
      canvas.addEventListener("mouseleave", () => { this.hx = null; this.draw(); });
      new ResizeObserver(() => this.draw()).observe(canvas);
    }
    set(data) { this.data = data; this.status = null; this.draw(); }
    /* Estados visibles: «Cargando…» y errores, sin borrar datos previos hasta tener los nuevos. */
    setStatus(msg, isError) { this.status = msg; this.statusErr = !!isError; if (isError) this.data = null; this.draw(); }
    hover(e) { const r = this.c.getBoundingClientRect(); this.hx = e.clientX - r.left; this.draw(); }
    draw() {
      const { ctx, w, h } = setup(this.c);
      ctx.clearRect(0, 0, w, h);
      const d = this.data;
      if (!d || !d.velas || !d.velas.length) {
        ctx.fillStyle = this.statusErr ? css("--loss") : css("--tx3"); ctx.font = "13px Segoe UI";
        ctx.fillText(this.status || (d ? "Sin velas cerradas almacenadas para este instrumento todavía" : "Elige un instrumento"), 16, h / 2);
        if (this.tip) this.tip.textContent = "";
        return;
      }
      const ks = d.velas, padR = 78, padB = 22, padT = 26;
      const pw = w - padR - 8, ph = h - padB - padT;
      let lo = Infinity, hi = -Infinity;
      ks.forEach((k) => { lo = Math.min(lo, k.l); hi = Math.max(hi, k.h); });
      const lv = [];
      if (d.posicion) ["entry_price", "stop_price", "target_price", "liq_price"].forEach((f) => d.posicion[f] && lv.push(+d.posicion[f]));
      (d.pendientes || []).forEach((o) => o.limit_price && lv.push(+o.limit_price));
      lv.forEach((v) => { if (v > lo * 0.97 && v < hi * 1.03) { lo = Math.min(lo, v); hi = Math.max(hi, v); } });
      const m = (hi - lo) * 0.06 || hi * 0.001; lo -= m; hi += m;
      const y = (v) => padT + (hi - v) / (hi - lo) * ph;
      const bw = pw / ks.length;
      const x = (i) => 8 + i * bw + bw / 2;
      ctx.font = "11px Consolas, monospace";
      ctx.strokeStyle = css("--line"); ctx.fillStyle = css("--tx3"); ctx.lineWidth = 1;
      niceTicks(lo, hi, 6).forEach((v) => {
        ctx.beginPath(); ctx.moveTo(8, y(v) + .5); ctx.lineTo(8 + pw, y(v) + .5); ctx.stroke();
        ctx.fillText(fmtP(v), 8 + pw + 6, y(v) + 4);
      });
      const every = Math.max(1, Math.ceil(ks.length / 8));
      const span = ks[ks.length - 1].t - ks[0].t;
      ks.forEach((k, i) => { if (i % every === 0) ctx.fillText(fmtT(k.t, span > 86400000), x(i) - 18, h - 6); });
      const up = css("--gain"), dn = css("--loss");
      ks.forEach((k, i) => {
        const col = k.c >= k.o ? up : dn;
        ctx.strokeStyle = col; ctx.fillStyle = col;
        ctx.beginPath(); ctx.moveTo(x(i), y(k.h)); ctx.lineTo(x(i), y(k.l)); ctx.stroke();
        const top = y(Math.max(k.o, k.c)), bh = Math.max(1, Math.abs(y(k.o) - y(k.c)));
        ctx.fillRect(x(i) - Math.max(1, bw * 0.35), top, Math.max(1, bw * 0.7), bh);
      });
      // Indicadores: EMA9 y EMA21 sobre los cierres mostrados (los mismos períodos que la política de reglas).
      const emaLine = (n, col) => {
        const a = 2 / (n + 1); let e = ks[0].c;
        ctx.save(); ctx.strokeStyle = col; ctx.lineWidth = 1.4; ctx.beginPath();
        ks.forEach((k, i) => { e = i ? a * k.c + (1 - a) * e : k.c; if (i) ctx.lineTo(x(i), y(e)); else ctx.moveTo(x(i), y(e)); });
        ctx.stroke(); ctx.restore();
        return e;
      };
      this.ema9 = emaLine(9, css("--acc"));
      this.ema21 = emaLine(21, css("--warn"));
      if (this.status && !this.statusErr) { ctx.fillStyle = css("--tx3"); ctx.font = "12px Segoe UI"; ctx.fillText(this.status, 8 + pw - 90, padT - 8); ctx.font = "11px Consolas, monospace"; }
      const line = (v, col, label, dash) => {
        if (v == null || v < lo || v > hi) return;
        ctx.save(); ctx.strokeStyle = col; ctx.setLineDash(dash || [6, 4]); ctx.beginPath();
        ctx.moveTo(8, y(v)); ctx.lineTo(8 + pw, y(v)); ctx.stroke(); ctx.restore();
        ctx.fillStyle = col; ctx.fillRect(8 + pw + 2, y(v) - 8, padR - 4, 16);
        ctx.fillStyle = "#0b0f15"; ctx.fillText(label + " " + fmtP(v), 8 + pw + 5, y(v) + 4);
      };
      if (d.posicion) {
        line(+d.posicion.entry_price, css("--acc"), "E", [2, 0]);
        line(+d.posicion.stop_price, dn, "S");
        line(+d.posicion.target_price, up, "O");
        if (d.posicion.liq_price) line(+d.posicion.liq_price, css("--block"), "L", [2, 3]);
      }
      (d.pendientes || []).forEach((o) => line(+o.limit_price, css("--warn"), "P", [3, 3]));
      const t0 = ks[0].t, dt = ks.length > 1 ? ks[1].t - ks[0].t : 60000;
      (d.ejecuciones || []).forEach((f) => {
        const i = Math.floor((f.ts - t0) / dt);
        if (i < 0 || i >= ks.length) return;
        const buy = f.side === "compra", px = y(+f.price);
        ctx.beginPath();
        if (buy) { ctx.moveTo(x(i), px + 2); ctx.lineTo(x(i) - 6, px + 12); ctx.lineTo(x(i) + 6, px + 12); }
        else { ctx.moveTo(x(i), px - 2); ctx.lineTo(x(i) - 6, px - 12); ctx.lineTo(x(i) + 6, px - 12); }
        ctx.closePath();
        if (f.origin === "reconstruido") { ctx.strokeStyle = css("--warn"); ctx.lineWidth = 1.5; ctx.stroke(); ctx.lineWidth = 1; }
        else { ctx.fillStyle = buy ? css("--acc") : css("--warn"); ctx.fill(); }
      });
      if (this.hx != null && this.hx > 8 && this.hx < 8 + pw) {
        const i = Math.min(ks.length - 1, Math.max(0, Math.floor((this.hx - 8) / bw)));
        const k = ks[i];
        ctx.strokeStyle = css("--line2"); ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(x(i), padT); ctx.lineTo(x(i), padT + ph); ctx.stroke(); ctx.setLineDash([]);
        if (this.tip) this.tip.textContent = `${fmtT(k.t, true)}  A ${fmtP(k.o)}  Máx ${fmtP(k.h)}  Mín ${fmtP(k.l)}  C ${fmtP(k.c)}  Vol ${Number(k.v).toFixed(2)}`;
      } else if (this.tip) {
        const k = ks[ks.length - 1];
        this.tip.textContent = `Última vela cerrada ${fmtT(k.t, true)}  C ${fmtP(k.c)}`;
      }
    }
  }

  class Line {
    constructor(canvas, tip, opts) {
      this.c = canvas; this.tip = tip; this.opts = opts || {}; this.pts = null;
      canvas.addEventListener("mousemove", (e) => { const r = canvas.getBoundingClientRect(); this.hx = e.clientX - r.left; this.draw(); });
      canvas.addEventListener("mouseleave", () => { this.hx = null; this.draw(); });
      new ResizeObserver(() => this.draw()).observe(canvas);
    }
    set(pts) { this.pts = pts; this.draw(); }
    draw() {
      const { ctx, w, h } = setup(this.c);
      ctx.clearRect(0, 0, w, h);
      const p = this.pts;
      if (!p || p.length < 2) {
        ctx.fillStyle = css("--tx3"); ctx.font = "13px Segoe UI";
        ctx.fillText("Aún no hay suficientes puntos de patrimonio registrados", 16, h / 2);
        if (this.tip) this.tip.textContent = "";
        return;
      }
      const padR = 78, padB = 20, padT = 24, pw = w - padR - 8, ph = h - padB - padT;
      let lo = Math.min(...p.map((q) => q.v)), hi = Math.max(...p.map((q) => q.v));
      const base = this.opts.base;
      if (base != null) { lo = Math.min(lo, base); hi = Math.max(hi, base); }
      const m = (hi - lo) * 0.08 || Math.abs(hi) * 0.001 || 1; lo -= m; hi += m;
      const t0 = p[0].t, t1 = p[p.length - 1].t;
      const x = (t) => 8 + (t - t0) / ((t1 - t0) || 1) * pw;
      const y = (v) => padT + (hi - v) / (hi - lo) * ph;
      ctx.font = "11px Consolas, monospace"; ctx.strokeStyle = css("--line"); ctx.fillStyle = css("--tx3");
      niceTicks(lo, hi, 4).forEach((v) => { ctx.beginPath(); ctx.moveTo(8, y(v)); ctx.lineTo(8 + pw, y(v)); ctx.stroke(); ctx.fillText(fmtP(v), 8 + pw + 6, y(v) + 4); });
      if (base != null) { ctx.save(); ctx.strokeStyle = css("--tx3"); ctx.setLineDash([4, 4]); ctx.beginPath(); ctx.moveTo(8, y(base)); ctx.lineTo(8 + pw, y(base)); ctx.stroke(); ctx.restore(); }
      ctx.strokeStyle = css("--acc"); ctx.lineWidth = 1.6; ctx.beginPath();
      p.forEach((q, i) => { const X = x(q.t), Y = y(q.v); if (i) ctx.lineTo(X, Y); else ctx.moveTo(X, Y); });
      ctx.stroke(); ctx.lineWidth = 1;
      ctx.fillStyle = css("--warn");
      p.forEach((q) => { if (q.stale) ctx.fillRect(x(q.t) - 1, padT + ph - 4, 2, 4); });
      ctx.fillStyle = css("--tx3");
      ctx.fillText(fmtT(t0, true), 8, h - 4); ctx.fillText(fmtT(t1, true), 8 + pw - 70, h - 4);
      if (this.tip) {
        let q = p[p.length - 1];
        if (this.hx != null) { const t = t0 + (this.hx - 8) / pw * (t1 - t0); q = p.reduce((a, b) => Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a); }
        this.tip.textContent = `${fmtT(q.t, true)}  ${fmtP(q.v)} USDT` + (q.stale ? "  (con precios atrasados)" : "");
      }
    }
  }
  window.Charts = { Candles, Line, fmtP, fmtT };
})();
