"use strict";
// Panel de administracion. Solo se sirve desde la red permitida (ver proxy).

const API = "/api";
let token = localStorage.getItem("token");
let adminToken = sessionStorage.getItem("admin_token");
let status = null;
const view = document.getElementById("view");
const state = { q: "", filter: "all", page: 1, selected: null };

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fdate(v) {
  if (!v) return "\u2014";
  const d = new Date(v);
  return d.toLocaleDateString("es-AR") + " " + d.toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit" });
}
function toast(msg, err) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = "toast" + (err ? " error" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), 3500);
}

class ApiError extends Error {
  constructor(msg, code, sessionExpired) { super(msg); this.code = code; this.sessionExpired = sessionExpired; }
}

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers["Authorization"] = "Bearer " + token;
  if (adminToken) headers["X-Admin-Token"] = adminToken;
  const res = await fetch(API + path, {
    method: opts.method || "GET", headers,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = typeof data.detail === "string" ? data.detail : "Error " + res.status;
    throw new ApiError(msg, res.status, res.headers.get("X-Admin-Session") === "expired");
  }
  return data;
}

async function guard(fn) {
  try {
    return await fn();
  } catch (e) {
    if (e.sessionExpired) {
      adminToken = null;
      sessionStorage.removeItem("admin_token");
      toast(e.message, true);
      await start();
      return;
    }
    if (e.code === 401) { logout(); return; }
    if (e.code === 404 && !status) { notAvailable(); return; }
    toast(e.message, true);
    throw e;
  }
}

function logout() {
  token = null; adminToken = null; status = null;
  localStorage.removeItem("token");
  sessionStorage.removeItem("admin_token");
  start();
}

function setAdminToken(r) {
  adminToken = r.token;
  sessionStorage.setItem("admin_token", r.token);
}

// ---------- entrada ----------

function notAvailable() {
  document.getElementById("adminNav").classList.add("hidden");
  document.getElementById("adminWho").innerHTML = "";
  view.innerHTML = `<div class="auth card"><h1>404</h1><p class="sub" style="text-align:center">No encontrado.</p></div>`;
}

function loginForm() {
  view.innerHTML = `
    <div class="auth card">
      <h1>Administraci\u00f3n</h1>
      <form id="f">
        <label>Usuario <input name="username" required autocomplete="username" autocapitalize="none"></label>
        <label>Contrase\u00f1a <input name="password" type="password" required autocomplete="current-password"></label>
        <button type="submit">Entrar</button>
      </form>
    </div>`;
  document.getElementById("f").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    try {
      const r = await api("/auth/login", { method: "POST", body: { username: f.username.value.trim().toLowerCase(), password: f.password.value } });
      token = r.access_token;
      localStorage.setItem("token", token);
      start();
    } catch (e) { toast(e.message, true); }
  });
}

function codeForm(title, intro, onCode, extra) {
  view.innerHTML = `
    <div class="auth card">
      <h1>${title}</h1>
      ${intro}
      <form id="f">
        <label>C\u00f3digo de 6 d\u00edgitos
          <input name="code" class="code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" required autocomplete="one-time-code" autofocus>
        </label>
        <button type="submit">Continuar</button>
      </form>
      ${extra || ""}
    </div>`;
  document.getElementById("f").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      setAdminToken(await onCode(ev.target.code.value.trim()));
      await showTab(location.hash.slice(1) || "resumen");
    } catch (e) {
      toast(e.message, true);
      ev.target.code.value = "";
    }
  });
}

async function start() {
  document.getElementById("adminNav").classList.add("hidden");
  if (!token) { document.getElementById("adminWho").innerHTML = ""; loginForm(); return; }
  try {
    status = await api("/admin/status");
  } catch (e) {
    status = null;
    if (e.code === 401) { token = null; localStorage.removeItem("token"); loginForm(); return; }
    notAvailable();
    return;
  }
  document.getElementById("adminWho").innerHTML = `@${esc(status.username)} <button class="secondary" id="out">Salir</button>`;
  document.getElementById("out").addEventListener("click", () => {
    adminToken = null; sessionStorage.removeItem("admin_token"); location.href = "/";
  });
  if (!status.totp_enabled) {
    const s = await guard(() => api("/admin/2fa/setup", { method: "POST" }));
    if (!s) return;
    codeForm("Configur\u00e1 el segundo factor",
      `<p class="sub">Escane\u00e1 este QR con Google Authenticator, Microsoft Authenticator o similar,
        y escrib\u00ed el c\u00f3digo que te muestra.</p>
       <img class="qr" src="${s.qr}" alt="QR para el autenticador" width="220" height="220">
       <p class="meta" style="text-align:center">Si no pod\u00e9s escanearlo, carg\u00e1 esta clave a mano:<br><span class="secret">${esc(s.secret)}</span></p>`,
      code => api("/admin/2fa/enable", { method: "POST", body: { code } }));
    return;
  }
  if (!adminToken) {
    codeForm("C\u00f3digo de seguridad",
      `<p class="sub">Abr\u00ed tu app autenticadora y escrib\u00ed el c\u00f3digo de Concedido.
        La sesi\u00f3n de admin dura ${status.session_minutes} minutos.</p>`,
      code => api("/admin/session", { method: "POST", body: { code } }),
      `<p class="meta" style="margin-top:14px">\u00bfPerdiste el autenticador? En el servidor:<br>
       <code>docker compose exec backend python -m app.cli reset-2fa ${esc(status.username)}</code></p>`);
    return;
  }
  await showTab(location.hash.slice(1) || "resumen");
}

