document.getElementById("f").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const m = document.getElementById("m");
  m.className = "msg err";
  try {
    const r = await fetch("/api/auth/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: document.getElementById("tok").value }),
    });
    if (!r.ok) {
      const j = await r.json().catch(() => ({}));
      m.textContent = j.detail || "No se pudo iniciar sesión";
      m.classList.add("show");
      return;
    }
    location.href = "/";
  } catch (e) {
    m.textContent = "Sin conexión con el servidor local";
    m.classList.add("show");
  }
});
