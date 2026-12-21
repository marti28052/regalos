"use strict";

const API = "/api";
let token = localStorage.getItem("token");
let me = null;
let editingId = null;

const view = document.getElementById("view");
const PRIORITY = { 1: "Alta", 2: "Media", 3: "Baja" };

// ---------- utilidades ----------

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function money(v) {
  if (v == null) return "";
  return "$ " + Number(v).toLocaleString("es-AR", { maximumFractionDigits: 2 });
}

function fdate(iso) {
  return new Date(iso).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" });
}

let toastTimer = null;
function toast(msg, isError) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = "toast" + (isError ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 3500);
}

function errMsg(data) {
  if (data && typeof data.detail === "string") return data.detail;
  if (data && Array.isArray(data.detail)) {
    return data.detail.map(e => (e.loc ? e.loc[e.loc.length - 1] + ": " : "") + e.msg).join(" | ");
  }
  return "Error inesperado";
}

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers["Authorization"] = "Bearer " + token;
  const res = await fetch(API + path, {
    method: opts.method || "GET",
    headers,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401 && token) {
    logout();
    throw new Error("Tu sesi\u00f3n venci\u00f3, volv\u00e9 a entrar");
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(errMsg(data));
  return data;
}

const MAX_UPLOAD_MB = 8;

async function apiUpload(path, file) {
  if (!file.type.startsWith("image/")) throw new Error("El archivo tiene que ser una imagen");
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024) throw new Error(`La imagen supera ${MAX_UPLOAD_MB} MB`);
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch(API + path, {
    method: "POST",
    headers: token ? { "Authorization": "Bearer " + token } : {},
    body: fd,
  });
  if (res.status === 401 && token) {
    logout();
    throw new Error("Tu sesi\u00f3n venci\u00f3, volv\u00e9 a entrar");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(errMsg(data));
  return data;
}

function formData(form) {
  const out = {};
  for (const [k, v] of new FormData(form).entries()) {
    if (v instanceof File) continue;
    const t = String(v).trim();
    out[k] = t === "" ? null : t;
  }
  return out;
}

// Ejecuta una accion, muestra error si falla y re-renderiza si sale bien
async function run(fn, okMsg) {
  try {
    await fn();
    if (okMsg) toast(okMsg);
    await route();
  } catch (e) {
    toast(e.message, true);
  }
}

// ---------- sesion ----------

function logout() {
  token = null;
  me = null;
  localStorage.removeItem("token");
  location.hash = "#/login";
}

document.getElementById("logout").addEventListener("click", logout);

async function loadMe() {
  if (!token) return null;
  try {
    me = await api("/me");
  } catch (e) {
    me = null;
  }
  return me;
}

// ---------- vistas ----------

function renderAuth(mode) {
  const isLogin = mode === "login";
  view.innerHTML = `
    <div class="auth card">
      <h1>${isLogin ? "Entrar" : "Crear cuenta"}</h1>
      <p class="sub" style="text-align:center">Listas de deseos para regalar algo \u00fatil</p>
      <form id="authForm">
        <label>Usuario
          <input name="username" required autocomplete="username" placeholder="ej: martin">
        </label>
        ${isLogin ? "" : `
        <label>Nombre para mostrar <input name="display_name" required></label>
        <label>Email <input name="email" type="email" required autocomplete="email"></label>`}
        <label>Contrase\u00f1a
          <input name="password" type="password" required minlength="${isLogin ? 1 : 8}"
                 autocomplete="${isLogin ? "current-password" : "new-password"}">
        </label>
        <button type="submit">${isLogin ? "Entrar" : "Registrarme"}</button>
      </form>
      <div class="switch">
        ${isLogin
          ? `\u00bfNo ten\u00e9s cuenta? <a href="#/register">Registrate</a>`
          : `\u00bfYa ten\u00e9s cuenta? <a href="#/login">Entr\u00e1</a>`}
      </div>
    </div>`;

  document.getElementById("authForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const data = formData(ev.target);
    if (data.username) data.username = data.username.toLowerCase();
    try {
      const res = await api(isLogin ? "/auth/login" : "/auth/register", { method: "POST", body: data });
      token = res.access_token;
      localStorage.setItem("token", token);
      await loadMe();
      location.hash = "#/mine";
    } catch (e) {
      toast(e.message, true);
    }
  });
}