// ---------- pestanias ----------

async function showTab(tab) {
  if (!["resumen", "usuarios", "registro"].includes(tab)) tab = "resumen";
  document.getElementById("adminNav").classList.remove("hidden");
  document.querySelectorAll("#adminNav a").forEach(a => a.classList.toggle("active", a.dataset.tab === tab));
  if (location.hash.slice(1) !== tab) history.replaceState(null, "", "#" + tab);
  if (tab === "resumen") await guard(renderStats);
  else if (tab === "usuarios") await guard(renderUsers);
  else await guard(renderLog);
}

window.addEventListener("hashchange", () => { if (adminToken && status) showTab(location.hash.slice(1)); });

function stat(n, label, sub) {
  return `<div class="stat"><div class="n">${n}</div><div class="l">${label}</div>${sub ? `<div class="s">${sub}</div>` : ""}</div>`;
}

async function renderStats() {
  const s = await api("/admin/stats");
  const u = s.users;
  const pct = u.total ? Math.round(u.verified * 100 / u.total) : 0;
  // ultimos 30 dias, con los dias sin altas en cero
  const byDay = Object.fromEntries(s.signups_by_day.map(d => [d.day, d.count]));
  const days = [];
  for (let i = 29; i >= 0; i--) {
    const d = new Date(Date.now() - i * 86400000);
    const key = d.toISOString().slice(0, 10);
    days.push({ key, label: d.toLocaleDateString("es-AR", { day: "2-digit", month: "2-digit" }), n: byDay[key] || 0 });
  }
  const max = Math.max(1, ...days.map(d => d.n));
  view.innerHTML = `
    <h1>Resumen</h1>
    <div class="stats">
      ${stat(u.total, "usuarios", `${u.last_7_days} en 7 d\u00edas \u00b7 ${u.last_30_days} en 30`)}
      ${stat(u.active_30_days, "entraron en 30 d\u00edas")}
      ${stat(pct + "%", "mail confirmado", `${u.verified} de ${u.total}`)}
      ${stat(u.suspended, "suspendidos")}
      ${stat(`${u.public} / ${u.registered} / ${u.private}`, "p\u00fablica / registrados / privada")}
      ${stat(u.managed_lists, "listas para otra persona", "incluidas en usuarios")}
    </div>
    <div class="stats">
      ${stat(s.wishes.active, "deseos en listas", `${s.wishes.archived} archivados \u00b7 ${s.wishes.received} recibidos`)}
      ${stat(s.wishes.photos, "fotos")}
      ${stat(s.reservations.active, "reservas activas", `${s.reservations.gifted} compradas`)}
      ${stat(s.groups.total, "grupos de amigo invisible", `${s.groups.drawn} sorteados`)}
    </div>
    <div class="card">
      <div class="title">Altas por d\u00eda (\u00faltimos 30)</div>
      <div class="bars">${days.map(d => `<div class="bar" style="height:${Math.round(d.n * 100 / max)}%" data-tip="${d.label}: ${d.n}"></div>`).join("")}</div>
      <div class="meta" style="display:flex;justify-content:space-between"><span>${days[0].label}</span><span>${days[29].label}</span></div>
    </div>`;
}

function userTags(u) {
  const t = [];
  if (u.is_admin) t.push(`<span class="tag dark">admin</span>`);
  if (u.is_managed) t.push(`<span class="tag">lista administrada</span>`);
  if (u.suspended) t.push(`<span class="tag red">suspendido</span>`);
  if (!u.email_verified) t.push(`<span class="tag amber">mail sin confirmar</span>`);
  t.push(`<span class="tag">${{ public: "p\u00fablica", registered: "registrados", private: "privada" }[u.privacy] || u.privacy}</span>`);
  return t.join("");
}

