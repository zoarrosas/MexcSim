/* Cerebro digital: proyección 3D en canvas 2D, sin dependencias.
   La nube con forma de cerebro es DECORATIVA; las neuronas y conexiones son el modelo real. */
(function () {
  function rng(seed) { let s = seed >>> 0; return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296); }

  function makeCloud(n) {
    const r = rng(42), pts = [];
    for (let i = 0; i < n; i++) {
      const u = r() * 2 - 1, th = r() * Math.PI * 2, s = Math.sqrt(1 - u * u);
      let x = s * Math.cos(th), y = u, z = s * Math.sin(th);
      const gyr = 1 + 0.07 * Math.sin(9 * Math.atan2(z, x)) * Math.sin(7 * y + 1.3);
      const side = x >= 0 ? 1 : -1;
      x = x * 0.62 * gyr + side * 0.08; y = y * 0.78 * gyr; z = z * 1.05 * gyr;
      if (y < -0.45 && z < -0.2) continue;
      pts.push([x, y, z]);
    }
    for (let i = 0; i < n / 8; i++) { // cerebelo
      const u = r() * 2 - 1, th = r() * Math.PI * 2, s = Math.sqrt(1 - u * u);
      pts.push([s * Math.cos(th) * 0.45, -0.55 + u * 0.18, -0.7 + s * Math.sin(th) * 0.25]);
    }
    return pts;
  }

  class Brain {
    constructor(canvas, tip, ovl) {
      this.c = canvas; this.tip = tip; this.ovl = ovl;
      this.cloud = makeCloud(1600);
      this.ry = 0.6; this.rx = -0.25; this.zoom = 1; this.auto = !matchMedia("(prefers-reduced-motion: reduce)").matches;
      this.visible = false; this.net = null; this.nodes = []; this.edges = [];
      this.drag = null; this.hover = null; this.last = 0;
      canvas.addEventListener("mousedown", (e) => { this.drag = [e.clientX, e.clientY]; });
      window.addEventListener("mouseup", () => { this.drag = null; });
      canvas.addEventListener("mousemove", (e) => this.onMove(e));
      canvas.addEventListener("wheel", (e) => { e.preventDefault(); this.setZoom(this.zoom * (e.deltaY < 0 ? 1.08 : 0.93)); }, { passive: false });
      document.addEventListener("visibilitychange", () => this.kick());
      this.loop = this.loop.bind(this);
    }
    setZoom(z) { this.zoom = Math.max(0.6, Math.min(2.4, z)); const el = document.getElementById("b-zoom"); if (el) el.value = this.zoom; this.kick(); }
    setVisible(v) { this.visible = v; this.kick(); }
    setAuto(v) { this.auto = v; this.kick(); }
    kick() { if (!this.raf && this.visible && !document.hidden) this.raf = requestAnimationFrame(this.loop); }

    setNetwork(net) {
      this.net = net; this.nodes = []; this.edges = [];
      if (!net || !net.disponible) { this.render(); return; }
      const L = net.capas.length;
      const acts = net.activaciones;
      net.capas.forEach((n, li) => {
        const z = -0.75 + 1.5 * li / Math.max(1, L - 1);
        const cols = Math.ceil(Math.sqrt(n)), rows = Math.ceil(n / cols);
        let amax = 1e-9;
        if (acts) acts[li].forEach((a) => (amax = Math.max(amax, Math.abs(a))));
        for (let i = 0; i < n; i++) {
          const cx = cols > 1 ? (i % cols) / (cols - 1) - 0.5 : 0, cy = rows > 1 ? Math.floor(i / cols) / (rows - 1) - 0.5 : 0;
          const sc = 0.55 * (n > 1 ? 1 : 0);
          const a = acts ? acts[li][i] : null;
          this.nodes.push({ li, i, p: [cx * sc, cy * sc * 0.8 + 0.05, z], a, an: acts ? Math.abs(a) / amax : null,
            name: li === 0 ? net.caracteristicas[i] : li === L - 1 ? "P(sube) (antes de calibrar)" : `oculta ${li}·${i}`,
            b: li > 0 ? net.sesgos[li - 1][i] : null });
        }
      });
      const idx = (li, i) => net.capas.slice(0, li).reduce((s, v) => s + v, 0) + i;
      const all = [];
      net.pesos.forEach((W, li) => W.forEach((row, i) => row.forEach((w, j) => all.push([idx(li, i), idx(li + 1, j), w]))));
      all.sort((a, b) => Math.abs(b[2]) - Math.abs(a[2]));
      this.edges = all.slice(0, 320);
      this.wmax = this.edges.length ? Math.abs(this.edges[0][2]) : 1;
      this.render();
    }

    project(p, w, h) {
      const [x0, y0, z0] = p;
      const cy = Math.cos(this.ry), sy = Math.sin(this.ry), cx = Math.cos(this.rx), sx = Math.sin(this.rx);
      const x1 = x0 * cy + z0 * sy, z1 = -x0 * sy + z0 * cy;
      const y2 = y0 * cx - z1 * sx, z2 = y0 * sx + z1 * cx;
      const f = 2.6 / (2.6 + z2 + 0.2);
      const s = Math.min(w, h) * 0.38 * this.zoom * f;
      return [w / 2 + x1 * s, h / 2 - y2 * s, z2, f];
    }

    onMove(e) {
      const r = this.c.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
      if (this.drag) {
        this.ry += (e.clientX - this.drag[0]) * 0.008; this.rx += (e.clientY - this.drag[1]) * 0.006;
        this.rx = Math.max(-1.3, Math.min(1.3, this.rx)); this.drag = [e.clientX, e.clientY]; this.kick(); return;
      }
      let best = null, bd = 144;
      (this.proj || []).forEach((q) => { const d = (q.x - mx) ** 2 + (q.y - my) ** 2; if (d < bd) { bd = d; best = q; } });
      this.hover = best ? best.n : null;
      if (best) {
        const n = best.n;
        this.tip.style.display = "block"; this.tip.style.left = mx + 14 + "px"; this.tip.style.top = my + 10 + "px";
        this.tip.textContent = `Capa ${n.li} · ${n.name}` + (n.a != null ? ` · activación ${n.a.toFixed(4)}` : "") + (n.b != null ? ` · sesgo ${n.b.toFixed(3)}` : "");
      } else this.tip.style.display = "none";
      this.kick();
    }

    loop(t) {
      this.raf = null;
      if (!this.visible || document.hidden) return;
      const dt = this.last ? Math.min(50, t - this.last) : 16; this.last = t;
      if (this.auto && !this.drag) this.ry += dt * 0.00012;
      this.render();
      if (this.auto || this.drag) this.raf = requestAnimationFrame(this.loop);
      else this.last = 0;
    }

    render() {
      const c = this.c, r = c.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
      if (!r.width) return;
      c.width = r.width * dpr; c.height = r.height * dpr;
      const ctx = c.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const w = r.width, h = r.height;
      ctx.clearRect(0, 0, w, h);
      // nube decorativa
      this.cloud.forEach((p) => {
        const [x, y, z, f] = this.project(p, w, h);
        ctx.fillStyle = `rgba(110,150,210,${0.05 + 0.12 * (1 - (z + 1) / 2)})`;
        ctx.fillRect(x, y, 1.4 * f, 1.4 * f);
      });
      if (!this.net || !this.net.disponible) {
        this.ovl.textContent = "Sin modelo entrenado todavía: solo se muestra la forma decorativa.";
        this.proj = []; return;
      }
      const pr = this.nodes.map((n) => { const [x, y, z, f] = this.project(n.p, w, h); return { x, y, z, f, n }; });
      this.edges.forEach(([a, b, wv]) => {
        const A = pr[a], B = pr[b];
        const al = 0.08 + 0.5 * Math.abs(wv) / this.wmax;
        ctx.strokeStyle = wv >= 0 ? `rgba(90,169,255,${al})` : `rgba(240,97,109,${al})`;
        ctx.lineWidth = 0.4 + 1.6 * Math.abs(wv) / this.wmax;
        ctx.beginPath(); ctx.moveTo(A.x, A.y); ctx.lineTo(B.x, B.y); ctx.stroke();
      });
      pr.sort((a, b) => b.z - a.z).forEach((q) => {
        const n = q.n, glow = n.an != null ? n.an : 0.35;
        const rad = (2.2 + 4 * glow) * q.f * this.zoom;
        const g = ctx.createRadialGradient(q.x, q.y, 0, q.x, q.y, rad * 2.4);
        const col = n.li === 0 ? "120,220,170" : n.li === this.net.capas.length - 1 ? "255,200,90" : "150,190,255";
        g.addColorStop(0, `rgba(${col},${0.35 + 0.65 * glow})`); g.addColorStop(1, `rgba(${col},0)`);
        ctx.fillStyle = g; ctx.beginPath(); ctx.arc(q.x, q.y, rad * 2.4, 0, Math.PI * 2); ctx.fill();
        if (this.hover === n) { ctx.strokeStyle = "#fff"; ctx.beginPath(); ctx.arc(q.x, q.y, rad + 2, 0, Math.PI * 2); ctx.stroke(); }
      });
      this.proj = pr;
      const n = this.net;
      const role = n.version === n.seleccionado ? "SELECCIONADO para decisiones" : `NO seleccionado (estado: ${n.estado})`;
      this.ovl.textContent = `Modelo ${n.version} · ${n.tipo} · ${role} · capas ${n.capas.join("-")}` +
        (n.entrada_instrumento ? ` · activaciones de ${n.entrada_instrumento}` : " · sin activaciones") +
        ` · ${this.edges.length} conexiones de mayor |peso|`;
    }
  }
  window.Brain = Brain;
})();