async function renderMine() {
  const wishes = await api("/wishes/mine");
  const editing = wishes.find(w => w.id === editingId) || null;
  if (!editing) editingId = null;

  view.innerHTML = `
    <h1>Mi lista de deseos</h1>
    <p class="sub">Compart\u00ed tu usuario <b>@${esc(me.username)}</b> para que te encuentren.
      No vas a ver qui\u00e9n reserv\u00f3 qu\u00e9: es sorpresa.</p>

    <div class="card">
      <form id="wishForm" class="grid">
        <label class="full">Qu\u00e9 te gustar\u00eda
          <input name="title" required maxlength="200" value="${esc(editing ? editing.title : "")}">
        </label>
        <label>Link (opcional)
          <input name="url" type="url" placeholder="https://..." value="${esc(editing ? editing.url : "")}">
        </label>
        <label>Precio aproximado (opcional)
          <input name="price_estimate" type="number" min="0" step="0.01"
                 value="${esc(editing && editing.price_estimate != null ? editing.price_estimate : "")}">
        </label>
        <label>Prioridad
          <select name="priority">
            ${[1, 2, 3].map(p => `<option value="${p}" ${(editing ? editing.priority : 2) === p ? "selected" : ""}>${PRIORITY[p]}</option>`).join("")}
          </select>
        </label>
        <label class="full">Foto (opcional, JPG/PNG/WEBP, hasta ${MAX_UPLOAD_MB} MB)
          <input name="image" type="file" accept="image/jpeg,image/png,image/webp,image/gif">
        </label>
        ${editing && editing.image_url ? `
        <div class="full current-photo">
          <img src="${esc(editing.image_url)}" alt="">
          <span class="meta">Foto actual. Eleg\u00ed otra arriba para reemplazarla.</span>
        </div>` : ""}
        <label class="full">Detalles (talle, color, modelo...)
          <textarea name="description" maxlength="2000">${esc(editing ? editing.description : "")}</textarea>
        </label>
        <div class="full actions">
          <button type="submit">${editing ? "Guardar cambios" : "Agregar a mi lista"}</button>
          ${editing ? `<button type="button" class="secondary" id="cancelEdit">Cancelar</button>` : ""}
        </div>
      </form>
    </div>

    <h2>${wishes.length} deseo${wishes.length === 1 ? "" : "s"}</h2>
    <div class="list">
      ${wishes.length === 0 ? `<div class="empty">Todav\u00eda no cargaste nada.</div>` : wishes.map(w => `
        <div class="item">
          ${wishThumb(w)}
          <div class="main">
            ${wishTitle(w)}
            ${wishMeta(w)}
            ${w.description ? `<div class="desc">${linkify(w.description)}</div>` : ""}
          </div>
          <div class="actions">
            <button class="secondary" data-act="edit" data-id="${w.id}">Editar</button>
            <button class="secondary" data-act="received" data-id="${w.id}">Ya lo recib\u00ed</button>
            ${w.image_url ? `<button class="link" data-act="rmphoto" data-id="${w.id}">Quitar foto</button>` : ""}
            <button class="link" data-act="delete" data-id="${w.id}">Eliminar</button>
          </div>
        </div>`).join("")}
    </div>`;

  document.getElementById("wishForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const d = formData(ev.target);
    d.priority = Number(d.priority);
    d.price_estimate = d.price_estimate == null ? null : Number(d.price_estimate);
    delete d.image;
    const id = editingId;
    const fileInput = ev.target.querySelector('input[name="image"]');
    const file = fileInput && fileInput.files.length ? fileInput.files[0] : null;
    const btn = ev.target.querySelector('button[type="submit"]');
    btn.disabled = true;
    run(async () => {
      try {
        const saved = id
          ? await api(`/wishes/${id}`, { method: "PATCH", body: d })
          : await api("/wishes", { method: "POST", body: d });
        editingId = null;
        if (file) {
          try {
            await apiUpload(`/wishes/${saved.id}/image`, file);
          } catch (e) {
            throw new Error("El deseo se guard\u00f3, pero la foto no: " + e.message);
          }
        }
      } finally {
        btn.disabled = false;
      }
    }, id ? "Cambios guardados" : "Agregado a tu lista");
  });

  const cancel = document.getElementById("cancelEdit");
  if (cancel) cancel.addEventListener("click", () => { editingId = null; route(); });

  view.querySelectorAll("button[data-act]").forEach(btn => {
    btn.addEventListener("click", () => {
      const id = Number(btn.dataset.id);
      const act = btn.dataset.act;
      if (act === "edit") {
        editingId = id;
        route().then(() => window.scrollTo({ top: 0, behavior: "smooth" }));
      } else if (act === "received") {
        if (confirm("\u00bfLo recibiste? Se saca de tu lista.")) {
          run(() => api(`/wishes/${id}/received`, { method: "POST" }), "\u00a1Qu\u00e9 bueno! Lo sacamos de tu lista");
        }
      } else if (act === "rmphoto") {
        if (confirm("\u00bfQuitar la foto?")) {
          run(() => api(`/wishes/${id}/image`, { method: "DELETE" }), "Foto quitada");
        }
      } else if (act === "delete") {
        if (confirm("\u00bfEliminar este deseo?")) {
          run(() => api(`/wishes/${id}`, { method: "DELETE" }), "Eliminado");
        }
      }
    });
  });
}