async function renderUsers() {
  const params = new URLSearchParams({ q: state.q, filter: state.filter, page: state.page });
  const data = await api("/admin/users?" + params);
  const pages = Math.max(1, Math.ceil(data.total / data.per_page));
  view.innerHTML = `
    <h1>Usuarios <span class="meta">(${data.total})</span></h1>
    <form class="toolbar" id="search">
      <input name="q" value="${esc(state.q)}" placeholder="Usuario, nombre o mail" autocapitalize="none">
      <select name="filter">
        ${[["all", "Todos"], ["unverified", "Mail sin confirmar"], ["suspended", "Suspendidos"], ["admins", "Admins"], ["managed", "Listas administradas"]]
          .map(([v, l]) => `<option value="${v}" ${state.filter === v ? "selected" : ""}>${l}</option>`).join("")}
      </select>
      <button type="submit">Buscar</button>
    </form>
    <table class="users">
      <thead><tr><th>Usuario</th><th class="hide-sm">Mail</th><th class="hide-sm">Alta</th><th class="hide-sm">\u00daltimo ingreso</th><th>Deseos</th><th>Estado</th></tr></thead>
      <tbody>
        ${data.users.length === 0 ? `<tr><td colspan="6" class="meta">Sin resultados.</td></tr>` : data.users.map(u => `
        <tr class="row" data-id="${u.id}">
          <td><b>@${esc(u.username)}</b><br><span class="meta">${esc(u.display_name)}</span></td>
          <td class="hide-sm">${esc(u.email)}</td>
          <td class="hide-sm">${fdate(u.created_at)}</td>
          <td class="hide-sm">${fdate(u.last_login_at)}</td>
          <td>${u.wishes}</td>
          <td>${userTags(u)}</td>
        </tr>`).join("")}
      </tbody>
    </table>
    <div class="pager">
      <button class="secondary" id="prev" ${state.page <= 1 ? "disabled" : ""}>Anterior</button>
      <span class="meta">P\u00e1gina ${state.page} de ${pages}</span>
      <button class="secondary" id="next" ${state.page >= pages ? "disabled" : ""}>Siguiente</button>
    </div>
    <div id="detail"></div>`;
  document.getElementById("search").addEventListener("submit", (ev) => {
    ev.preventDefault();
    state.q = ev.target.q.value.trim();
    state.filter = ev.target.filter.value;
    state.page = 1;
    state.selected = null;
    guard(renderUsers);
  });
  document.getElementById("prev").addEventListener("click", () => { state.page--; guard(renderUsers); });
  document.getElementById("next").addEventListener("click", () => { state.page++; guard(renderUsers); });
  view.querySelectorAll("tr.row").forEach(tr => tr.addEventListener("click", () => {
    state.selected = Number(tr.dataset.id);
    guard(renderDetail);
  }));
  if (state.selected) await renderDetail();
}

