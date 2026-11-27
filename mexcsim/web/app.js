/* Dashboard MexcSim. Toda la información proviene del servidor local; la interfaz
   no recalcula decisiones: muestra las decisiones registradas por el motor. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const S = { view: "mercado", summary: null, settings: null, term: null, uniRows: [], sort: {}, models: null, brainInit: false };

  async function api(path, opts = {}) {
    const o = { credentials: "same-origin", headers: { "X-MexcSim": "1" }, ...opts };
    if (o.body && typeof o.body !== "string") { o.body = JSON.stringify(o.body); o.headers["Content-Type"] = "application/json"; }
    const r = await fetch(path, o);
    if (r.status === 401) { location.href = "/login"; throw new Error("Sesión expirada"); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || `Error ${r.status}`);
    return j;
  }

  // ------------------------------------------------------------ formato
  const nf = (x, d = 2) => (x == null || x === "" || isNaN(+x)) ? "—" : (+x).toLocaleString("es-MX", { minimumFractionDigits: d, maximumFractionDigits: d });
  const px = (x) => x == null ? "—" : Charts.fmtP(+x);
  const sgn = (x) => +x > 0 ? "gain" : +x < 0 ? "loss" : "";
  const money = (x, d = 2) => `<span class="${sgn(x)}">${+x > 0 ? "+" : ""}${nf(x, d)}</span>`;
  const t = (ms) => ms ? new Date(ms).toLocaleString("es-MX", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—";
  const age = (ms) => ms == null ? "—" : ms < 1500 ? "ahora" : ms < 90000 ? `${Math.round(ms / 1000)} s` : ms < 5400000 ? `${Math.round(ms / 60000)} min` : `${(ms / 3600000).toFixed(1)} h`;
  const ACT = { entrada_larga: ["Entrada larga", "gain"], entrada_corta: ["Entrada corta", "loss"], mantener: ["Mantener", "info"],
    esperar: ["Esperar", "stale"], salida_stop: ["Salida por stop", "loss"], salida_objetivo: ["Salida por objetivo", "gain"],
    salida_tiempo: ["Salida por tiempo", "warn"], salida_reversion: ["Salida por reversión", "warn"], bloqueada: ["Bloqueada", "block"],
    salida_manual: ["Salida manual", "warn"] };
  const actTag = (a) => a ? `<span class="tag ${(ACT[a] || [a, ""])[1]}">${esc((ACT[a] || [a])[0])}</span>` : "—";
  const OST = { creada: "info", aceptada: "info", parcial: "warn", completada: "gain", cancelada: "stale", rechazada: "loss" };
  const ordTag = (s) => `<span class="tag ${OST[s] || ""}">${esc(s)}</span>`;
  const TRD = { inactivas: "Inactivas", activas: "Activas", pausa_entradas: "Entradas en pausa", cierre_preparado: "Cierre preparado" };
  const MLS = { datos_insuficientes: "Datos insuficientes", entrenamiento_pendiente: "Entrenamiento pendiente",
    entrenamiento_en_curso: "Entrenamiento en curso", modelo_seleccionado: "Modelo seleccionado",
    publicado_sin_seleccionar: "Publicado, sin seleccionar", sin_modelo_publicado: "Sin modelo publicado (candidatos rechazados o pendientes)" };
  const MST = { candidato: "info", rechazado: "loss", publicado: "gain", seleccionado: "gain", retirado: "stale", entrenando: "warn" };

  function toast(msg, ok = true) {
    const el = $("toast"); el.textContent = msg; el.className = "toast show " + (ok ? "ok" : "err");
    clearTimeout(toast.t); toast.t = setTimeout(() => (el.className = "toast"), 6000);
  }
  function showMsg(id, msg, ok) { const el = $(id); el.textContent = msg; el.className = "msg show " + (ok ? "ok" : "err"); }

  // ------------------------------------------------------------ tablas
  function table(el, cols, rows, opts = {}) {
    const key = el.id, st = S.sort[key] || opts.sort || {};
    let data = rows.slice();
    if (st.k) {
      const c = cols.find((c) => c.k === st.k);
      const val = c && c.sv ? c.sv : (r) => r[st.k];
      data.sort((a, b) => { const x = val(a), y = val(b); const nx = +x, ny = +y;
        const r = (!isNaN(nx) && !isNaN(ny) && x !== null && y !== null && x !== "" && y !== "") ? nx - ny : String(x ?? "").localeCompare(String(y ?? ""));
        return st.d === "desc" ? -r : r; });
    }
    const head = "<thead><tr>" + cols.map((c) => `<th class="${c.num ? "num " : ""}${c.nosort ? "" : "sort"}" data-k="${c.k}"` +
      (st.k === c.k ? ` aria-sort="${st.d === "desc" ? "descending" : "ascending"}"` : "") + `>${esc(c.l)}</th>`).join("") + "</tr></thead>";
    const body = data.length ? data.map((r, i) => `<tr class="${opts.click ? "click" : ""}${opts.sel && opts.sel(r) ? " sel" : ""}" data-i="${i}">` +
      cols.map((c) => `<td class="${c.num ? "num" : ""}">${c.f ? c.f(r) : esc(r[c.k])}</td>`).join("") + "</tr>").join("")
      : `<tr><td colspan="${cols.length}"><div class="empty">${esc(opts.empty || "Sin datos")}</div></td></tr>`;
    el.innerHTML = head + "<tbody>" + body + "</tbody>";
    el.querySelectorAll("th.sort").forEach((th) => th.addEventListener("click", () => {
      const k = th.dataset.k, cur = S.sort[key] || {};
      S.sort[key] = { k, d: cur.k === k && cur.d === "asc" ? "desc" : "asc" };
      table(el, cols, rows, opts);
    }));
    if (opts.click) el.querySelectorAll("tbody tr[data-i]").forEach((tr) => tr.addEventListener("click", (ev) => {
      if (ev.target.closest("button")) return; opts.click(data[+tr.dataset.i]); }));
    if (opts.after) opts.after(el, data);
  }

  // ------------------------------------------------------------ navegación
  document.querySelectorAll("nav.side button").forEach((b) => b.addEventListener("click", () => go(b.dataset.view)));
  function go(v) {
    S.view = v;
    document.querySelectorAll("nav.side button").forEach((b) => b.setAttribute("aria-current", b.dataset.view === v ? "page" : "false"));
    document.querySelectorAll("section.view").forEach((s) => s.classList.toggle("active", s.id === "v-" + v));
    if (S.brain) S.brain.setVisible(v === "cerebro");
    refreshView(true);
  }
  $("logout").addEventListener("click", async () => { await api("/api/auth/logout", { method: "POST" }).catch(() => {}); location.href = "/login"; });

  // ------------------------------------------------------------ controles
  document.querySelectorAll("[data-ctl]").forEach((b) => b.addEventListener("click", async () => {
    const a = b.dataset.ctl;
    if (a === "apagar" && !confirm("¿Apagar el sistema? Con el proceso apagado no se gestionan stops ni salidas simuladas.")) return;
    if (a === "preparar_cierre" && !confirm("Preparar cierre: se detienen entradas y se cancelan órdenes de entrada pendientes. ¿Continuar?")) return;
    b.disabled = true;
    try {
      const r = await api("/api/control/" + a, { method: "POST" });
      showMsg("ctl-msg", r.mensaje, true); toast(r.mensaje, true);
    } catch (e) { showMsg("ctl-msg", e.message, false); toast(e.message, false); }
    b.disabled = false;
    await refreshSummary();
  }));
  $("go-risk").addEventListener("click", () => { $("risk-panel").open = true; $("risk-panel").scrollIntoView({ behavior: "smooth" }); });
  $("go-policy").addEventListener("click", () => { $("policy-panel").open = true; $("policy-panel").scrollIntoView({ behavior: "smooth" }); });

  // ------------------------------------------------------------ formularios
  async function loadSettings() {
    S.settings = await api("/api/settings");
    ["riesgo", "politica", "aprendizaje"].forEach((g) => buildForm(g));
  }
  function buildForm(g) {
    const f = $("f-" + g), spec = S.settings.campos, vals = S.settings.valores[g] || {};
    f.innerHTML = S.settings.grupos[g].map((k) => {
      const c = spec[k], v = vals[k];
      if (c.tipo === "bool") return `<label class="chk"><input type="checkbox" name="${k}" ${v ? "checked" : ""}> ${esc(c.descripcion)}</label>`;
      if (c.tipo === "enum") return `<label class="f">${esc(c.descripcion)}<select name="${k}"><option value="">— elegir —</option>` +
        c.opciones.map((o) => `<option ${v === o ? "selected" : ""}>${esc(o)}</option>`).join("") + "</select></label>";
      return `<label class="f">${esc(c.descripcion)}<input type="text" inputmode="decimal" name="${k}" value="${v == null ? "" : esc(v)}" placeholder="${c.tipo === "dec_opt" ? "vacío = sin límite" : "obligatorio"}">` +
        `<span class="d">Rango ${esc(c.min)} – ${esc(c.max)}</span></label>`;
    }).join("");
  }
  function readForm(g) {
    const f = $("f-" + g), spec = S.settings.campos, out = {};
    S.settings.grupos[g].forEach((k) => {
      const el = f.elements[k], c = spec[k];
      if (c.tipo === "bool") out[k] = el.checked;
      else if (c.tipo === "int") out[k] = el.value.trim() === "" ? "" : Number(el.value.trim().replace(",", "."));
      else out[k] = el.value.trim().replace(",", ".");
      if (c.tipo === "dec_opt" && out[k] === "") out[k] = null;
    });
    return out;
  }
  ["riesgo", "politica", "aprendizaje"].forEach((g) => $("save-" + g).addEventListener("click", async (ev) => {
    ev.preventDefault();
    try {
      const r = await api("/api/settings/" + g, { method: "PUT", body: readForm(g) });
      showMsg("m-" + g, "Guardado. " + (r.mensajes || []).join(". "), true);
      await loadSettings(); await refreshSummary();
    } catch (e) { showMsg("m-" + g, e.message, false); }
  }));

  // ------------------------------------------------------------ resumen
  function pill(id, txt, cls) { const p = $(id); p.className = "pill " + cls; p.querySelector("b").textContent = txt; }
  async function refreshSummary() {
    let s;
    try { s = await api("/api/summary"); } catch (e) { pill("p-data", "sin servidor", "err"); return; }
    S.summary = s;
    const e = s.estados;
    pill("p-obs", e.observacion ? "activa" : "detenida", e.observacion ? "on" : "");
    pill("p-ml", e.aprendizaje ? (e.entrenamiento === "entrenamiento_en_curso" ? "entrenando" : "activo") : "detenido", e.aprendizaje ? "on" : "");
    pill("p-trd", TRD[e.operaciones], e.operaciones === "activas" ? "on" : e.operaciones === "inactivas" ? "" : "warn");
    const fr = s.frescura.precio_max_ms;
    pill("p-data", fr == null ? "sin precios" : `máx. ${age(fr)}`, fr == null ? "" : fr > 15000 ? "warn" : "on");
    const c = s.cartera;
    $("top-eq").innerHTML = c.inicializada ? `Patrimonio simulado: <b>${nf(c.patrimonio)}</b> USDT · hoy ${money(c.resultado_diario)}` : "Capital virtual sin configurar";
    $("navfoot").innerHTML = `v${esc(s.version.version)} · ${esc(s.version.commit || "sin commit")}${s.version.cambios_sin_commit ? " (con cambios)" : ""}<br>huella ${esc(s.version.huella_codigo)}` + (s.fixture ? "<br><b class='warn'>MODO FIXTURE</b>" : "");
    // pasos
    const cf = s.configurado;
    step(1, cf.riesgo && s.cuentas_iniciadas, cf.riesgo ? "Parámetros guardados" : "Sin guardar: elige y guarda tus parámetros");
    step(2, e.observacion, e.observacion ? `Activa · ${s.universo.spot.observados + s.universo.futuros.observados} instrumentos observados` : "Detenida");
    step(3, cf.politica, cf.politica ? `Política guardada` + (s.modelo.seleccionado ? ` · modelo ${s.modelo.seleccionado}` : "") : "Sin elegir");
    step(4, e.operaciones === "activas", `${TRD[e.operaciones]} · ${s.posiciones_abiertas} posiciones · ${s.ordenes_pendientes} órdenes pendientes`);
    const en = (a, v) => document.querySelectorAll(`[data-ctl="${a}"]`).forEach((b) => (b.disabled = !v));
    en("observacion_iniciar", !e.observacion); en("observacion_detener", e.observacion && e.operaciones !== "activas");
    en("operaciones_iniciar", e.operaciones === "inactivas" && cf.riesgo && cf.politica && e.observacion);
    en("entradas_pausar", e.operaciones === "activas"); en("entradas_reanudar", ["pausa_entradas", "cierre_preparado"].includes(e.operaciones));
    en("preparar_cierre", e.operaciones !== "cierre_preparado"); en("apagar", e.operaciones !== "activas");
    en("aprendizaje_iniciar", !e.aprendizaje); en("aprendizaje_detener", e.aprendizaje);
    en("entrenar", e.entrenamiento !== "entrenamiento_en_curso"); en("entrenamiento_detener", e.entrenamiento === "entrenamiento_en_curso");
    // conteos de universo
    const u = s.universo;
    $("uni-counts").innerHTML = ["spot", "futuros"].map((m) => `<div class="card tight"><div class="head"><h2>${m === "spot" ? "Spot" : "Futuros perpetuos"}</h2>
      <span class="hint">El universo observado no es el máximo de posiciones simultáneas.</span></div><div class="grid g3">` +
      [["Descubiertos", u[m].descubiertos, "En el catálogo de MEXC"], ["Observados", u[m].observados, "Velas y decisiones cada minuto"],
       ["Operables", u[m].operables, "Observados, con 60+ velas y precio fresco"], ["Descartados", u[m].descartados, "Con motivo explicado"],
       ["Con señal", u[m].con_senal, "Entrada o bloqueo en los últimos 3 min"], ["Cobertura neuronal", u[m].cobertura_neuronal, "Observados dentro del dominio del modelo seleccionado"]]
        .map(([l, v, d]) => `<div class="kpi"><span class="l">${l}</span><span class="v">${v}</span><span class="s">${d}</span></div>`).join("") + "</div></div>").join("");
  }
  function step(n, done, txt) { const el = $("st-" + n); el.className = "step" + (done ? " done" : ""); $("st-" + n + "-t").textContent = txt; }

  // ------------------------------------------------------------ mercado
  ["u-market", "u-state", "u-dec"].forEach((id) => $(id).addEventListener("change", () => loadUniverse()));
  $("u-q").addEventListener("input", () => { clearTimeout(S.uq); S.uq = setTimeout(loadUniverse, 300); });
  async function loadUniverse() {
    const p = new URLSearchParams();
    if ($("u-market").value) p.set("market", $("u-market").value);
    if ($("u-state").value) p.set("state_", $("u-state").value);
    if ($("u-q").value) p.set("q", $("u-q").value);
    const r = await api("/api/universe?" + p);
    let rows = r.filas;
    if ($("u-dec").value === "senal") rows = rows.filter((x) => x.decision && (x.decision.startsWith("entrada") || x.decision === "bloqueada"));
    S.uniRows = rows;
    table($("u-table"), [
      { k: "market", l: "Mercado" }, { k: "symbol", l: "Símbolo", f: (x) => `<b>${esc(x.symbol)}</b>` },
      { k: "state", l: "Estado", f: (x) => `<span class="tag ${x.state === "observado" ? "info" : "stale"}">${esc(x.state)}</span>` },
      { k: "decision", l: "Última decisión", f: (x) => actTag(x.decision) + (x.decision_ts ? ` <span class="muted">${age(Date.now() - x.decision_ts)}</span>` : "") },
      { k: "reason", l: "Motivo / explicación", nosort: true, f: (x) => esc(x.reason || (x.motivos ? x.motivos.join(" · ") : "")) + (x.resultado ? `<br><span class="muted">${esc(x.resultado)}</span>` : "") },
      { k: "spread_bps", l: "Spread pb", num: true, f: (x) => nf(x.spread_bps, 1) },
      { k: "quote_volume_24h", l: "Vol. 24 h", num: true, f: (x) => nf(x.quote_volume_24h, 0) },
      { k: "depth_usd", l: "Prof. ±0,5 %", num: true, f: (x) => nf(x.depth_usd, 0) },
      { k: "velas", l: "Velas en memoria", num: true },
      { k: "edad_ms", l: "Antigüedad", num: true, f: (x) => `<span class="${x.edad_ms > 15000 ? "stale" : ""}">${age(x.edad_ms)}${x.edad_ms > 15000 ? " ⚠" : ""}</span>` },
      { k: "cobertura", l: "Modelo", f: (x) => x.cobertura ? '<span class="tag gain">cubierto</span>' : '<span class="muted">—</span>' },
    ], rows, { click: (x) => openTerm(x.market, x.symbol), empty: "Sin instrumentos con estos filtros (¿la observación está activa?)",
      sel: (x) => S.term && S.term.m === x.market && S.term.s === x.symbol });
  }
  $("t-load").addEventListener("click", () => openTerm($("t-market").value, $("t-symbol").value.trim().toUpperCase()));
  $("t-interval").addEventListener("change", () => S.term && openTerm(S.term.m, S.term.s));
  const candles = new Charts.Candles($("c-candles"), $("c-tip"));
  async function openTerm(m, s) {
    if (!s) return;
    S.term = { m, s }; $("t-market").value = m; $("t-symbol").value = s;
    $("t-title").textContent = `${m} · ${s}`;
    await loadTerm();
  }
  async function loadTerm() {
    if (!S.term) return;
    const { m, s } = S.term;
    let d;
    candles.setStatus("Cargando…");
    try { d = await api(`/api/candles?market=${m}&symbol=${encodeURIComponent(s)}&interval=${$("t-interval").value}&limit=240`); }
    catch (e) { candles.setStatus("Error al cargar velas: " + e.message, true); $("t-side").textContent = e.message; return; }
    candles.set(d);
    $("t-src").textContent = "Fuente: " + d.fuente;
    const decs = await api(`/api/decisions?market=${m}&symbol=${encodeURIComponent(s)}&limit=8&include_wait=true`);
    const p = d.posicion, pr = d.precio || {};
    const priceAge = pr.recv_ts ? Date.now() - pr.recv_ts : null;
    let h = `<dl class="kv"><dt>Compra (bid)</dt><dd>${px(pr.bid)}</dd><dt>Venta (ask)</dt><dd>${px(pr.ask)}</dd>` +
      (pr.mark ? `<dt>Precio justo</dt><dd>${px(pr.mark)}</dd>` : "") + (pr.funding_rate ? `<dt>Funding</dt><dd>${nf(pr.funding_rate * 100, 4)} %</dd>` : "") +
      `<dt>Antigüedad</dt><dd class="${priceAge > 15000 ? "stale" : ""}">${age(priceAge)}${priceAge > 15000 ? " (ATRASADO)" : ""}</dd></dl>`;
    if (p) {
      h += `<h3 class="mt">Posición abierta</h3><dl class="kv"><dt>Lado</dt><dd>${p.side === "long" ? "Larga" : "Corta"} · ${esc(p.qty)} ${m === "futuros" ? "contratos" : ""}</dd>
        <dt>Entrada</dt><dd>${px(p.entry_price)}</dd><dt>Stop</dt><dd class="loss">${px(p.stop_price)}</dd><dt>Objetivo</dt><dd class="gain">${px(p.target_price)}</dd>
        ${p.liq_price ? `<dt>Liq. aprox.</dt><dd class="block">${px(p.liq_price)}</dd>` : ""}<dt>Salida máx.</dt><dd>${t(p.max_hold_until)}</dd>
        ${p.exit_pending ? `<dt>Salida pendiente</dt><dd class="warn">${esc(p.exit_pending)}</dd>` : ""}</dl>
        <div class="btnrow"><button class="btn small danger" id="t-close">Cerrar posición (simulada)</button></div>`;
    }
    h += `<h3>Decisiones recientes (las mismas que ejecuta el motor)</h3>` + (decs.length ? decs.map((x) =>
      `<div class="card tight"><div class="head">${actTag(x.action)}<span class="muted">${t(x.ts)} · ${esc(x.policy)}${x.model_version ? " · " + esc(x.model_version) : ""}</span></div>
       <ul class="reasons">${x.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>${x.outcome ? `<div class="hint">Resultado: ${esc(x.outcome)}</div>` : ""}</div>`).join("")
      : '<div class="empty">Aún no hay decisiones para este instrumento (se evalúa al cerrar cada vela si está observado).</div>');
    $("t-side").innerHTML = h;
    const cb = $("t-close");
    if (cb) cb.addEventListener("click", async () => {
      if (!confirm("¿Cerrar la posición simulada a precio de mercado (IOC contra el libro real)?")) return;
      try { await api(`/api/positions/${p.id}/close`, { method: "POST" }); toast("Cierre enviado al simulador"); } catch (e) { toast(e.message, false); }
      loadTerm();
    });
  }

  // ------------------------------------------------------------ cartera
  const eqChart = new Charts.Line($("c-equity"), $("eq-tip"));
  const eqChartH = new Charts.Line($("c-equity-h"), $("eqh-tip"));
  $("eq-range").addEventListener("change", () => loadEquity(true));
  async function loadPortfolio() {
    const r = await api("/api/portfolio");
    const v = r.valoracion;
    if (!v.inicializada) {
      $("kpis").innerHTML = '<div class="card"><div class="empty">Guarda el capital virtual en Mercado → Parámetros de capital y riesgo.</div></div>';
      $("accounts").innerHTML = ""; table($("pos-table"), [{ k: "x", l: "" }], []); return;
    }
    const k = (l, val, s, cls) => `<div class="card tight kpi"><span class="l">${l}</span><span class="v ${cls || ""}">${val}</span><span class="s">${s || ""}</span></div>`;
    $("kpis").innerHTML = [
      k("Patrimonio", nf(v.patrimonio), `Capital aportado ${nf(v.capital_aportado)} USDT`),
      k("Resultado acumulado", money(v.resultado_acumulado), "Patrimonio − capital aportado"),
      k("Resultado diario (UTC)", money(v.resultado_diario), "Desde el inicio del día UTC"),
      k("Drawdown", nf(v.drawdown_pct) + " %", "Desde el máximo registrado", +v.drawdown_pct > 0 ? "warn" : ""),
      k("Realizado", money(v.resultado_realizado), "Neto de comisiones y funding"),
      k("No realizado", money(v.resultado_no_realizado), v.posiciones_atrasadas ? `<span class="stale">${v.posiciones_atrasadas} posiciones con precio ATRASADO</span>` : "Incluye comisiones de entrada pagadas"),
      k("Comisiones", nf(v.comisiones), "Total pagado (simulado)"),
      k("Funding", money(v.funding), `Exposición total ${nf(v.exposicion_total)} USDT`),
    ].join("");
    $("accounts").innerHTML = `<table><thead><tr><th>Cuenta</th><th class="num">Efectivo</th><th class="num">Reservado</th><th class="num">Posiciones / margen</th><th class="num">Disponible</th></tr></thead><tbody>
      <tr><td>Spot</td><td class="num">${nf(v.spot.efectivo)}</td><td class="num">${nf(v.spot.reservado)}</td><td class="num">${nf(v.spot.valor_posiciones)} valor</td><td class="num">${nf(v.spot.disponible)}</td></tr>
      <tr><td>Futuros</td><td class="num">${nf(v.futuros.efectivo)}</td><td class="num">${nf(v.futuros.reservado)}</td><td class="num">${nf(v.futuros.margen_usado)} margen · ${money(v.futuros.no_realizado)} no real.</td><td class="num">${nf(v.futuros.disponible)}</td></tr></tbody></table>
      <p class="hint">Patrimonio = efectivo spot + reservado + valor spot (al bid) + efectivo futuros + no realizado futuros (precio justo). El margen es parte del efectivo de futuros: no se suma dos veces.
      Exposición por subyacente: ${Object.entries(v.exposicion_subyacente).map(([b, x]) => `${esc(b)} ${nf(x)}`).join(" · ") || "ninguna"}</p>`;
    $("invariants").innerHTML = r.invariantes.length ? `<span class="loss">Diferencias contables: ${r.invariantes.map(esc).join("; ")}</span>` : '<span class="gain">✓ Efectivo y margen coinciden con el libro mayor</span>';
    table($("pos-table"), [
      { k: "market", l: "Mercado" }, { k: "symbol", l: "Símbolo", f: (x) => `<a href="#" data-open="${esc(x.market)}|${esc(x.symbol)}">${esc(x.symbol)}</a>` },
      { k: "side", l: "Lado", f: (x) => x.side === "long" ? '<span class="tag gain">Larga</span>' : '<span class="tag loss">Corta</span>' },
      { k: "qty", l: "Cantidad", num: true }, { k: "entry_price", l: "Entrada", num: true, f: (x) => px(x.entry_price) },
      { k: "mark", l: "Valoración", num: true, f: (x) => `<span class="${x.stale ? "stale" : ""}">${px(x.mark)}${x.stale ? " ⚠ atrasado" : ""}</span>` },
      { k: "stop_price", l: "Stop", num: true, f: (x) => `<span class="loss">${px(x.stop_price)}</span>` },
      { k: "target_price", l: "Objetivo", num: true, f: (x) => `<span class="gain">${px(x.target_price)}</span>` },
      { k: "notional", l: "Nominal", num: true, f: (x) => nf(x.notional) }, { k: "margin", l: "Margen", num: true, f: (x) => x.market === "futuros" ? nf(x.margin) + ` (x${x.leverage})` : "—" },
      { k: "unrealized", l: "No realizado", num: true, f: (x) => money(x.unrealized, 4) + ` <span class="muted">${nf(x.pnl_pct)} %</span>` },
      { k: "fees", l: "Comisiones", num: true, f: (x) => nf(x.fees, 4) }, { k: "funding", l: "Funding", num: true, f: (x) => money(x.funding, 4) },
      { k: "opened_ts", l: "Abierta", f: (x) => t(x.opened_ts) },
      { k: "a", l: "", nosort: true, f: (x) => `<button class="btn small danger" data-close="${x.id}">Cerrar</button>` + (x.exit_pending ? ` <span class="tag warn">salida pendiente</span>` : "") },
    ], v.posiciones, { empty: "Sin posiciones abiertas", after: bindPosButtons });
    table($("pend-table"), [
      { k: "id", l: "Orden", f: (x) => `<span class="mono">${esc(x.id)}</span>` }, { k: "symbol", l: "Símbolo" }, { k: "side", l: "Lado" },
      { k: "type", l: "Tipo" }, { k: "limit_price", l: "Límite", num: true, f: (x) => px(x.limit_price) },
      { k: "qty", l: "Cantidad", num: true }, { k: "filled_qty", l: "Ejecutado", num: true }, { k: "status", l: "Estado", f: (x) => ordTag(x.status) },
      { k: "created_ts", l: "Creada", f: (x) => t(x.created_ts) },
      { k: "a", l: "", nosort: true, f: (x) => `<button class="btn small" data-cancel="${esc(x.id)}">Cancelar</button>` },
    ], r.pendientes, { empty: "Sin órdenes pendientes", after: (el) => el.querySelectorAll("[data-cancel]").forEach((b) => b.addEventListener("click", async () => {
      try { await api(`/api/orders/${encodeURIComponent(b.dataset.cancel)}/cancel`, { method: "POST" }); toast("Orden cancelada"); } catch (e) { toast(e.message, false); }
      loadPortfolio(); })) });
  }
  function bindPosButtons(el) {
    el.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", async () => {
      if (!confirm("¿Cerrar esta posición simulada contra el libro real de MEXC?")) return;
      b.disabled = true;
      try { await api(`/api/positions/${b.dataset.close}/close`, { method: "POST" }); toast("Posición cerrada o en cierre"); } catch (e) { toast(e.message, false); }
      loadPortfolio();
    }));
    el.querySelectorAll("[data-open]").forEach((a) => a.addEventListener("click", (ev) => {
      ev.preventDefault(); const [m, s] = a.dataset.open.split("|"); go("mercado"); openTerm(m, s); }));
  }
  async function loadEquity(force) {
    const h = $("eq-range").value;
    const rows = await api("/api/equity?hours=" + h);
    const base = S.summary && S.summary.cartera.inicializada ? +S.summary.cartera.capital_aportado : null;
    eqChart.opts.base = base;
    eqChart.set(rows.map((r) => ({ t: r.ts, v: +r.equity, stale: r.stale_positions > 0 })));
  }
  $("fill-q").addEventListener("input", () => loadFills());
  async function loadFills() {
    const q = $("fill-q").value.toUpperCase();
    const f = (await api("/api/fills?limit=400")).filter((x) => !q || x.symbol.includes(q));
    table($("fill-table"), [
      { k: "ts", l: "Hora", f: (x) => t(x.ts) }, { k: "symbol", l: "Símbolo" }, { k: "side", l: "Lado" },
      { k: "price", l: "Precio", num: true, f: (x) => px(x.price) }, { k: "qty", l: "Cant.", num: true },
      { k: "notional", l: "Nominal", num: true, f: (x) => nf(x.notional) }, { k: "fee", l: "Comisión", num: true, f: (x) => nf(x.fee, 5) },
      { k: "liquidity", l: "Liquidez" }, { k: "origin", l: "Origen", f: (x) => x.origin === "reconstruido" ? '<span class="tag warn">reconstruida</span>' : '<span class="tag info">en vivo</span>' },
    ], f, { empty: "Sin ejecuciones todavía" });
    const l = await api("/api/ledger?limit=300");
    table($("ledger-table"), [
      { k: "ts", l: "Hora", f: (x) => t(x.ts) }, { k: "account", l: "Cuenta" }, { k: "kind", l: "Tipo" },
      { k: "amount", l: "Importe", num: true, f: (x) => money(x.amount, 4) }, { k: "cash_after", l: "Efectivo después", num: true, f: (x) => nf(x.cash_after, 4) },
      { k: "note", l: "Detalle" },
    ], l, { empty: "Sin movimientos" });
  }

  // ------------------------------------------------------------ modelo
  async function loadModels() {
    const r = await api("/api/models");
    S.models = r;
    const ds = r.datos;
    $("ml-state").innerHTML = `<dl class="kv"><dt>Estado</dt><dd><span class="tag ${r.estado === "entrenamiento_en_curso" ? "warn" : r.estado === "datos_insuficientes" ? "stale" : "info"}">${esc(MLS[r.estado] || r.estado)}</span></dd>
      <dt>Velas de 1 min</dt><dd>${nf(ds.velas_1m, 0)}</dd><dt>Muestras estimadas</dt><dd>${nf(ds.muestras_estimadas, 0)} / mínimo ${nf(ds.minimo, 0)}</dd>
      ${r.progreso ? `<dt>Progreso</dt><dd>${esc(r.progreso)}</dd>` : ""}</dl>
      <div class="bar"><span id="ml-bar"></span></div>`;
    $("ml-bar").style.width = Math.min(100, 100 * ds.muestras_estimadas / (ds.minimo * 1.3)) + "%";
    const tr = r.seguimiento || {};
    $("ml-selected").innerHTML = r.seleccionado ? `<dl class="kv"><dt>Seleccionado</dt><dd>${esc(r.seleccionado)}</dd>
      <dt>Pronósticos resueltos</dt><dd>${nf(tr.resueltos, 0)} (pendientes ${nf(tr.pendientes, 0)})</dd>
      <dt>Log-loss en vivo</dt><dd>${nf(tr.logloss, 4)}</dd><dt>Brier en vivo</dt><dd>${nf(tr.brier, 4)}</dd>
      <dt>P media vs frecuencia real</dt><dd>${nf(tr.p_media, 3)} vs ${nf(tr.frecuencia_subida, 3)}</dd></dl>
      <div class="btnrow"><button class="btn small" id="ml-unsel">Dejar sin modelo (solo reglas)</button></div>`
      : '<div class="empty">Ningún modelo seleccionado. Las decisiones usan la política de reglas.</div>';
    const un = $("ml-unsel");
    if (un) un.addEventListener("click", () => modelAction(r.seleccionado, "deseleccionar"));
    table($("models-table"), [
      { k: "version", l: "Versión", f: (x) => `<span class="mono">${esc(x.version)}</span>` },
      { k: "status", l: "Estado", f: (x) => `<span class="tag ${MST[x.status] || ""}">${esc(x.status)}</span>` },
      { k: "kind", l: "Tipo" }, { k: "created_ts", l: "Creado", f: (x) => t(x.created_ts) },
      { k: "n_cobertura", l: "Cobertura", num: true, f: (x) => `${x.n_cobertura} instr.` },
      { k: "exp", l: "Exp. neta prueba", num: true, sv: (x) => mtest(x).expectativa_neta, f: (x) => { const m = mtest(x); return m.expectativa_neta == null ? "—" : money(m.expectativa_neta * 100, 4) + " %"; } },
      { k: "ops", l: "Operaciones", num: true, sv: (x) => mtest(x).operaciones, f: (x) => nf(mtest(x).operaciones, 0) },
      { k: "reason", l: "Motivo", f: (x) => esc(x.reason || "") },
      { k: "a", l: "", nosort: true, f: (x) => (x.status === "candidato" || x.status === "retirado" ? `<button class="btn small" data-mact="publicar" data-v="${esc(x.version)}">Publicar</button> ` : "") +
        (x.status === "publicado" ? `<button class="btn small primary" data-mact="seleccionar" data-v="${esc(x.version)}">Seleccionar</button> <button class="btn small" data-mact="retirar" data-v="${esc(x.version)}">Retirar</button>` : "") },
    ], r.modelos, { click: showModel, empty: "Aún no hay modelos. Se requieren datos suficientes y un entrenamiento.",
      after: (el) => el.querySelectorAll("[data-mact]").forEach((b) => b.addEventListener("click", () => modelAction(b.dataset.v, b.dataset.mact))) });
    table($("runs-table"), [
      { k: "id", l: "Ejecución", f: (x) => `<span class="mono">${esc(x.id)}</span>` }, { k: "trigger", l: "Origen" },
      { k: "status", l: "Estado" }, { k: "started_ts", l: "Inicio", f: (x) => t(x.started_ts) }, { k: "ended_ts", l: "Fin", f: (x) => t(x.ended_ts) },
      { k: "message", l: "Mensaje" },
    ], r.entrenamientos, { empty: "Sin entrenamientos" });
  }
  function mtest(x) { try { return x.metrics.modelos[x.kind].prueba || {}; } catch (e) { return {}; } }
  async function modelAction(v, a) {
    try { await api(`/api/models/${encodeURIComponent(v)}/${a}`, { method: "POST" }); toast("Acción aplicada: " + a); } catch (e) { toast(e.message, false); }
    loadModels(); refreshSummary();
  }
  function showModel(x) {
    const m = x.metrics || {}, sp = x.spec || {};
    const row = (n, d) => { const p = d.prueba || {}; return `<tr><td>${esc(n)}</td><td class="num">${nf(p.logloss, 4)}</td><td class="num">${nf(p.brier, 4)}</td><td class="num">${nf(p.auc, 3)}</td>
      <td class="num">${nf(p.ece, 4)}</td><td class="num">${nf(p.operaciones, 0)}</td><td class="num">${p.expectativa_neta == null ? "—" : money(p.expectativa_neta * 100, 4) + " %"}</td>
      <td class="num">${p.ic95 ? nf(p.ic95[0] * 100, 4) + " / " + nf(p.ic95[1] * 100, 4) : "—"}</td><td class="num">${nf(p.max_drawdown_suma * 100, 2)} %</td><td class="num">${nf(p.rotacion_por_dia, 1)}</td>
      <td class="num">${(p.estabilidad_bloques || []).map((b) => b == null ? "—" : nf(b * 100, 3)).join(" / ")}</td><td class="num">${nf(d.umbral, 2)}</td></tr>`; };
    const rr = m.referencia_reglas || {};
    $("model-detail").innerHTML = `<p class="hint">Objetivo: ${esc(sp.objetivo)} · horizonte ${esc(sp.horizonte_min)} min · costos: ${esc(sp.costos)} ·
      separación cronológica con purga de ${esc(sp.separacion && sp.separacion.purga_min)} min
      (entrenamiento hasta ${t(sp.separacion && sp.separacion.entrenamiento_hasta)}, validación hasta ${t(sp.separacion && sp.separacion.validacion_hasta)}).
      Muestras: ${nf((m.muestras || {}).total, 0)} en total · entrenamiento ${nf((m.muestras || {}).entrenamiento, 0)} · validación ${nf((m.muestras || {}).validacion, 0)} ·
      prueba ${nf((m.muestras || {}).prueba, 0)} · ${nf((m.muestras || {}).instrumentos, 0)} instrumentos. «Operaciones» y «Ops/día» son señales potenciales sobre muestras, no ejecuciones del simulador.</p>
      <div class="tablewrap short"><table><thead><tr><th>Modelo (prueba fuera de muestra)</th><th class="num">Log-loss</th><th class="num">Brier</th><th class="num">AUC</th><th class="num">ECE</th>
      <th class="num">Operaciones</th><th class="num">Exp. neta</th><th class="num">IC 95 %</th><th class="num">Drawdown</th><th class="num">Ops/día</th><th class="num">Estabilidad (3 bloques)</th><th class="num">Umbral</th></tr></thead><tbody>
      ${Object.entries(m.modelos || {}).map(([n, d]) => row(n + (n === x.kind ? " (candidato)" : ""), d)).join("")}
      <tr><td>Referencia a priori</td><td class="num">${nf((m.referencia_apriori || {}).logloss, 4)}</td><td class="num">${nf((m.referencia_apriori || {}).brier, 4)}</td><td colspan="9" class="muted">Probabilidad constante del entrenamiento</td></tr>
      <tr><td>Política de reglas (reconstruida)</td><td colspan="4" class="muted">${esc(rr.nota || "")}</td><td class="num">${nf(rr.operaciones, 0)}</td>
      <td class="num">${rr.expectativa_neta == null ? "—" : money(rr.expectativa_neta * 100, 4) + " %"}</td><td class="num">${rr.ic95 ? nf(rr.ic95[0] * 100, 4) + " / " + nf(rr.ic95[1] * 100, 4) : "—"}</td><td colspan="4"></td></tr>
      </tbody></table></div>
      <h3>Controles de aceptación</h3><ul class="reasons">${Object.entries(m.controles || {}).map(([k, v]) => `<li class="${v ? "gain" : "loss"}">${v ? "✓" : "✗"} ${esc(k.replace(/_/g, " "))}</li>`).join("")}</ul>
      <p class="hint">Cobertura (${x.n_cobertura} instrumentos): ${(x.coverage || []).slice(0, 60).map((c) => esc(c[0] + ":" + c[1])).join(", ")}${x.n_cobertura > 60 ? "…" : ""}.
      Fuera de esta lista el modelo no se aplica. Huella SHA-256: <span class="mono">${esc((x.artifact_sha256 || "").slice(0, 16))}…</span></p>`;
  }

  // ------------------------------------------------------------ cerebro
  async function loadBrain() {
    if (!S.brain) {
      S.brain = new Brain($("c-brain"), $("b-tip"), $("b-ovl"));
      $("b-rot").checked = S.brain.auto;
      $("b-rot").addEventListener("change", (e) => S.brain.setAuto(e.target.checked));
      $("b-zoom").addEventListener("input", (e) => S.brain.setZoom(+e.target.value));
      ["b-version", "b-inst"].forEach((id) => $(id).addEventListener("change", () => fetchBrain()));
      $("b-reload").addEventListener("click", () => fetchBrain());
    }
    const r = S.models || await api("/api/models");
    const cur = $("b-version").value;
    $("b-version").innerHTML = r.modelos.length ? r.modelos.map((m) => `<option value="${esc(m.version)}">${esc(m.version)} · ${esc(m.status)}</option>`).join("")
      : '<option value="">Sin modelos</option>';
    if (cur) $("b-version").value = cur; else if (r.seleccionado) $("b-version").value = r.seleccionado;
    const ci = $("b-inst").value;
    const v = r.modelos.find((m) => m.version === $("b-version").value);
    $("b-inst").innerHTML = '<option value="">Sin activaciones (solo pesos)</option>' + ((v && v.coverage) || []).map((c) => `<option value="${esc(c[0])}|${esc(c[1])}">${esc(c[0])} · ${esc(c[1])}</option>`).join("");
    if (ci) $("b-inst").value = ci;
    S.brain.setVisible(true);
    await fetchBrain();
  }
  async function fetchBrain() {
    const p = new URLSearchParams();
    if ($("b-version").value) p.set("version", $("b-version").value);
    if ($("b-inst").value) { const [m, s] = $("b-inst").value.split("|"); p.set("market", m); p.set("symbol", s); }
    const net = await api("/api/brain?" + p);
    S.brain.setNetwork(net);
    S.brain.kick();
    table($("b-preds"), [
      { k: "candle_ts", l: "Vela", f: (x) => t(x.candle_ts) }, { k: "market", l: "Mercado" }, { k: "symbol", l: "Símbolo" },
      { k: "prob_up", l: "P(sube)", num: true, f: (x) => nf(x.prob_up, 3) },
      { k: "label", l: "Resultado", f: (x) => x.label == null ? '<span class="muted">pendiente</span>' : x.label ? '<span class="gain">subió</span>' : '<span class="loss">no subió</span>' },
    ], net.pronosticos || [], { empty: "Sin pronósticos registrados (activa el aprendizaje con un modelo seleccionado)" });
  }

  // ------------------------------------------------------------ históricos
  $("h-q").addEventListener("input", () => loadHistory());
  $("h-res").addEventListener("change", () => loadHistory());
  async function loadHistory() {
    const r = await api("/api/history");
    const q = $("h-q").value.toUpperCase(), res = $("h-res").value;
    const closed = r.cerradas.filter((x) => (!q || x.symbol.includes(q)) && (!res || (res === "g" ? +x.realized_pnl > 0 : +x.realized_pnl <= 0)));
    const tot = r.cerradas.reduce((a, x) => a + +x.realized_pnl, 0);
    const s = r.estadisticas || {};
    $("h-stats").innerHTML = [["Operaciones cerradas", nf(s.n, 0)], ["Ganadoras", s.n ? `${nf(s.g, 0)} (${nf(100 * s.g / s.n, 1)} %)` : "—"],
      ["Resultado realizado (500 últimas)", money(tot)]].map(([l, v]) => `<div class="card tight kpi"><span class="l">${l}</span><span class="v">${v}</span></div>`).join("");
    table($("h-closed"), [
      { k: "closed_ts", l: "Cierre", f: (x) => t(x.closed_ts) }, { k: "market", l: "Mercado" }, { k: "symbol", l: "Símbolo" },
      { k: "side", l: "Lado" }, { k: "entry_price", l: "Entrada", num: true, f: (x) => px(x.entry_price) }, { k: "exit_price", l: "Salida", num: true, f: (x) => px(x.exit_price) },
      { k: "qty_initial", l: "Cantidad", num: true }, { k: "exit_reason", l: "Motivo de salida" },
      { k: "fees", l: "Comisiones", num: true, f: (x) => nf(x.fees, 4) }, { k: "funding", l: "Funding", num: true, f: (x) => money(x.funding, 4) },
      { k: "realized_pnl", l: "Resultado neto", num: true, f: (x) => money(x.realized_pnl, 4) },
      { k: "dur", l: "Duración", num: true, sv: (x) => x.closed_ts - x.opened_ts, f: (x) => age(x.closed_ts - x.opened_ts) },
    ], closed, { empty: "Sin operaciones cerradas" });
    table($("h-sessions"), [
      { k: "id", l: "#" }, { k: "started_ts", l: "Inicio", f: (x) => t(x.started_ts) }, { k: "ended_ts", l: "Fin", f: (x) => t(x.ended_ts) },
      { k: "end_kind", l: "Cierre", f: (x) => x.end_kind ? `<span class="tag ${x.end_kind === "ordenado" ? "gain" : "warn"}">${esc(x.end_kind)}</span>` : '<span class="tag info">en curso</span>' },
      { k: "version", l: "Versión", f: (x) => esc(x.version + " · " + (x.code_hash || "")) },
      { k: "gap_from_ts", l: "Hueco previo", f: (x) => x.gap_from_ts ? age(x.started_ts - x.gap_from_ts) : "—" },
    ], r.sesiones);
    $("h-data").innerHTML = `<dl class="kv">${Object.entries(r.datos).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${nf(v, 0)} filas</dd>`).join("")}
      <dt>Velas</dt><dd>${r.velas && r.velas.a ? `${t(r.velas.a)} → ${t(r.velas.b)} · ${r.velas.n} instrumentos` : "—"}</dd></dl>`;
    const eq = await api("/api/equity?hours=720");
    eqChartH.opts.base = S.summary && S.summary.cartera.inicializada ? +S.summary.cartera.capital_aportado : null;
    eqChartH.set(eq.map((x) => ({ t: x.ts, v: +x.equity, stale: x.stale_positions > 0 })));
  }

  // ------------------------------------------------------------ actividad
  $("d-action").addEventListener("change", () => loadActivity());
  $("d-q").addEventListener("input", () => { clearTimeout(S.dq); S.dq = setTimeout(loadActivity, 300); });
  $("o-q").addEventListener("input", () => { clearTimeout(S.oq); S.oq = setTimeout(loadActivity, 300); });
  $("a-level").addEventListener("change", () => loadActivity());
  async function loadActivity() {
    const p = new URLSearchParams({ limit: 300 });
    if ($("d-action").value) p.set("action", $("d-action").value);
    if ($("d-q").value) p.set("symbol", $("d-q").value.toUpperCase());
    const d = await api("/api/decisions?" + p);
    table($("d-table"), [
      { k: "ts", l: "Hora", f: (x) => t(x.ts) }, { k: "market", l: "Mercado" }, { k: "symbol", l: "Símbolo" },
      { k: "action", l: "Decisión", f: (x) => actTag(x.action) }, { k: "policy", l: "Política / modelo", f: (x) => esc(x.policy) + (x.model_version ? `<br><span class="muted">${esc(x.model_version)}</span>` : "") },
      { k: "reasons", l: "Motivos", nosort: true, f: (x) => x.reasons.map(esc).join("<br>") },
      { k: "inputs", l: "Datos usados", nosort: true, f: (x) => { const i = x.inputs || {}, ind = i.indicadores || {};
        return `<span class="mono muted">bid ${esc(i.bid)} ask ${esc(i.ask)} · spread ${nf(i.spread_bps, 1)} pb${ind.ema_r ? ` · EMA9 ${px(ind.ema_r)} EMA21 ${px(ind.ema_l)} · ret15 ${nf(ind.ret15 * 100, 3)} %` : ""}${i.prob_sube != null ? ` · P ${nf(i.prob_sube, 3)}` : ""}</span>`; } },
      { k: "outcome", l: "Resultado", f: (x) => esc(x.outcome || "") + (x.order_id ? `<br><span class="mono muted">${esc(x.order_id)}</span>` : "") },
    ], d, { empty: "Sin decisiones con este filtro" });
    const q = $("o-q").value;
    const o = await api("/api/orders?limit=300" + (q ? "&q=" + encodeURIComponent(q) : ""));
    table($("o-table"), [
      { k: "created_ts", l: "Hora", f: (x) => t(x.created_ts) }, { k: "symbol", l: "Símbolo" }, { k: "intent", l: "Intención" },
      { k: "side", l: "Lado" }, { k: "type", l: "Tipo" }, { k: "qty", l: "Cant.", num: true }, { k: "filled_qty", l: "Ejec.", num: true },
      { k: "avg_price", l: "Precio medio", num: true, f: (x) => px(x.avg_price) }, { k: "status", l: "Estado", f: (x) => ordTag(x.status) },
      { k: "reason", l: "Motivo" },
    ], o, { click: async (x) => {
      const r = await api("/api/orders/" + encodeURIComponent(x.id));
      $("o-detail").innerHTML = `<b class="mono">${esc(x.id)}</b><ul class="reasons">${r.eventos.map((e) => `<li>${t(e.ts)} · ${ordTag(e.status)} ${esc(e.detail || "")}</li>`).join("")}</ul>` +
        (r.ejecuciones.length ? `<p class="hint">Evidencia del libro (primera ejecución): <span class="mono">${esc((r.ejecuciones[0].evidence || "").slice(0, 400))}</span></p>` : "");
    }, empty: "Sin órdenes" });
    const a = await api("/api/activity?limit=300" + ($("a-level").value ? "&level=" + $("a-level").value : ""));
    table($("a-table"), [
      { k: "ts", l: "Hora", f: (x) => t(x.ts) }, { k: "kind", l: "Tipo" },
      { k: "level", l: "Nivel", f: (x) => `<span class="tag ${x.level === "error" ? "loss" : x.level === "warn" ? "warn" : "info"}">${esc(x.level)}</span>` },
      { k: "message", l: "Mensaje" },
    ], a, { empty: "Sin eventos" });
    const cfg = S.settings ? S.settings.historial : [];
    table($("cfg-table"), [
      { k: "ts", l: "Hora", f: (x) => t(x.ts) }, { k: "key", l: "Grupo" }, { k: "actor", l: "Origen" },
      { k: "new_value", l: "Nuevo valor", nosort: true, f: (x) => `<span class="mono muted">${esc(x.new_value)}</span>` },
    ], cfg, { empty: "Sin cambios registrados" });
  }

  // ------------------------------------------------------------ estado
  async function loadStatus() {
    const s = await api("/api/status");
    const r = s.recursos, mx = s.mexc;
    const card = (h, body) => `<div class="card"><h2>${h}</h2>${body}</div>`;
    $("s-top").innerHTML = card("Conexiones con MEXC", `<dl class="kv">
        <dt>Spot (REST)</dt><dd>último OK ${age(mx.ultimo_ok.spot ? Date.now() - mx.ultimo_ok.spot : null)} · ${mx.consultas.spot} consultas · ${mx.errores.spot} errores</dd>
        <dt>Futuros (REST)</dt><dd>último OK ${age(mx.ultimo_ok.futuros ? Date.now() - mx.ultimo_ok.futuros : null)} · ${mx.consultas.futuros} consultas · ${mx.errores.futuros} errores</dd>
        <dt>WebSocket futuros</dt><dd class="${s.ws_futuros.conectado ? "gain" : "warn"}">${s.ws_futuros.conectado ? "conectado" : "desconectado"} · ${s.ws_futuros.reconexiones} reconexiones · último mensaje ${age(s.ws_futuros.ultimo_mensaje ? Date.now() - s.ws_futuros.ultimo_mensaje : null)}</dd>
        <dt>Desfase de reloj</dt><dd>spot ${esc(mx.desfase_reloj_ms.spot)} ms · futuros ${esc(mx.desfase_reloj_ms.futuros)} ms (positivo = MEXC adelantado; se compensa)</dd></dl>`) +
      card("Proceso y almacenamiento", `<dl class="kv"><dt>Versión cargada</dt><dd>${esc(s.version.version)} · commit ${esc(s.version.commit || "—")}${s.version.cambios_sin_commit ? " (con cambios sin commit)" : ""} · huella ${esc(s.version.huella_codigo)}</dd>
        <dt>Proceso</dt><dd>PID ${s.pid} · Python ${esc(s.python)} · desde ${t(s.inicio)}</dd>
        <dt>Memoria / CPU</dt><dd>${nf(r.memoria_mb, 0)} MB · ${nf(r.cpu_pct, 0)} % · ${r.hilos} hilos</dd>
        <dt>Base de datos</dt><dd>${nf(r.bd_mb, 1)} MB · modelos ${nf(r.modelos_mb, 2)} MB · disco libre ${nf(r.disco_libre_gb, 1)} GB</dd>
        <dt>Carpeta de datos</dt><dd>${esc(s.carpeta_datos)}</dd><dt>Respaldos</dt><dd>${esc(r.respaldos.join(", ") || "aún ninguno")}</dd></dl>`) +
      card("Contabilidad", s.invariantes_contables.length ? `<p class="loss">${s.invariantes_contables.map(esc).join("<br>")}</p>` : '<p class="gain">✓ Efectivo, reservas y margen coinciden con el libro mayor.</p>' +
        '<p class="hint">Recuerda: con el proceso apagado no se gestionan stops, objetivos ni salidas. Las órdenes límite en reposo y el funding sí se reconstruyen al reabrir (marcados como reconstruidos); los stops no.</p>');
    table($("s-tasks"), [
      { k: "n", l: "Tarea" }, { k: "intervalo_s", l: "Cada", num: true, f: (x) => x.intervalo_s + " s" },
      { k: "ultimo_ok", l: "Último OK", f: (x) => age(x.ultimo_ok ? Date.now() - x.ultimo_ok : null) },
      { k: "errores", l: "Errores", num: true, f: (x) => x.errores ? `<span class="loss">${x.errores}</span>` : "0" },
      { k: "ultimo_error", l: "Último error", f: (x) => esc(x.ultimo_error || "") },
    ], Object.entries(s.tareas).map(([n, v]) => ({ n, ...v })), { empty: "Motor sin tareas (modo fixture)" });
    $("s-quality").innerHTML = s.calidad_1h.length ? `<div class="btnrow">${s.calidad_1h.map((q) => `<span class="tag warn">${esc(q.kind)}: ${q.n}</span>`).join("")}</div>` : '<p class="gain">Sin incidencias en la última hora.</p>';
    table($("s-qrecent"), [{ k: "ts", l: "Hora", f: (x) => t(x.ts) }, { k: "kind", l: "Tipo" }, { k: "symbol", l: "Instrumento", f: (x) => esc((x.market || "") + " " + (x.symbol || "")) }, { k: "detail", l: "Detalle" }], s.calidad_recientes, { empty: "Sin incidencias" });
    $("s-recovery").innerHTML = `<table><thead><tr><th>Sesión</th><th>Inicio</th><th>Fin</th><th>Cierre</th><th>Hueco previo</th></tr></thead><tbody>${s.sesiones.map((x) =>
      `<tr><td>${x.id}</td><td>${t(x.started_ts)}</td><td>${t(x.ended_ts)}</td><td>${esc(x.end_kind || "en curso")}</td><td>${x.gap_from_ts ? age(x.started_ts - x.gap_from_ts) : "—"}</td></tr>`).join("")}</tbody></table>`;
    table($("s-ievents"), [{ k: "ts", l: "Hora", f: (x) => t(x.ts) }, { k: "market", l: "Mercado" }, { k: "symbol", l: "Símbolo" }, { k: "event", l: "Evento" }, { k: "detail", l: "Detalle" }], s.instrumentos_eventos, { empty: "Sin cambios detectados" });
  }

  // ------------------------------------------------------------ ciclo
  const VIEWS = { mercado: [[loadUniverse, 10000], [loadTerm, 15000]], cartera: [[loadPortfolio, 5000], [loadEquity, 30000], [loadFills, 15000]],
    modelo: [[loadModels, 10000]], cerebro: [[loadBrain, 60000]], historicos: [[loadHistory, 30000]], actividad: [[loadActivity, 10000]], estado: [[loadStatus, 5000]] };
  const lastRun = {};
  async function refreshView(force) {
    if (document.hidden) return;
    for (const [fn, every] of VIEWS[S.view] || []) {
      const k = S.view + fn.name;
      if (force || !lastRun[k] || Date.now() - lastRun[k] >= every) {
        lastRun[k] = Date.now();
        try { await fn(); } catch (e) { console.warn(e); }
      }
    }
  }
  async function errBadge() {
    try { const a = await api("/api/activity?level=error&limit=50");
      const n = a.filter((x) => Date.now() - x.ts < 3600000).length; const b = $("err-badge"); b.hidden = !n; b.textContent = n; } catch (e) {}
  }
  async function tick() { await refreshSummary(); await refreshView(false); }
  (async function init() {
    try {
      const yo = await api("/api/auth/yo");
      if (yo.rol === "lector") { document.body.classList.add("solo-lectura"); $("ro-badge").hidden = false; }
    } catch (e) {}
    await loadSettings();
    await refreshSummary();
    await refreshView(true);
    errBadge();
    setInterval(tick, 3000);
    setInterval(errBadge, 30000);
    document.addEventListener("visibilitychange", () => !document.hidden && tick());
  })();
})();