function avatarHtml(u, size) {
  const s = size || 40;
  if (u && u.avatar_url) {
    return `<img class="avatar" src="${esc(u.avatar_url)}" alt="" style="width:${s}px;height:${s}px">`;
  }
  const name = String((u && (u.display_name || u.username)) || "?").trim();
  const ini = name.split(/\s+/).slice(0, 2).map(p => p.charAt(0)).join("").toUpperCase();
  let h = 0;
  for (const c of String((u && u.username) || name)) h = (h * 31 + c.charCodeAt(0)) % 360;
  return `<span class="avatar initials" style="width:${s}px;height:${s}px;font-size:${Math.round(s * 0.4)}px;background:hsl(${h} 45% 45%)">${esc(ini)}</span>`;
}

// Escapa el texto y convierte las URLs en links cortos (dominio/...)
function linkify(s) {
  return esc(s).replace(/https?:\/\/[^\s<]+/g, (m) => {
    let label = m;
    try {
      const u = new URL(m.replace(/&amp;/g, "&"));
      label = u.hostname.replace(/^www\./, "") + (u.pathname.length > 1 ? "/..." : "");
    } catch (e) { /* deja la URL tal cual */ }
    return `<a href="${m}" target="_blank" rel="noopener noreferrer">${label}</a>`;
  });
}

function wishThumb(w) {
  if (!w.image_url) return `<div class="thumb empty-thumb"></div>`;
  return `<a href="${esc(w.image_url)}" target="_blank" rel="noopener" class="thumb">
    <img src="${esc(w.image_url)}" alt="${esc(w.title)}" loading="lazy"></a>`;
}

function wishTitle(w) {
  const title = w.url
    ? `<a href="${esc(w.url)}" target="_blank" rel="noopener noreferrer">${esc(w.title)}</a>`
    : esc(w.title);
  return `<div class="title">${title}<span class="badge ${w.priority === 1 ? "p1" : ""}">${PRIORITY[w.priority]}</span></div>`;
}

function wishMeta(w) {
  const parts = [];
  if (w.price_estimate != null) parts.push(money(w.price_estimate));
  parts.push("cargado " + fdate(w.created_at));
  return `<div class="meta">${parts.join(" \u00b7 ")}</div>`;
}