async function renderDetail() {
  const u = await api("/admin/users/" + state.selected);
  const box = document.getElementById("detail");
  const ACT = { suspend: "Suspendi\u00f3", reactivate: "Reactiv\u00f3", password_reset_sent: "Mand\u00f3 cambio de contrase\u00f1a",
    verify_email: "Confirm\u00f3 el mail", delete_user: "Elimin\u00f3", "2fa_enabled": "Activ\u00f3 2FA", login: "Entr\u00f3" };
  box.innerHTML = `
    <div class="detail">
      <div class="title" style="font-size:1.15rem">@${esc(u.username)} \u00b7 ${esc(u.display_name)} ${userTags(u)}</div>
      <dl>
        <dt>Mail</dt><dd>${esc(u.email)} ${u.email_verified ? "" : "(sin confirmar)"}</dd>
        <dt>Alta</dt><dd>${fdate(u.created_at)}</dd>
        <dt>\u00daltimo ingreso</dt><dd>${fdate(u.last_login_at)}</dd>
        <dt>Avisos por mail</dt><dd>${u.notify_email ? "s\u00ed" : "no"}</dd>
        <dt>Deseos</dt><dd>${u.wishes} en la lista \u00b7 ${u.archived_wishes} archivados \u00b7 ${u.received_wishes} recibidos</dd>
        <dt>Reservas hechas</dt><dd>${u.reservations_made}</dd>
        <dt>Grupos</dt><dd>${u.groups}</dd>
        ${u.suspended ? `<dt>Suspendido</dt><dd>${fdate(u.suspended_at)}${u.suspended_reason ? " \u00b7 " + esc(u.suspended_reason) : ""}</dd>` : ""}
      </dl>
      <div class="actions">
        ${u.is_managed ? `<span class="meta">Lista administrada: no tiene mail ni contrase\u00f1a.</span>` : `
        <button class="secondary" id="aReset">Mandar mail para nueva contrase\u00f1a</button>
        ${u.email_verified ? "" : `<button class="secondary" id="aVerify">Marcar mail como confirmado</button>`}`}
      </div>
      ${u.is_admin ? `<p class="meta" style="margin-top:12px">Es admin: suspender o eliminar se hace con el comando en el servidor.</p>` : `
      <div class="danger">
        <div class="actions">
          ${u.suspended ? `<button id="aReact">Reactivar</button>` : `<button class="secondary" id="aSusp">Suspender</button>`}
          <button class="danger" id="aDel">Eliminar cuenta</button>
        </div>
      </div>`}
      ${u.actions.length ? `
      <div class="meta" style="margin-top:14px"><b>Historial</b><br>
        ${u.actions.map(a => `${fdate(a.at)} \u00b7 @${esc(a.admin)} \u00b7 ${ACT[a.action] || esc(a.action)}${a.detail ? " (" + esc(a.detail) + ")" : ""}`).join("<br>")}
      </div>` : ""}
    </div>`;
  box.scrollIntoView({ behavior: "smooth", block: "start" });
  const on = (id, fn) => { const b = document.getElementById(id); if (b) b.addEventListener("click", fn); };
  on("aReset", () => guard(async () => {
    const r = await api(`/admin/users/${u.id}/password-reset`, { method: "POST" });
    toast(r.detail);
    await renderDetail();
  }));
  on("aVerify", () => guard(async () => {
    await api(`/admin/users/${u.id}/verify-email`, { method: "POST" });
    toast("Mail marcado como confirmado");
    await renderUsers();
  }));
  on("aSusp", () => {
    const reason = prompt(`Suspender a @${u.username}: no va a poder entrar y su lista deja de verse.\nMotivo (opcional, queda en el historial):`);
    if (reason === null) return;
    guard(async () => {
      await api(`/admin/users/${u.id}/suspend`, { method: "POST", body: { reason } });
      toast("Cuenta suspendida");
      await renderUsers();
    });
  });
  on("aReact", () => guard(async () => {
    await api(`/admin/users/${u.id}/reactivate`, { method: "POST" });
    toast("Cuenta reactivada");
    await renderUsers();
  }));
  on("aDel", () => {
    const typed = prompt(`Eliminar la cuenta de @${u.username} con todos sus deseos, fotos, reservas y seguidores.\n`
      + `Sus grupos de amigo invisible pasan a otro miembro. NO se puede deshacer.\n\nEscrib\u00ed el usuario para confirmar:`);
    if (typed === null) return;
    guard(async () => {
      await api(`/admin/users/${u.id}`, { method: "DELETE", body: { confirm_username: typed } });
      toast("Cuenta eliminada");
      state.selected = null;
      await renderUsers();
    });
  });
}

async function renderLog() {
  const rows = await api("/admin/actions");
  const ACT = { suspend: "Suspendi\u00f3", reactivate: "Reactiv\u00f3", password_reset_sent: "Mand\u00f3 cambio de contrase\u00f1a",
    verify_email: "Confirm\u00f3 el mail", delete_user: "Elimin\u00f3", "2fa_enabled": "Activ\u00f3 2FA", login: "Entr\u00f3 al panel" };
  view.innerHTML = `
    <h1>Registro de acciones</h1>
    <p class="sub">Las \u00faltimas 100 acciones de administradores.</p>
    <table class="users">
      <thead><tr><th>Fecha</th><th>Admin</th><th>Acci\u00f3n</th><th>Usuario</th><th class="hide-sm">Detalle</th><th class="hide-sm">IP</th></tr></thead>
      <tbody>
        ${rows.length === 0 ? `<tr><td colspan="6" class="meta">Todav\u00eda no hay acciones.</td></tr>` : rows.map(a => `
        <tr><td>${fdate(a.at)}</td><td>@${esc(a.admin)}</td><td>${ACT[a.action] || esc(a.action)}</td>
          <td>${a.target ? "@" + esc(a.target) : ""}</td><td class="hide-sm">${esc(a.detail || "")}</td><td class="hide-sm">${esc(a.ip)}</td></tr>`).join("")}
      </tbody>
    </table>`;
}

start();