async function renderFollowing() {
  const following = await api("/following");

  view.innerHTML = `
    <h1>Personas</h1>
    <p class="sub">Busc\u00e1 por usuario o nombre y seguilos para tener sus listas a mano.</p>

    <form id="searchForm" class="search">
      <input name="q" placeholder="Buscar..." minlength="2" required>
      <button type="submit">Buscar</button>
    </form>
    <div id="results" class="list" style="margin-top:12px"></div>

    <h2>Siguiendo (${following.length})</h2>
    <div class="list">
      ${following.length === 0 ? `<div class="empty">Todav\u00eda no segu\u00eds a nadie.</div>` : following.map(u => `
        <div class="item person">
          ${avatarHtml(u, 44)}
          <div class="main">
            <div class="title"><a href="#/u/${encodeURIComponent(u.username)}">${esc(u.display_name)}</a></div>
            <div class="meta">@${esc(u.username)}</div>
          </div>
          <div class="actions">
            <a href="#/u/${encodeURIComponent(u.username)}"><button class="secondary">Ver lista</button></a>
            <button class="link" data-unfollow="${esc(u.username)}">Dejar de seguir</button>
          </div>
        </div>`).join("")}
    </div>`;

  document.getElementById("searchForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const q = new FormData(ev.target).get("q");
    try {
      const users = await api("/users/search?q=" + encodeURIComponent(q));
      const box = document.getElementById("results");
      box.innerHTML = users.length === 0 ? `<div class="empty">Sin resultados.</div>` : users.map(u => `
        <div class="item person">
          ${avatarHtml(u, 44)}
          <div class="main">
            <div class="title"><a href="#/u/${encodeURIComponent(u.username)}">${esc(u.display_name)}</a></div>
            <div class="meta">@${esc(u.username)}</div>
          </div>
          <div class="actions">
            ${u.following
              ? `<span class="badge ok">Siguiendo</span>`
              : `<button data-follow="${esc(u.username)}">Seguir</button>`}
          </div>
        </div>`).join("");
      box.querySelectorAll("button[data-follow]").forEach(b => b.addEventListener("click", () =>
        run(() => api(`/users/${encodeURIComponent(b.dataset.follow)}/follow`, { method: "POST" }), "Ahora lo segu\u00eds")));
    } catch (e) {
      toast(e.message, true);
    }
  });

  view.querySelectorAll("button[data-unfollow]").forEach(b => b.addEventListener("click", () =>
    run(() => api(`/users/${encodeURIComponent(b.dataset.unfollow)}/follow`, { method: "DELETE" }), "Listo")));
}

async function renderUser(username) {
  if (username === me.username) { location.hash = "#/mine"; return; }
  const [user, wishes, following] = await Promise.all([
    api(`/users/${encodeURIComponent(username)}`),
    api(`/users/${encodeURIComponent(username)}/wishes`),
    api("/following"),
  ]);
  const isFollowing = following.some(u => u.id === user.id);

  view.innerHTML = `
    <div class="user-head">
      ${avatarHtml(user, 64)}
      <div>
        <h1>${esc(user.display_name)}</h1>
        <p class="sub">@${esc(user.username)} \u00b7
          ${isFollowing
            ? `<button class="link" id="toggleFollow">Dejar de seguir</button>`
            : `<button class="link" id="toggleFollow">Seguir</button>`}
        </p>
      </div>
    </div>
    <div class="list">
      ${wishes.length === 0 ? `<div class="empty">No tiene deseos cargados.</div>` : wishes.map(w => `
        <div class="item">
          ${wishThumb(w)}
          <div class="main">
            ${wishTitle(w)}
            ${wishMeta(w)}
            ${w.description ? `<div class="desc">${linkify(w.description)}</div>` : ""}
          </div>
          <div class="actions">${wishActions(w)}</div>
        </div>`).join("")}
    </div>`;

  document.getElementById("toggleFollow").addEventListener("click", () =>
    run(() => api(`/users/${encodeURIComponent(user.username)}/follow`, { method: isFollowing ? "DELETE" : "POST" })));

  bindReservationButtons();
}

function wishActions(w) {
  switch (w.availability) {
    case "available":
      return `
        <select data-days="${w.id}" title="D\u00edas de reserva">
          ${[3, 7, 14, 30].map(d => `<option value="${d}" ${d === 7 ? "selected" : ""}>${d} d\u00edas</option>`).join("")}
        </select>
        <button data-res="reserve" data-id="${w.id}">Reservar</button>`;
    case "reserved_by_me":
      return `
        <span class="badge warn">Reservado por vos hasta ${fdate(w.reserved_until)}</span>
        <button data-res="gifted" data-id="${w.id}">Ya lo compr\u00e9</button>
        <button class="link" data-res="release" data-id="${w.id}">Liberar</button>`;
    case "gifted_by_me":
      return `<span class="badge ok">Lo compraste vos</span>`;
    default:
      return `<span class="badge">Reservado por otra persona</span>`;
  }
}

function bindReservationButtons() {
  view.querySelectorAll("button[data-res]").forEach(btn => {
    btn.addEventListener("click", () => {
      const id = Number(btn.dataset.id);
      const act = btn.dataset.res;
      if (act === "reserve") {
        const sel = view.querySelector(`select[data-days="${id}"]`);
        const days = sel ? Number(sel.value) : 7;
        run(() => api(`/wishes/${id}/reserve`, { method: "POST", body: { days } }), `Reservado por ${days} d\u00edas`);
      } else if (act === "release") {
        if (confirm("\u00bfLiberar la reserva? Otra persona podr\u00e1 reservarlo.")) {
          run(() => api(`/wishes/${id}/reserve`, { method: "DELETE" }), "Reserva liberada");
        }
      } else if (act === "gifted") {
        if (confirm("\u00bfYa lo compraste? La reserva deja de vencer.")) {
          run(() => api(`/wishes/${id}/gifted`, { method: "POST" }), "Marcado como comprado");
        }
      }
    });
  });
}

async function renderProfile() {
  me = await api("/me");
  view.innerHTML = `
    <h1>Mi perfil</h1>
    <p class="sub">Tu foto se ve en tu lista y cuando otros te buscan.</p>
    <div class="card profile">
      ${avatarHtml(me, 112)}
      <div class="main">
        <div class="title">${esc(me.display_name)}</div>
        <div class="meta">@${esc(me.username)}</div>
        <div class="actions" style="margin-top:14px">
          <label class="button">
            ${me.avatar_url ? "Cambiar foto" : "Subir foto"}
            <input type="file" id="avatarInput" accept="image/jpeg,image/png,image/webp,image/gif" hidden>
          </label>
          ${me.avatar_url ? `<button class="link" id="rmAvatar">Quitar foto</button>` : ""}
        </div>
        <div class="meta" style="margin-top:8px">Se recorta cuadrada desde el centro. Hasta ${MAX_UPLOAD_MB} MB.</div>
      </div>
    </div>`;

  document.getElementById("avatarInput").addEventListener("change", (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    run(async () => { me = await apiUpload("/me/avatar", file); }, "Foto actualizada");
  });
  const rm = document.getElementById("rmAvatar");
  if (rm) rm.addEventListener("click", () => {
    if (confirm("\u00bfQuitar tu foto?")) {
      run(async () => { await api("/me/avatar", { method: "DELETE" }); me = await api("/me"); }, "Foto quitada");
    }
  });
}

async function renderReservations() {
  const rows = await api("/reservations/mine");
  view.innerHTML = `
    <h1>Mis reservas</h1>
    <p class="sub">Lo que reservaste para regalar. Si no lo compr\u00e1s antes del vencimiento, se libera solo.</p>
    <div class="list">
      ${rows.length === 0 ? `<div class="empty">No ten\u00e9s reservas vigentes.</div>` : rows.map(r => {
        const w = Object.assign({}, r.wish, {
          availability: r.status === "gifted" ? "gifted_by_me" : "reserved_by_me",
          reserved_until: r.expires_at,
        });
        return `
        <div class="item">
          ${wishThumb(w)}
          <div class="main">
            ${wishTitle(w)}
            <div class="meta">Para ${avatarHtml(r.owner, 20)} <a href="#/u/${encodeURIComponent(r.owner.username)}">${esc(r.owner.display_name)}</a>
              ${w.price_estimate != null ? " \u00b7 " + money(w.price_estimate) : ""}</div>
            ${w.description ? `<div class="desc">${linkify(w.description)}</div>` : ""}
          </div>
          <div class="actions">${wishActions(w)}</div>
        </div>`;
      }).join("")}
    </div>`;
  bindReservationButtons();
}

// ---------- router ----------

async function route() {
  const hash = location.hash || "#/mine";
  const parts = hash.replace(/^#\//, "").split("/");
  const page = parts[0];

  if (!token || !me) {
    if (token && !me) await loadMe();
    if (!me) {
      document.getElementById("topbar").classList.add("hidden");
      renderAuth(page === "register" ? "register" : "login");
      return;
    }
  }

  document.getElementById("topbar").classList.remove("hidden");
  document.getElementById("whoami").textContent = "@" + me.username;
  document.getElementById("meAvatar").innerHTML = avatarHtml(me, 28);
  document.querySelectorAll("nav a").forEach(a => {
    const r = a.dataset.route;
    a.classList.toggle("active", r === page || (page === "u" && r === "following"));
  });

  try {
    if (page === "following") await renderFollowing();
    else if (page === "reservations") await renderReservations();
    else if (page === "profile") await renderProfile();
    else if (page === "u" && parts[1]) await renderUser(decodeURIComponent(parts[1]));
    else if (page === "login" || page === "register") location.hash = "#/mine";
    else await renderMine();
  } catch (e) {
    view.innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
}

window.addEventListener("hashchange", route);
route();
