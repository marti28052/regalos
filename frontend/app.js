"use strict";

const API = "/api";
let token = localStorage.getItem("token");
let me = null;
let editingId = null;
let showArchived = false;
const MAX_PHOTOS = 6;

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
  return "$\u00a0" + Number(v).toLocaleString("es-AR", { maximumFractionDigits: 2 });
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

// Lista administrada que se esta editando (#/lista/<usuario>); null = la mia
let actingAs = null;
let actingList = null;
let showSettings = false;

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers["Authorization"] = "Bearer " + token;
  if (actingAs) headers["X-Act-As"] = actingAs;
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
  const uh = token ? { "Authorization": "Bearer " + token } : {};
  if (actingAs) uh["X-Act-As"] = actingAs;
  const res = await fetch(API + path, { method: "POST", headers: uh, body: fd });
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
  const vb = document.getElementById("verifyBanner");
  if (vb) vb.classList.add("hidden");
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

// Lista ajena desde la que llego alguien sin cuenta (para seguirla al registrarse)
// Seguimiento pendiente tras entrar o registrarse: "usuario" o "usuario|clave-del-link-secreto"
function getPending() {
  try {
    const v = sessionStorage.getItem("regalos_pending_follow");
    if (!v) return null;
    const [username, k] = v.split("|");
    return { username, k: k || null };
  } catch (e) { return null; }
}
function setPending(username, k) {
  try {
    if (username) sessionStorage.setItem("regalos_pending_follow", k ? username + "|" + k : username);
    else sessionStorage.removeItem("regalos_pending_follow");
  } catch (e) { /* sin storage: se pierde el atajo, nada mas */ }
}

// Clave del link secreto que abrio alguien sin cuenta (solo en esta pestania)
function rememberSecret(username, k) {
  try { sessionStorage.setItem("regalos_secret_" + username, k); } catch (e) { /* sin storage */ }
}
function recallSecret(username) {
  try { return sessionStorage.getItem("regalos_secret_" + username); } catch (e) { return null; }
}

function getPendingJoin() {
  try { return sessionStorage.getItem("regalos_pending_join"); } catch (e) { return null; }
}
function setPendingJoin(code) {
  try {
    if (code) sessionStorage.setItem("regalos_pending_join", code);
    else sessionStorage.removeItem("regalos_pending_join");
  } catch (e) { /* sin storage */ }
}

async function afterLogin() {
  await loadMe();
  const join = getPendingJoin();
  setPendingJoin(null);
  if (join) {
    try {
      const g = await api(`/invites/${encodeURIComponent(join)}/join`, { method: "POST" });
      toast("Te sumaste a " + g.name);
      location.hash = "#/g/" + g.id;
    } catch (e) {
      toast(e.message, true);
      location.hash = "#/groups";
    }
    return;
  }
  const pending = getPending();
  setPending(null);
  if (pending && pending.username !== me.username) {
    try {
      await api(`/users/${encodeURIComponent(pending.username)}/follow`, {
        method: "POST", body: pending.k ? { k: pending.k } : {} });
    } catch (e) { /* ignorar */ }
    location.hash = "#/u/" + encodeURIComponent(pending.username);
  } else {
    location.hash = "#/mine";
  }
}

function renderAuth(mode) {
  const isLogin = mode === "login";
  const pending = getPending();
  const joining = getPendingJoin();
  view.innerHTML = `
    <div class="auth card">
      <h1>${isLogin ? "Entrar" : "Crear cuenta"}</h1>
      <p class="sub" style="text-align:center">${joining
        ? "Entr\u00e1 o cre\u00e1 tu cuenta para sumarte al amigo invisible. Despu\u00e9s carg\u00e1 tu lista as\u00ed sab\u00e9n qu\u00e9 regalarte."
        : pending
        ? `Para reservar en la lista de <b>@${esc(pending)}</b> necesit\u00e1s una cuenta. As\u00ed nadie m\u00e1s compra lo mismo.`
        : "Tu deseo, mi regalo"}</p>
      <form id="authForm">
        <label>Usuario
          <input name="username" required autocomplete="username" placeholder="ej: martin" autocapitalize="none" spellcheck="false">
        </label>
        ${isLogin ? "" : `<div class="field-hint" id="userHint">Es tu @usuario: \u00fanico y p\u00fablico, as\u00ed te encuentran.</div>`}
        ${isLogin ? "" : `
        <label>Nombre para mostrar <input name="display_name" required></label>
        <label>Email <input name="email" type="email" required autocomplete="email"></label>
        <fieldset class="privacy-choice">
          <legend>\u00bfQui\u00e9n puede ver tu lista?</legend>
          <label class="check"><input type="radio" name="privacy" value="public" required>
            <span><b>P\u00fablica.</b> Cualquiera con tu link la ve, sin cuenta. Ideal para WhatsApp.</span></label>
          <label class="check"><input type="radio" name="privacy" value="registered" required>
            <span><b>Solo usuarios registrados.</b> Te encuentran por tu nombre o tu @usuario.</span></label>
          <label class="check"><input type="radio" name="privacy" value="private" required>
            <span><b>Privada.</b> No aparec\u00e9s en la b\u00fasqueda. La ven quienes aprob\u00e1s y quien tenga tu link secreto.</span></label>
          <div class="meta">Lo pod\u00e9s cambiar cuando quieras en Mi perfil.</div>
        </fieldset>`}
        <label>Contrase\u00f1a
          <input name="password" type="password" required minlength="${isLogin ? 1 : 8}"
                 autocomplete="${isLogin ? "current-password" : "new-password"}">
        </label>
        <button type="submit">${isLogin ? "Entrar" : "Registrarme"}</button>
      </form>
      ${isLogin ? `<div class="switch"><a href="#/forgot">\u00bfOlvidaste tu contrase\u00f1a?</a></div>` : ""}
      <div class="switch">
        ${isLogin
          ? `\u00bfNo ten\u00e9s cuenta? <a href="#/register">Registrate</a>`
          : `\u00bfYa ten\u00e9s cuenta? <a href="#/login">Entr\u00e1</a>`}
      </div>
    </div>`;

  if (!isLogin) bindUsernameCheck(document.querySelector('#authForm input[name="username"]'), document.getElementById("userHint"));

  document.getElementById("authForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const data = formData(ev.target);
    if (data.username) data.username = data.username.trim().replace(/^@/, "").toLowerCase();
    if (!isLogin) data.list_public = data.privacy === "public";
    try {
      const res = await api(isLogin ? "/auth/login" : "/auth/register", { method: "POST", body: data });
      token = res.access_token;
      localStorage.setItem("token", token);
      if (!isLogin) toast("\u00a1Listo! Te mandamos un mail para confirmar tu cuenta.");
      await afterLogin();
    } catch (e) {
      toast(e.message, true);
    }
  });
}

function bindUsernameCheck(input, hint) {
  let timer = null;
  let seq = 0;
  const neutral = hint.innerHTML;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    const u = input.value.trim().replace(/^@/, "").toLowerCase();
    if (u.length < 3) {
      hint.className = "field-hint";
      hint.innerHTML = neutral;
      return;
    }
    timer = setTimeout(async () => {
      const my = ++seq;
      try {
        const r = await api("/auth/check-username?username=" + encodeURIComponent(u));
        if (my !== seq) return;
        hint.className = "field-hint " + (r.available ? "ok" : "bad");
        hint.textContent = r.detail;
      } catch (e) {
        if (my !== seq) return;
        hint.className = "field-hint";
        hint.innerHTML = neutral;
      }
    }, 450);
  });
}

function personSignals(u) {
  const s = [];
  if (u.follows_me) s.push(`<span class="badge">Te sigue</span>`);
  if (u.mutual > 0) s.push(`<span class="mutual">${u.mutual === 1 ? "1 persona que segu\u00eds lo sigue" : u.mutual + " personas que segu\u00eds lo siguen"}</span>`);
  return s.length ? `<div class="signals">${s.join(" ")}</div>` : "";
}

async function renderMine() {
  const managed = await api("/managed");
  if (actingAs) {
    actingList = managed.lists.find(l => l.username === actingAs) || null;
    if (!actingList) throw new Error("No administr\u00e1s esa lista");
  }
  const [wishes, share, archived, resv, sizes, requests] = await Promise.all([
    api("/wishes/mine"), api("/me/share-link"), api("/wishes/archived"),
    actingList ? api(`/managed/${encodeURIComponent(actingAs)}/reservations`) : Promise.resolve([]),
    actingList ? api("/me/sizes") : Promise.resolve(null),
    actingList && actingList.privacy === "private" ? api("/me/follow-requests") : Promise.resolve([]),
  ]);
  myShare = share;
  const resMap = Object.fromEntries(resv.map(x => [x.wish_id, x]));
  const editing = wishes.find(w => w.id === editingId) || null;
  if (!editing) editingId = null;
  const L = actingList;

  view.innerHTML = `
    ${listSwitcher(managed)}
    ${L ? `
    <div class="user-head">
      ${avatarHtml(L, 56)}
      <div>
        <h1>Lista de ${esc(L.display_name)}</h1>
        <p class="sub">La administr\u00e1s ${L.managers.length > 1 ? "con " + L.managers.filter(m => m.username !== me.username).map(m => "@" + esc(m.username)).join(", ") : "vos"}${L.birthday ? " \u00b7 cumple el " + fBirthday(L.birthday) : ""}.
          Ac\u00e1 s\u00ed ves qu\u00e9 reservaron y qui\u00e9n; ${esc(L.display_name)} no lo ve.</p>
      </div>
    </div>` : `
    <h1>Mi lista de deseos</h1>
    <p class="sub">No vas a ver qui\u00e9n reserv\u00f3 qu\u00e9: es sorpresa.</p>`}
    ${shareBox()}

    <div class="card">
      <form id="wishForm" class="grid">
        <label class="full">Link del producto (opcional)
          <input name="url" type="url" placeholder="Peg\u00e1 el link y completamos el resto" value="${esc(editing ? editing.url : "")}">
        </label>
        <div class="full link-preview hidden" id="linkPreview"></div>
        <label class="full">Qu\u00e9 te gustar\u00eda
          <input name="title" required maxlength="200" value="${esc(editing ? editing.title : "")}">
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
        ${editing && editing.images.length ? `
        <div class="full photo-manager">
          <div class="meta">Fotos (${editing.images.length} de ${MAX_PHOTOS}). La primera es la portada.</div>
          <div class="photos">
            ${editing.images.map((img, i) => `
            <div class="photo ${i === 0 ? "cover" : ""}">
              <img src="${esc(img.url)}" alt="">
              ${i === 0 ? `<span class="cover-tag">Portada</span>`
                : `<button type="button" class="link" data-cover="${img.id}">Hacer portada</button>`}
              <button type="button" class="photo-rm" data-rmimg="${img.id}" aria-label="Quitar foto">&times;</button>
            </div>`).join("")}
          </div>
        </div>` : ""}
        ${!editing || editing.images.length < MAX_PHOTOS ? `
        <label class="full">${editing && editing.images.length ? "Sumar fotos" : "Fotos (opcional)"}
          <input name="image" type="file" multiple accept="image/jpeg,image/png,image/webp,image/gif">
          <span class="meta">Hasta ${MAX_PHOTOS} por deseo, JPG/PNG/WEBP de hasta ${MAX_UPLOAD_MB} MB cada una.</span>
        </label>` : ""}
        <label class="full">Detalles (talle, color, modelo...)
          <textarea name="description" maxlength="2000">${esc(editing ? editing.description : "")}</textarea>
        </label>
        <div class="full actions">
          <button type="submit">${editing ? "Guardar cambios" : (L ? "Agregar a la lista de " + esc(L.display_name) : "Agregar a mi lista")}</button>
          ${editing ? `<button type="button" class="secondary" id="cancelEdit">Cancelar</button>` : ""}
        </div>
      </form>
    </div>

    <h2>${wishes.length} deseo${wishes.length === 1 ? "" : "s"}</h2>
    ${wishes.length > 1 ? `<p class="meta drag-tip">Arrastr\u00e1 desde <span class="drag-handle-icon">\u2630</span> para ordenarlos: los dem\u00e1s ven ${L ? "la lista" : "tu lista"} en este orden.</p>` : ""}
    <div class="list" id="myWishes">
      ${wishes.length === 0 ? `<div class="empty">Todav\u00eda no cargaste nada.</div>` : wishes.map(w => `
        <div class="item sortable" data-id="${w.id}">
          ${wishes.length > 1 ? `<button type="button" class="drag-handle" aria-label="Mover ${esc(w.title)}">\u2630</button>` : ""}
          ${wishThumb(w)}
          <div class="main">
            ${wishTitle(w)}
            ${wishMeta(w)}
            ${w.description ? `<div class="desc">${linkify(w.description)}</div>` : ""}
            ${L && resMap[w.id] ? `<div class="resv-info">${resMap[w.id].status === "gifted"
              ? `Comprado por ${avatarHtml(resMap[w.id].reserver, 18)} <b>${esc(resMap[w.id].reserver.display_name)}</b>`
              : `Reservado por ${avatarHtml(resMap[w.id].reserver, 18)} <b>${esc(resMap[w.id].reserver.display_name)}</b> hasta el ${fdate(resMap[w.id].expires_at)}`}</div>` : ""}
          </div>
          <div class="actions">
            <button class="secondary" data-act="edit" data-id="${w.id}">Editar</button>
            <button class="secondary" data-act="received" data-id="${w.id}">Ya lo recib\u00ed</button>
            <button class="link" data-act="archive" data-id="${w.id}">Ya no lo quiero</button>
            <button class="link" data-act="delete" data-id="${w.id}">Eliminar</button>
          </div>
        </div>`).join("")}
    </div>

    ${archived.length ? `
    <details class="archived" ${showArchived ? "open" : ""}>
      <summary>Archivados (${archived.length})</summary>
      <p class="meta">Lo que sacaste con "Ya no lo quiero". Nadie m\u00e1s lo ve.</p>
      <div class="list">
        ${archived.map(w => `
        <div class="item muted">
          ${wishThumb(w)}
          <div class="main">
            ${wishTitle(w)}
            <div class="meta">archivado ${fdate(w.archived_at || w.created_at)}</div>
          </div>
          <div class="actions">
            <button class="secondary" data-act="restore" data-id="${w.id}">Volver a mi lista</button>
            <button class="link" data-act="delete" data-id="${w.id}">Eliminar</button>
          </div>
        </div>`).join("")}
      </div>
    </details>` : ""}
    ${L ? managedSettingsHtml(L, sizes, requests) : ""}`;

  preview = null;
  bindShareBox();
  bindLinkPreview(document.getElementById("wishForm"));
  bindMineExtras();
  bindListSwitcher();
  if (L) bindManagedSettings(L);

  document.getElementById("wishForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const d = formData(ev.target);
    d.priority = Number(d.priority);
    d.price_estimate = d.price_estimate == null ? null : Number(d.price_estimate);
    delete d.image;
    delete d.use_preview_image;
    const id = editingId;
    const fileInput = ev.target.querySelector('input[name="image"]');
    const already = editing ? editing.images.length : 0;
    const files = fileInput ? Array.from(fileInput.files) : [];
    const usePreview = ev.target.querySelector('input[name="use_preview_image"]');
    const remoteImage = preview && preview.image_url && usePreview && usePreview.checked ? preview.image_url : null;
    if (already + files.length + (remoteImage ? 1 : 0) > MAX_PHOTOS) {
      toast(`Pod\u00e9s tener hasta ${MAX_PHOTOS} fotos por deseo`, true);
      return;
    }
    const btn = ev.target.querySelector('button[type="submit"]');
    btn.disabled = true;
    run(async () => {
      try {
        const saved = id
          ? await api(`/wishes/${id}`, { method: "PATCH", body: d })
          : await api("/wishes", { method: "POST", body: d });
        editingId = null;
        try {
          if (remoteImage) await api(`/wishes/${saved.id}/image-from-url`, { method: "POST", body: { url: remoteImage } });
          for (let i = 0; i < files.length; i++) {
            btn.textContent = `Subiendo foto ${i + 1} de ${files.length}...`;
            await apiUpload(`/wishes/${saved.id}/images`, files[i]);
          }
        } catch (e) {
          throw new Error("El deseo se guard\u00f3, pero no todas las fotos: " + e.message);
        }
        preview = null;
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
      } else if (act === "archive") {
        if (confirm("\u00bfYa no lo quer\u00e9s? Sale de tu lista y queda en Archivados, de donde lo pod\u00e9s volver a poner. "
            + "Si alguien lo hab\u00eda reservado, le avisamos para que no lo compre (vos no vas a saber qui\u00e9n).")) {
          run(() => api(`/wishes/${id}/archive`, { method: "POST" }), "Lo sacamos de tu lista");
        }
      } else if (act === "restore") {
        showArchived = true;
        run(() => api(`/wishes/${id}/restore`, { method: "POST" }), "Volvi\u00f3 a tu lista, arriba de todo");
      } else if (act === "delete") {
        if (confirm("\u00bfEliminar este deseo? No se puede deshacer. Si quer\u00e9s poder recuperarlo, us\u00e1 \u201cYa no lo quiero\u201d.")) {
          run(() => api(`/wishes/${id}`, { method: "DELETE" }), "Eliminado");
        }
      }
    });
  });
}

function bindMineExtras() {
  view.querySelectorAll("button[data-cover]").forEach(b => b.addEventListener("click", () =>
    run(() => api(`/wishes/${editingId}/images/${b.dataset.cover}/cover`, { method: "POST" }), "Portada cambiada")));
  view.querySelectorAll("button[data-rmimg]").forEach(b => b.addEventListener("click", () => {
    if (confirm("\u00bfQuitar esta foto?")) {
      run(() => api(`/wishes/${editingId}/images/${b.dataset.rmimg}`, { method: "DELETE" }), "Foto quitada");
    }
  }));
  const det = view.querySelector("details.archived");
  if (det) det.addEventListener("toggle", () => { showArchived = det.open; });

  const list = document.getElementById("myWishes");
  if (list && window.Sortable && list.querySelectorAll(".sortable").length > 1) {
    Sortable.create(list, {
      handle: ".drag-handle",
      draggable: ".sortable",
      animation: 150,
      ghostClass: "drag-ghost",
      chosenClass: "drag-chosen",
      // modo propio (no el drag nativo del navegador): igual con mouse y con el dedo
      forceFallback: true,
      fallbackTolerance: 3,
      scroll: true,
      bubbleScroll: true,
      onEnd: async (ev) => {
        if (ev.oldIndex === ev.newIndex) return;
        const ids = Array.from(list.querySelectorAll(".sortable")).map(el => Number(el.dataset.id));
        try {
          await api("/wishes/order", { method: "PUT", body: { ids } });
          toast("Orden guardado");
        } catch (e) {
          toast(e.message, true);
          route();
        }
      },
    });
  }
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
  const urls = (w.images && w.images.length ? w.images.map(i => i.url) : [w.image_url]);
  return `<a href="${esc(w.image_url)}" class="thumb" data-gallery="${esc(JSON.stringify(urls))}" aria-label="Ver fotos de ${esc(w.title)}">
    <img src="${esc(w.image_url)}" alt="${esc(w.title)}" loading="lazy">
    ${urls.length > 1 ? `<span class="thumb-count">${urls.length} fotos</span>` : ""}</a>`;
}

// ---------- galeria (lightbox) ----------
const lightbox = { urls: [], i: 0 };

function lbShow(i) {
  const lb = document.getElementById("lightbox");
  lightbox.i = (i + lightbox.urls.length) % lightbox.urls.length;
  lb.querySelector("img").src = lightbox.urls[lightbox.i];
  const many = lightbox.urls.length > 1;
  lb.querySelector(".lb-count").textContent = many ? `${lightbox.i + 1} / ${lightbox.urls.length}` : "";
  lb.querySelector(".lb-prev").classList.toggle("hidden", !many);
  lb.querySelector(".lb-next").classList.toggle("hidden", !many);
}

function lbOpen(urls, i) {
  lightbox.urls = urls;
  document.getElementById("lightbox").classList.remove("hidden");
  document.body.classList.add("noscroll");
  lbShow(i || 0);
}

function lbClose() {
  document.getElementById("lightbox").classList.add("hidden");
  document.body.classList.remove("noscroll");
}

function bindLightbox() {
  const lb = document.getElementById("lightbox");
  document.addEventListener("click", (ev) => {
    const a = ev.target.closest("[data-gallery]");
    if (!a) return;
    ev.preventDefault();
    try { lbOpen(JSON.parse(a.dataset.gallery), 0); } catch (e) { window.open(a.href, "_blank"); }
  });
  lb.querySelector(".lb-close").addEventListener("click", lbClose);
  lb.querySelector(".lb-prev").addEventListener("click", () => lbShow(lightbox.i - 1));
  lb.querySelector(".lb-next").addEventListener("click", () => lbShow(lightbox.i + 1));
  lb.addEventListener("click", (ev) => { if (ev.target === lb) lbClose(); });
  document.addEventListener("keydown", (ev) => {
    if (lb.classList.contains("hidden")) return;
    if (ev.key === "Escape") lbClose();
    else if (ev.key === "ArrowLeft") lbShow(lightbox.i - 1);
    else if (ev.key === "ArrowRight") lbShow(lightbox.i + 1);
  });
  // deslizar con el dedo
  let x0 = null;
  lb.addEventListener("pointerdown", (ev) => { x0 = ev.clientX; });
  lb.addEventListener("pointerup", (ev) => {
    if (x0 === null || lightbox.urls.length < 2) return;
    const dx = ev.clientX - x0;
    x0 = null;
    if (Math.abs(dx) > 50) lbShow(lightbox.i + (dx < 0 ? 1 : -1));
  });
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

function personRow(u, actions) {
  return `
    <div class="item person">
      ${avatarHtml(u, 44)}
      <div class="main">
        <div class="title"><a href="#/u/${encodeURIComponent(u.username)}">${esc(u.display_name)}</a></div>
        <div class="meta">@${esc(u.username)}</div>
      </div>
      <div class="actions">${actions}</div>
    </div>`;
}

async function renderFollowing() {
  const [following, followers, requests] = await Promise.all([
    api("/following"), api("/me/followers"), api("/me/follow-requests"),
  ]);
  if (me.pending_requests !== requests.length) {
    me.pending_requests = requests.length;
    updateTopbar("following");
  }

  view.innerHTML = `
    <h1>Personas</h1>
    <p class="sub">Busc\u00e1 por usuario o nombre y seguilos para tener sus listas a mano.</p>

    ${requests.length ? `
    <h2>Solicitudes para seguirte (${requests.length})</h2>
    <div class="list" style="margin-bottom:20px">
      ${requests.map(u => personRow(u, `
        <button data-accept="${esc(u.username)}">Aceptar</button>
        <button class="link" data-reject="${esc(u.username)}">Rechazar</button>`)).join("")}
    </div>` : ""}

    <form id="searchForm" class="search">
      <input name="q" placeholder="Nombre o @usuario" minlength="2" required autocapitalize="none">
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
    </div>

    <h2>Te siguen (${followers.length})</h2>
    <div class="list">
      ${followers.length === 0 ? `<div class="empty">Todav\u00eda no te sigue nadie. Compart\u00ed tu link desde Mi lista.</div>`
        : followers.map(u => personRow(u, `<button class="link" data-rmfollower="${esc(u.username)}">Quitar</button>`)).join("")}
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
            ${personSignals(u)}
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
  view.querySelectorAll("button[data-accept]").forEach(b => b.addEventListener("click", () =>
    run(() => api(`/me/follow-requests/${encodeURIComponent(b.dataset.accept)}/accept`, { method: "POST" }), "Aceptada")));
  view.querySelectorAll("button[data-reject]").forEach(b => b.addEventListener("click", () =>
    run(() => api(`/me/follow-requests/${encodeURIComponent(b.dataset.reject)}`, { method: "DELETE" }), "Rechazada")));
  view.querySelectorAll("button[data-rmfollower]").forEach(b => b.addEventListener("click", () => {
    if (confirm(`\u00bfSacar a @${b.dataset.rmfollower} de tus seguidores?` + (me.privacy === "private" ? " Va a dejar de ver tu lista." : ""))) {
      run(() => api(`/me/followers/${encodeURIComponent(b.dataset.rmfollower)}`, { method: "DELETE" }), "Listo");
    }
  }));
}

async function renderUser(username, params) {
  if (username === me.username) { location.hash = "#/mine"; return; }
  const maxRaw = params ? params.get("max") : null;
  const max = maxRaw !== null && maxRaw !== "" && !isNaN(Number(maxRaw)) ? Number(maxRaw) : null;
  const user = await api(`/users/${encodeURIComponent(username)}`);
  if (!user.can_view) {
    renderLockedUser(user);
    return;
  }
  const wishes = await api(`/users/${encodeURIComponent(username)}/wishes`);
  const isFollowing = user.follow_status === "accepted";
  const shown = max === null ? wishes : wishes.filter(w => w.price_estimate == null || Number(w.price_estimate) <= max);
  const hidden = wishes.length - shown.length;

  view.innerHTML = `
    <div class="user-head">
      ${avatarHtml(user, 64)}
      <div>
        <h1>${esc(user.display_name)}</h1>
        <p class="sub">${user.is_managed ? "" : "@" + esc(user.username) + " \u00b7 "}
          ${isFollowing
            ? `<button class="link" id="toggleFollow">Dejar de seguir</button>`
            : `<button class="link" id="toggleFollow">Seguir</button>`}
          ${user.birthday ? ` \u00b7 cumple el ${fBirthday(user.birthday)}` : ""}
        </p>
        ${profileExtras(user)}
      </div>
    </div>
    ${sizesCard(user.sizes, user.display_name)}
    ${wishes.length ? `
    <form class="budget-filter" id="budgetForm">
      <label>Mostrar hasta $
        <input name="max" type="number" min="0" step="1" value="${max === null ? "" : max}" placeholder="sin tope">
      </label>
      <button type="submit" class="secondary">Filtrar</button>
      ${max !== null ? `<button type="button" class="link" id="clearBudget">Ver todo</button>` : ""}
      ${max !== null ? `<span class="meta">${shown.length} de ${wishes.length}${hidden ? ` \u00b7 ${hidden} m\u00e1s caro${hidden === 1 ? "" : "s"}` : ""}. Los que no tienen precio se muestran igual.</span>` : ""}
    </form>` : ""}
    <div class="list">
      ${wishes.length === 0 ? `<div class="empty">No tiene deseos cargados.</div>`
        : shown.length === 0 ? `<div class="empty">Nada por debajo de ${money(max)}. <a href="#/u/${encodeURIComponent(user.username)}">Ver todo</a></div>`
        : shown.map(w => `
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

  document.getElementById("toggleFollow").addEventListener("click", () => {
    if (isFollowing && user.private && !confirm("Es una cuenta privada: si dej\u00e1s de seguirla, vas a tener que pedir de nuevo para ver su lista. \u00bfSeguro?")) return;
    run(() => api(`/users/${encodeURIComponent(user.username)}/follow`, { method: isFollowing ? "DELETE" : "POST" }));
  });

  const base = "#/u/" + encodeURIComponent(user.username);
  const bf = document.getElementById("budgetForm");
  if (bf) bf.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const v = ev.target.max.value.trim();
    location.replace(v === "" ? base : base + "?max=" + encodeURIComponent(v));
  });
  const cb = document.getElementById("clearBudget");
  if (cb) cb.addEventListener("click", () => location.replace(base));

  bindReservationButtons();
}

function profileExtras(user) {
  const parts = [];
  if (user.is_managed && user.managed_by.length) {
    parts.push(`<div class="meta">Lista administrada por ${user.managed_by.map(m =>
      `<a href="#/u/${encodeURIComponent(m.username)}">${esc(m.display_name)}</a>`).join(", ")}
      ${user.i_manage ? "" : " \u00b7 si reserv\u00e1s algo, quien la administra lo va a ver"}</div>`);
  }
  if (user.i_manage) parts.push(`<div style="margin-top:6px"><a class="button secondary" href="#/lista/${encodeURIComponent(user.username)}">Editar esta lista</a></div>`);
  if (user.managed_lists && user.managed_lists.length) {
    parts.push(`<div class="meta managed-links">Tambi\u00e9n administra: ${user.managed_lists.map(m =>
      `<a href="#/u/${encodeURIComponent(m.username)}">${avatarHtml(m, 18)} ${esc(m.display_name)}</a>`).join(" ")}</div>`);
  }
  return parts.join("");
}

function renderLockedUser(user) {
  const pending = user.follow_status === "pending";
  view.innerHTML = `
    <div class="user-head">
      ${avatarHtml(user, 64)}
      <div>
        <h1>${esc(user.display_name)}</h1>
        <p class="sub">${user.is_managed ? "" : "@" + esc(user.username)}${user.follows_me ? ` \u00b7 <span class="badge">Te sigue</span>` : ""}</p>
        ${profileExtras(user)}
      </div>
    </div>
    <div class="card locked">
      <div class="title">\ud83d\udd12 Cuenta privada</div>
      <p class="meta">${pending
        ? "Ya le pediste seguirla. Cuando te acepte vas a ver su lista ac\u00e1."
        : "Para ver su lista ped\u00ed seguirla, o que te pase su link."}</p>
      <div class="actions">
        ${pending
          ? `<span class="badge warn">Solicitud enviada</span> <button class="link" id="cancelReq">Cancelar solicitud</button>`
          : `<button id="askFollow">Solicitar seguir</button>`}
      </div>
    </div>`;
  const ask = document.getElementById("askFollow");
  if (ask) ask.addEventListener("click", () =>
    run(() => api(`/users/${encodeURIComponent(user.username)}/follow`, { method: "POST" }), "Solicitud enviada"));
  const cancel = document.getElementById("cancelReq");
  if (cancel) cancel.addEventListener("click", () =>
    run(() => api(`/users/${encodeURIComponent(user.username)}/follow`, { method: "DELETE" }), "Solicitud cancelada"));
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
  const [meNow, mySizes] = await Promise.all([api("/me"), api("/me/sizes")]);
  me = meNow;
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
    </div>

    <h2>Datos y privacidad</h2>
    <div class="card">
      <form id="profileForm" class="grid">
        <label>Nombre para mostrar
          <input name="display_name" required maxlength="100" value="${esc(me.display_name)}">
        </label>
        <label>Cumplea\u00f1os (opcional)
          <input name="birthday" type="date" value="${esc(me.birthday || "")}">
        </label>
        <label class="full check">
          <input type="checkbox" name="notify_email" ${me.notify_email ? "checked" : ""}>
          <span><b>Recibir avisos por mail</b> a ${esc(me.email)}: resultado del amigo invisible y reservas a punto de vencer.
          Los mails para recuperar la contrase\u00f1a llegan siempre.</span>
        </label>
        <fieldset class="full privacy-choice">
          <legend>\u00bfQui\u00e9n puede ver tu lista?</legend>
          <label class="check"><input type="radio" name="privacy" value="public" ${me.privacy === "public" ? "checked" : ""}>
            <span><b>P\u00fablica.</b> Cualquiera con tu link la ve, sin cuenta. Ideal para WhatsApp.</span></label>
          <label class="check"><input type="radio" name="privacy" value="registered" ${me.privacy === "registered" ? "checked" : ""}>
            <span><b>Solo usuarios registrados.</b> Te encuentran por tu nombre o tu @usuario.</span></label>
          <label class="check"><input type="radio" name="privacy" value="private" ${me.privacy === "private" ? "checked" : ""}>
            <span><b>Privada.</b> No aparec\u00e9s en la b\u00fasqueda. La ven quienes aprob\u00e1s y quien tenga tu link secreto.</span></label>
          <div class="meta">Si pas\u00e1s a privada, los que ya te siguen siguen viendo tu lista. Si la abr\u00eds, las solicitudes pendientes quedan aceptadas.</div>
        </fieldset>
        <div class="full actions"><button type="submit">Guardar</button></div>
      </form>
    </div>

    <h2>Talles y medidas</h2>
    <p class="sub">As\u00ed quien te regala ropa o calzado no tiene que preguntar.</p>
    <div class="card">${sizesEditorHtml(mySizes, "tus talles")}</div>`;
  bindSizesForm();

  document.getElementById("profileForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = ev.target;
    const body = {
      display_name: f.display_name.value.trim(),
      privacy: f.querySelector('input[name="privacy"]:checked').value,
      notify_email: f.notify_email.checked,
    };
    if (f.birthday.value) body.birthday = f.birthday.value; else body.clear_birthday = true;
    run(async () => { me = await api("/me", { method: "PATCH", body }); }, "Guardado");
  });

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
            ${r.wish_removed ? `<div class="notice">${esc(r.owner.display_name)} lo sac\u00f3 de su lista despu\u00e9s de que lo compraste. No sabe que fuiste vos.</div>` : ""}
          </div>
          <div class="actions">${r.wish_removed ? "" : wishActions(w)}</div>
        </div>`;
      }).join("")}
    </div>`;
  bindReservationButtons();
}


// ---------- listas administradas ----------

const MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];

function fBirthday(d) {
  const [, m, day] = String(d).split("-").map(Number);
  return `${day} de ${MONTHS[m - 1]}`;
}

function ago(v) {
  const days = Math.floor((Date.now() - new Date(v).getTime()) / 86400000);
  if (days < 1) return "hoy";
  if (days < 30) return days === 1 ? "hace 1 d\u00eda" : `hace ${days} d\u00edas`;
  const months = Math.floor(days / 30);
  if (months < 12) return months === 1 ? "hace 1 mes" : `hace ${months} meses`;
  const years = Math.floor(months / 12);
  return years === 1 ? "hace 1 a\u00f1o" : `hace ${years} a\u00f1os`;
}

function listSwitcher(managed) {
  const chip = (href, u, label, active) =>
    `<a href="${href}" class="chip ${active ? "active" : ""}">${avatarHtml(u, 22)} ${esc(label)}</a>`;
  return `
    <div class="list-switch">
      ${chip("#/mine", me, "Mi lista", !actingAs)}
      ${managed.lists.map(l => chip("#/lista/" + encodeURIComponent(l.username), l, l.display_name, actingAs === l.username)).join("")}
      <button type="button" class="chip add" id="newListBtn">+ Lista para otra persona</button>
    </div>
    ${managed.invites.map(i => `
    <div class="card invite">
      <div>${i.invited_by ? `<b>${esc(i.invited_by.display_name)}</b> te invit\u00f3` : "Te invitaron"} a administrar la lista de <b>${esc(i.list.display_name)}</b>.</div>
      <div class="actions">
        <button data-accept-inv="${esc(i.list.username)}">Aceptar</button>
        <button class="link" data-reject-inv="${esc(i.list.username)}">Rechazar</button>
      </div>
    </div>`).join("")}
    <div id="newListBox"></div>`;
}

function bindListSwitcher() {
  view.querySelectorAll("button[data-accept-inv]").forEach(b => b.addEventListener("click", () => {
    const u = b.dataset.acceptInv;
    run(async () => {
      await api(`/managed-invites/${encodeURIComponent(u)}/accept`, { method: "POST" });
      location.hash = "#/lista/" + encodeURIComponent(u);
    }, "Listo, ya la administr\u00e1s");
  }));
  view.querySelectorAll("button[data-reject-inv]").forEach(b => b.addEventListener("click", () =>
    run(() => api(`/managed-invites/${encodeURIComponent(b.dataset.rejectInv)}`, { method: "DELETE" }), "Invitaci\u00f3n rechazada")));
  const btn = document.getElementById("newListBtn");
  if (!btn) return;
  btn.addEventListener("click", () => {
    const box = document.getElementById("newListBox");
    if (box.innerHTML) { box.innerHTML = ""; return; }
    box.innerHTML = `
      <div class="card">
        <div class="title">Lista para otra persona</div>
        <p class="meta">Para alguien que no usa Concedido: un hijo, la abuela, una mascota. La administr\u00e1s vos
          (y quien invites), y ac\u00e1 s\u00ed vas a ver qui\u00e9n reserv\u00f3 cada cosa.</p>
        <form id="newListForm" class="grid">
          <label>Nombre <input name="display_name" required maxlength="100" placeholder="ej: Tomi"></label>
          <label>Cumplea\u00f1os (opcional) <input name="birthday" type="date"></label>
          <fieldset class="full privacy-choice">
            <legend>\u00bfQui\u00e9n puede verla?</legend>
            <label class="check"><input type="radio" name="privacy" value="private" checked>
              <span><b>Privada.</b> Quien tenga su link secreto y quienes aprueben. Recomendado para chicos.</span></label>
            <label class="check"><input type="radio" name="privacy" value="registered">
              <span><b>Solo usuarios registrados</b> que la vean en tu perfil o tengan el link.</span></label>
            <label class="check"><input type="radio" name="privacy" value="public">
              <span><b>P\u00fablica.</b> Cualquiera con el link, sin cuenta.</span></label>
          </fieldset>
          <div class="full actions"><button type="submit">Crear lista</button></div>
        </form>
      </div>`;
    box.querySelector("input[name=display_name]").focus();
    document.getElementById("newListForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const f = ev.target;
      const body = { display_name: f.display_name.value.trim(), privacy: f.querySelector("input[name=privacy]:checked").value };
      if (f.birthday.value) body.birthday = f.birthday.value;
      try {
        const saved = actingAs;
        actingAs = null;
        const l = await api("/managed", { method: "POST", body });
        actingAs = saved;
        location.hash = "#/lista/" + encodeURIComponent(l.username);
        toast("Lista creada. Carg\u00e1 sus deseos ac\u00e1.");
      } catch (e) { toast(e.message, true); }
    });
  });
}

const SIZE_FIELDS = [
  ["remera", "Remera / camisa", "ej: M"],
  ["pantalon", "Pantal\u00f3n", "ej: 42 o 32x32"],
  ["calzado", "Calzado", "ej: 40 (26 cm)"],
  ["campera", "Campera / buzo", "ej: L"],
  ["ropa_interior", "Ropa interior", "ej: M"],
  ["anillo", "Anillo", "ej: 16"],
];

function sizeLabel(key) {
  const f = SIZE_FIELDS.find(x => x[0] === key);
  return f ? f[1] : "Otros";
}

function sizesEditorHtml(data, whose) {
  const cur = Object.fromEntries((data.sizes || []).map(s => [s.key, s]));
  return `
    <form id="sizesForm" class="grid">
      ${SIZE_FIELDS.map(([k, label, ph]) => `
      <label>${label}${cur[k] ? ` <span class="meta">\u00b7 ${ago(cur[k].updated_at)}</span>` : ""}
        <input name="${k}" maxlength="60" placeholder="${ph}" value="${esc(cur[k] ? cur[k].value : "")}">
      </label>`).join("")}
      <label class="full">Otros datos${cur.otros ? ` <span class="meta">\u00b7 ${ago(cur.otros.updated_at)}</span>` : ""}
        <textarea name="otros" maxlength="300" rows="2" placeholder="Colores que le gustan, marcas, alergias...">${esc(cur.otros ? cur.otros.value : "")}</textarea>
      </label>
      <fieldset class="full privacy-choice">
        <legend>\u00bfQui\u00e9n ve ${whose}?</legend>
        <label class="check"><input type="radio" name="visibility" value="members" ${data.visibility !== "list" ? "checked" : ""}>
          <span><b>Solo usuarios con cuenta</b> que pueden ver la lista (no aparecen en el link p\u00fablico sin cuenta).</span></label>
        <label class="check"><input type="radio" name="visibility" value="list" ${data.visibility === "list" ? "checked" : ""}>
          <span><b>Igual que la lista</b>: si es p\u00fablica, los ve cualquiera con el link.</span></label>
      </fieldset>
      <div class="full actions"><button type="submit">Guardar talles</button></div>
    </form>`;
}

function bindSizesForm() {
  const f = document.getElementById("sizesForm");
  if (!f) return;
  f.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const sizes = {};
    SIZE_FIELDS.forEach(([k]) => { sizes[k] = f[k].value.trim(); });
    sizes.otros = f.otros.value.trim();
    const visibility = f.querySelector("input[name=visibility]:checked").value;
    run(() => api("/me/sizes", { method: "PUT", body: { sizes, visibility } }), "Talles guardados");
  });
}

function sizesCard(sizes, name) {
  if (!sizes || !sizes.length) return "";
  return `
    <div class="card sizes-card">
      <div class="title">Talles y medidas de ${esc(name)}</div>
      <div class="sizes-grid">
        ${sizes.map(s => `
        <div class="size ${s.key === "otros" ? "wide" : ""}">
          <span class="meta">${sizeLabel(s.key)}</span>
          <b>${esc(s.value)}</b>
          <span class="ago">${ago(s.updated_at)}</span>
        </div>`).join("")}
      </div>
    </div>`;
}

function managedSettingsHtml(L, sizes, requests) {
  return `
    <details class="card settings" id="mgSettings" ${showSettings ? "open" : ""}>
      <summary>Ajustes de la lista de ${esc(L.display_name)}</summary>

      <div class="profile" style="margin:14px 0">
        ${avatarHtml(L, 72)}
        <div class="actions">
          <label class="button secondary">${L.avatar_url ? "Cambiar foto" : "Subir foto"}
            <input type="file" id="mgAvatar" accept="image/jpeg,image/png,image/webp,image/gif" hidden></label>
          ${L.avatar_url ? `<button class="link" id="mgRmAvatar">Quitar foto</button>` : ""}
        </div>
      </div>

      <form id="mgForm" class="grid">
        <label>Nombre <input name="display_name" required maxlength="100" value="${esc(L.display_name)}"></label>
        <label>Cumplea\u00f1os <input name="birthday" type="date" value="${esc(L.birthday || "")}"></label>
        <fieldset class="full privacy-choice">
          <legend>\u00bfQui\u00e9n puede verla?</legend>
          ${[["private", "Privada.", "Quien tenga su link secreto y quienes aprueben."],
             ["registered", "Solo usuarios registrados", "que la vean en tu perfil o tengan el link."],
             ["public", "P\u00fablica.", "Cualquiera con el link, sin cuenta."]].map(([v, b, s]) => `
          <label class="check"><input type="radio" name="privacy" value="${v}" ${L.privacy === v ? "checked" : ""}>
            <span><b>${b}</b> ${s}</span></label>`).join("")}
        </fieldset>
        <div class="full actions"><button type="submit">Guardar</button></div>
      </form>

      ${requests.length ? `
      <h3>Piden seguir esta lista (${requests.length})</h3>
      <div class="list">
        ${requests.map(u => personRow(u, `
          <button data-mg-accept="${esc(u.username)}">Aceptar</button>
          <button class="link" data-mg-reject="${esc(u.username)}">Rechazar</button>`)).join("")}
      </div>` : ""}

      <h3>Talles y medidas</h3>
      ${sizesEditorHtml(sizes || {}, "sus talles")}

      <h3>Qui\u00e9nes la administran</h3>
      <div class="list">
        ${L.managers.map(m => personRow(m, m.username === me.username ? `<span class="meta">vos</span>`
          : `<button class="link" data-rm-manager="${esc(m.username)}">Quitar</button>`)).join("")}
      </div>
      <form id="inviteForm" class="toolbar" style="margin-top:10px">
        <input name="username" placeholder="@usuario para invitar" required autocapitalize="none">
        <button type="submit" class="secondary">Invitar</button>
      </form>
      <p class="meta">Le llega la invitaci\u00f3n en Mi lista. Puede editar todo igual que vos y ver las reservas.</p>

      <div class="danger-zone">
        ${L.managers.length > 1 ? `<button class="link" id="leaveList">Dejar de administrarla</button>` : ""}
        <button class="danger" id="deleteList">Eliminar esta lista</button>
      </div>
    </details>`;
}

function bindManagedSettings(L) {
  const det = document.getElementById("mgSettings");
  det.addEventListener("toggle", () => { showSettings = det.open; });
  const base = `/managed/${encodeURIComponent(L.username)}`;
  document.getElementById("mgForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = ev.target;
    const body = { display_name: f.display_name.value.trim(), privacy: f.querySelector("input[name=privacy]:checked").value };
    if (f.birthday.value) body.birthday = f.birthday.value; else body.clear_birthday = true;
    run(() => api(base, { method: "PATCH", body }), "Guardado");
  });
  document.getElementById("mgAvatar").addEventListener("change", (ev) => {
    const file = ev.target.files[0];
    if (file) run(() => apiUpload("/me/avatar", file), "Foto actualizada");
  });
  const rm = document.getElementById("mgRmAvatar");
  if (rm) rm.addEventListener("click", () => run(() => api("/me/avatar", { method: "DELETE" }), "Foto quitada"));
  bindSizesForm();
  view.querySelectorAll("button[data-mg-accept]").forEach(b => b.addEventListener("click", () =>
    run(() => api(`/me/follow-requests/${encodeURIComponent(b.dataset.mgAccept)}/accept`, { method: "POST" }), "Aceptada")));
  view.querySelectorAll("button[data-mg-reject]").forEach(b => b.addEventListener("click", () =>
    run(() => api(`/me/follow-requests/${encodeURIComponent(b.dataset.mgReject)}`, { method: "DELETE" }), "Rechazada")));
  document.getElementById("inviteForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const u = ev.target.username.value.trim().replace(/^@/, "");
    run(() => api(`${base}/managers`, { method: "POST", body: { username: u } }), `Invitaci\u00f3n enviada a @${u}`);
  });
  view.querySelectorAll("button[data-rm-manager]").forEach(b => b.addEventListener("click", () => {
    if (confirm(`\u00bfSacar a @${b.dataset.rmManager} de los administradores?`)) {
      run(() => api(`${base}/managers/${encodeURIComponent(b.dataset.rmManager)}`, { method: "DELETE" }), "Listo");
    }
  }));
  const leave = document.getElementById("leaveList");
  if (leave) leave.addEventListener("click", () => {
    if (confirm(`\u00bfDejar de administrar la lista de ${L.display_name}? La siguen manejando los dem\u00e1s.`)) {
      run(async () => {
        await api(`${base}/managers/${encodeURIComponent(me.username)}`, { method: "DELETE" });
        location.hash = "#/mine";
      }, "Listo");
    }
  });
  document.getElementById("deleteList").addEventListener("click", () => {
    const typed = prompt(`Eliminar la lista de ${L.display_name} con todos sus deseos y fotos. No se puede deshacer.\\n\\nEscrib\u00ed ${L.display_name} para confirmar:`);
    if (typed === null) return;
    if (typed.trim().toLowerCase() !== L.display_name.trim().toLowerCase()) { toast("El nombre no coincide", true); return; }
    run(async () => {
      await api(base, { method: "DELETE" });
      showSettings = false;
      location.hash = "#/mine";
    }, "Lista eliminada");
  });
}

// ---------- compartir ----------

let myShare = null;

function shareOwner() {
  return actingList || me;
}

function shareUrl() {
  return (myShare && myShare.url) || (location.origin + "/l/" + encodeURIComponent(shareOwner().username));
}

function shareText(url) {
  return actingList
    ? `Mir\u00e1 la lista de deseos de ${actingList.display_name}: ${url}`
    : "Mir\u00e1 mi lista de deseos: " + url;
}

function shareBox() {
  const o = shareOwner();
  if (o.privacy === "private") {
    const url = shareUrl();
    const text = shareText(url);
    return `<div class="card share">
    <div class="share-row">
      <div class="main">
        <div class="title">${actingList ? "Link secreto de la lista de " + esc(o.display_name) : "Tu link secreto"}</div>
        <div class="meta">${actingList ? "La lista es privada." : "Tu cuenta es privada."} Quien tenga este link la ve sin cuenta, y si entra queda
          sigui\u00e9ndola sin pedir permiso. Mandalo solo a quien quieras.</div>
        <div class="share-url"><code>${esc(url)}</code></div>
      </div>
      <div class="actions">
        <a class="button" href="https://wa.me/?text=${encodeURIComponent(text)}" target="_blank" rel="noopener">WhatsApp</a>
        <button class="secondary" type="button" id="copyLink">Copiar link</button>
        ${navigator.share ? `<button class="secondary" type="button" id="nativeShare">Compartir...</button>` : ""}
        <button class="link" type="button" id="rotateLink">Generar uno nuevo</button>
      </div>
    </div>
  </div>`;
  }
  if (!o.list_public) {
    return actingList
      ? `<div class="card share">
      <div class="meta">Solo la ven usuarios registrados que tengan el link <b>${esc(location.origin)}/#/u/${esc(o.username)}</b>
      o la vean en tu perfil. Cambi\u00e1 la privacidad en <b>Ajustes</b> (abajo) para compartirla con un link.</div>
    </div>`
      : `<div class="card share">
      <div class="meta">Tu lista es privada: solo la ven usuarios registrados que te buscan por <b>@${esc(me.username)}</b>.
      <a href="#/profile">Hacela p\u00fablica</a> para compartirla con un link.</div>
    </div>`;
  }
  const url = shareUrl();
  const text = shareText(url);
  return `<div class="card share">
    <div class="share-row">
      <div class="main">
        <div class="title">${actingList ? "Compart\u00ed la lista de " + esc(o.display_name) : "Compart\u00ed tu lista"}</div>
        <div class="share-url"><code>${esc(url)}</code></div>
      </div>
      <div class="actions">
        <a class="button" href="https://wa.me/?text=${encodeURIComponent(text)}" target="_blank" rel="noopener">WhatsApp</a>
        <button class="secondary" type="button" id="copyLink">Copiar link</button>
        ${navigator.share ? `<button class="secondary" type="button" id="nativeShare">Compartir...</button>` : ""}
      </div>
    </div>
  </div>`;
}

function bindShareBox() {
  const rot = document.getElementById("rotateLink");
  if (rot) rot.addEventListener("click", () => {
    if (confirm("\u00bfGenerar un link nuevo? El anterior deja de funcionar. Los que ya te siguen van a seguir viendo tu lista.")) {
      run(async () => { myShare = await api("/me/share-link/rotate", { method: "POST" }); }, "Listo, ese es tu link nuevo");
    }
  });
  const copy = document.getElementById("copyLink");
  if (copy) copy.addEventListener("click", async () => {
    const url = shareUrl();
    try {
      await navigator.clipboard.writeText(url);
      toast("Link copiado");
    } catch (e) {
      window.prompt("Copi\u00e1 tu link:", url);
    }
  });
  const share = document.getElementById("nativeShare");
  if (share) share.addEventListener("click", () => {
    navigator.share({ title: "Mi lista de deseos", text: "Mir\u00e1 mi lista de deseos", url: shareUrl() }).catch(() => {});
  });
}

async function renderPublic(username, k) {
  let data;
  try {
    data = await api(`/public/users/${encodeURIComponent(username)}` + (k ? "?k=" + encodeURIComponent(k) : ""));
  } catch (e) {
    view.innerHTML = `
      <div class="public-cta card">
        <div><b>Concedido</b> \u00b7 tu deseo, mi regalo</div>
        <div class="actions"><a class="button" href="#/register">Crear mi lista</a></div>
      </div>
      <div class="empty">Esta lista no existe o es privada.</div>`;
    return;
  }
  const u = data.user;
  const n = data.wishes.length;
  view.innerHTML = `
    <div class="public-cta card">
      <div><b>Concedido</b> \u00b7 cada uno arma su lista y los dem\u00e1s reservan, as\u00ed nadie repite.</div>
      <div class="actions">
        <a class="button" href="#/register" id="ctaRegister">Crear mi lista gratis</a>
        <a href="#/login" id="ctaLogin">Entrar</a>
      </div>
    </div>
    <div class="user-head">
      ${avatarHtml(u, 72)}
      <div>
        <h1>${esc(u.display_name)}</h1>
        <p class="sub">${n === 1 ? "1 deseo" : n + " deseos"}${data.birthday ? " \u00b7 cumple el " + fBirthday(data.birthday) : ""} \u00b7 eleg\u00ed algo y reservalo para que nadie lo repita</p>
        ${data.managed_by && data.managed_by.length ? `<div class="meta">Lista administrada por ${data.managed_by.map(m => esc(m.display_name)).join(", ")}</div>` : ""}
      </div>
    </div>
    ${sizesCard(data.sizes, u.display_name)}
    <div class="list">
      ${n === 0 ? `<div class="empty">Todav\u00eda no carg\u00f3 deseos.</div>` : data.wishes.map(w => `
        <div class="item">
          ${wishThumb(w)}
          <div class="main">
            ${wishTitle(w)}
            ${wishMeta(w)}
            ${w.description ? `<div class="desc">${linkify(w.description)}</div>` : ""}
          </div>
          <div class="actions">
            ${w.reserved
              ? `<span class="badge">Ya lo reserv\u00f3 alguien</span>`
              : `<button data-public-reserve="1">Reservar</button>`}
          </div>
        </div>`).join("")}
    </div>`;

  const remember = () => setPending(username, k);
  view.querySelectorAll("button[data-public-reserve]").forEach(b => b.addEventListener("click", () => {
    remember();
    location.hash = "#/register";
  }));
  document.getElementById("ctaRegister").addEventListener("click", remember);
  document.getElementById("ctaLogin").addEventListener("click", remember);
}

// ---------- autocompletar desde link ----------

let preview = null;
let previewSeq = 0;

function bindLinkPreview(form) {
  const urlInput = form.querySelector('input[name="url"]');
  const box = document.getElementById("linkPreview");
  let timer = null;

  async function run() {
    const url = urlInput.value.trim();
    if (!/^https?:\/\/\S+\.\S+/.test(url)) return;
    if (preview && preview.url === url) return;
    const seq = ++previewSeq;
    box.classList.remove("hidden");
    box.innerHTML = `<div class="meta">Buscando datos del producto...</div>`;
    try {
      const p = await api("/link-preview", { method: "POST", body: { url } });
      if (seq !== previewSeq) return;
      preview = p;
      const title = form.querySelector('input[name="title"]');
      const price = form.querySelector('input[name="price_estimate"]');
      if (p.title && !title.value.trim()) title.value = p.title;
      if (p.price != null && !price.value && (!p.currency || p.currency.toUpperCase() === "ARS")) price.value = p.price;
      const hasFile = form.querySelector('input[name="image"]').files.length > 0;
      box.innerHTML = `
        ${p.image_url ? `<img src="${esc(p.image_url)}" alt="" referrerpolicy="no-referrer">` : ""}
        <div class="main">
          <div class="title">${esc(p.title || "Sin t\u00edtulo")}</div>
          <div class="meta">${esc(p.site || "")}${p.price != null ? " \u00b7 " + esc(p.currency || "") + " " + money(p.price).replace("$\u00a0", "") : ""}</div>
          ${p.image_url ? `<label class="check"><input type="checkbox" name="use_preview_image" ${hasFile ? "" : "checked"}> Usar esta foto</label>` : ""}
        </div>`;
    } catch (e) {
      if (seq !== previewSeq) return;
      preview = null;
      box.innerHTML = `<div class="meta">No pudimos leer ese link (${esc(e.message)}). Complet\u00e1 los datos a mano.</div>`;
    }
  }

  urlInput.addEventListener("paste", () => { clearTimeout(timer); timer = setTimeout(run, 50); });
  urlInput.addEventListener("change", run);
  urlInput.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(run, 700); });
}

// ---------- amigo invisible ----------

function fday(d) {
  if (!d) return "";
  const [y, m, dd] = d.split("-");
  return `${dd}/${m}/${y}`;
}

function groupMeta(g) {
  const parts = [g.member_count === 1 ? "1 persona" : g.member_count + " personas"];
  if (g.budget_max != null) parts.push("tope " + money(g.budget_max));
  if (g.event_date) parts.push(fday(g.event_date));
  return parts.join(" \u00b7 ");
}

function receiverLink(g) {
  const u = g.my_receiver;
  let href = "#/u/" + encodeURIComponent(u.username);
  if (g.budget_max != null) href += "?max=" + encodeURIComponent(g.budget_max);
  return href;
}

function inviteUrl(code) {
  return location.origin + "/i/" + encodeURIComponent(code);
}

async function renderGroups() {
  const groups = await api("/groups");
  view.innerHTML = `
    <h1>Amigo invisible</h1>
    <p class="sub">Arm\u00e1 un grupo, mand\u00e1 el link y sorte\u00e1. Cada uno ve solo a qui\u00e9n le toc\u00f3, y su lista con el tope de precio.</p>

    <div class="card">
      <form id="groupForm" class="grid">
        <label class="full">Nombre del grupo
          <input name="name" required maxlength="100" placeholder="ej: Familia Navidad 2026">
        </label>
        <label>Tope de precio (opcional)
          <input name="budget_max" type="number" min="0" step="1" placeholder="ej: 20000">
        </label>
        <label>Fecha del intercambio (opcional)
          <input name="event_date" type="date">
        </label>
        <div class="full actions"><button type="submit">Crear grupo</button></div>
      </form>
    </div>

    <h2>Mis grupos</h2>
    <div class="list">
      ${groups.length === 0 ? `<div class="empty">Todav\u00eda no est\u00e1s en ning\u00fan grupo. Cre\u00e1 uno o pedile el link a quien lo organiza.</div>`
        : groups.map(g => `
        <a class="item group-item" href="#/g/${g.id}">
          <div class="main">
            <div class="title">${esc(g.name)} ${g.is_owner ? `<span class="badge">Organiz\u00e1s vos</span>` : ""}</div>
            <div class="meta">${groupMeta(g)}</div>
          </div>
          <div class="actions">
            ${g.status === "drawn" && g.my_receiver
              ? `<span class="meta">Te toc\u00f3</span> ${avatarHtml(g.my_receiver, 28)} <b>${esc(g.my_receiver.display_name)}</b>`
              : `<span class="badge warn">Falta sortear</span>`}
          </div>
        </a>`).join("")}
    </div>`;

  document.getElementById("groupForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    const body = {
      name: f.name.value.trim(),
      budget_max: f.budget_max.value === "" ? null : Number(f.budget_max.value),
      event_date: f.event_date.value || null,
    };
    try {
      const g = await api("/groups", { method: "POST", body });
      toast("Grupo creado. Ahora mand\u00e1 el link de invitaci\u00f3n.");
      location.hash = "#/g/" + g.id;
    } catch (e) {
      toast(e.message, true);
    }
  });
}

async function renderGroup(id) {
  const g = await api(`/groups/${id}`);
  const open = g.status === "open";
  const canDraw = g.member_count >= 3;
  const url = inviteUrl(g.invite_code);
  const waText = `Sumate al amigo invisible "${g.name}": ${url}`;

  view.innerHTML = `
    <p class="sub" style="margin-bottom:6px"><a href="#/groups">\u2190 Mis grupos</a></p>
    <h1>${esc(g.name)}</h1>
    <p class="sub">Organiza ${esc(g.owner.display_name)} \u00b7 ${groupMeta(g)}</p>

    ${!open && g.my_receiver ? `
    <div class="card result">
      <div class="meta">Te toc\u00f3 regalarle a</div>
      <div class="result-person">
        ${avatarHtml(g.my_receiver, 72)}
        <div>
          <div class="result-name">${esc(g.my_receiver.display_name)}</div>
          <div class="meta">@${esc(g.my_receiver.username)}${g.budget_max != null ? " \u00b7 tope " + money(g.budget_max) : ""}</div>
        </div>
      </div>
      <div class="actions"><a class="button" href="${receiverLink(g)}">Ver su lista${g.budget_max != null ? " hasta " + money(g.budget_max) : ""}</a></div>
      <div class="meta">Es secreto: nadie m\u00e1s ve a qui\u00e9n le toc\u00f3 a cada uno, ni siquiera quien organiza.</div>
    </div>` : ""}

    ${open ? `
    <div class="card">
      <div class="title">Invit\u00e1 al grupo</div>
      <div class="share-url"><code>${esc(url)}</code></div>
      <div class="actions" style="margin-top:10px">
        <a class="button" href="https://wa.me/?text=${encodeURIComponent(waText)}" target="_blank" rel="noopener">Mandar por WhatsApp</a>
        <button class="secondary" type="button" id="copyInvite">Copiar link</button>
        ${g.is_owner ? `<button class="link" type="button" id="newInvite">Generar otro link</button>` : ""}
      </div>
      <div class="meta" style="margin-top:8px">
        ${g.is_owner
          ? (canDraw ? "Cuando est\u00e9n todos, sorte\u00e1." : `Hacen falta al menos 3 personas para sortear (van ${g.member_count}).`)
          : "Cuando est\u00e9n todos, quien organiza hace el sorteo y te aparece ac\u00e1 a qui\u00e9n le regal\u00e1s."}
        Mientras tanto, carg\u00e1 <a href="#/mine">tu lista de deseos</a> as\u00ed saben qu\u00e9 regalarte.
      </div>
      ${g.is_owner ? `<div class="actions" style="margin-top:12px"><button id="drawBtn" ${canDraw ? "" : "disabled"}>Sortear</button></div>` : ""}
    </div>` : ""}

    <h2>Participantes (${g.member_count})</h2>
    <div class="list">
      ${g.members.map(m => `
        <div class="item person">
          ${avatarHtml(m, 40)}
          <div class="main">
            <div class="title">${m.id === me.id ? "Vos" : `<a href="#/u/${encodeURIComponent(m.username)}">${esc(m.display_name)}</a>`}
              ${m.id === g.owner.id ? `<span class="badge">Organiza</span>` : ""}</div>
            <div class="meta">@${esc(m.username)}</div>
          </div>
          <div class="actions">
            ${open && g.is_owner && m.id !== me.id ? `<button class="link" data-remove="${m.id}" data-name="${esc(m.display_name)}">Quitar</button>` : ""}
          </div>
        </div>`).join("")}
    </div>

    ${g.is_owner ? `
    <h2>Organizar</h2>
    <div class="card">
      <form id="editGroup" class="grid">
        <label class="full">Nombre <input name="name" required maxlength="100" value="${esc(g.name)}"></label>
        <label>Tope de precio <input name="budget_max" type="number" min="0" step="1" value="${g.budget_max == null ? "" : g.budget_max}" placeholder="sin tope"></label>
        <label>Fecha <input name="event_date" type="date" value="${g.event_date || ""}"></label>
        <div class="full actions">
          <button type="submit" class="secondary">Guardar cambios</button>
          ${!open ? `<button type="button" class="secondary" id="resetDraw">Rehacer sorteo</button>` : ""}
          <button type="button" class="link" id="deleteGroup">Borrar grupo</button>
        </div>
      </form>
    </div>` : (open ? `<p class="sub" style="margin-top:20px"><button class="link" id="leaveGroup">Salir del grupo</button></p>` : "")}`;

  const on = (sel, fn) => { const el = document.getElementById(sel); if (el) el.addEventListener("click", fn); };

  on("copyInvite", async () => {
    try { await navigator.clipboard.writeText(url); toast("Link copiado"); }
    catch (e) { window.prompt("Copi\u00e1 el link:", url); }
  });
  on("newInvite", () => {
    if (confirm("\u00bfGenerar otro link? El anterior deja de funcionar.")) {
      run(() => api(`/groups/${id}/new-invite`, { method: "POST" }), "Nuevo link generado");
    }
  });
  on("drawBtn", () => {
    if (confirm(`\u00bfSortear ahora? Despu\u00e9s nadie m\u00e1s se puede sumar (salvo que rehagas el sorteo).`)) {
      run(() => api(`/groups/${id}/draw`, { method: "POST" }), "\u00a1Sorteo hecho! Cada uno ya ve a qui\u00e9n le toc\u00f3.");
    }
  });
  on("resetDraw", () => {
    if (confirm("\u00bfRehacer el sorteo? Se borra el resultado actual para todos y vas a tener que sortear de nuevo. Avis\u00e1 al grupo.")) {
      run(() => api(`/groups/${id}/reset`, { method: "POST" }), "Sorteo deshecho. Pod\u00e9s sumar gente y volver a sortear.");
    }
  });
  on("deleteGroup", () => {
    if (confirm("\u00bfBorrar el grupo? Se pierde para todos.")) {
      api(`/groups/${id}`, { method: "DELETE" })
        .then(() => { toast("Grupo borrado"); location.hash = "#/groups"; })
        .catch(e => toast(e.message, true));
    }
  });
  on("leaveGroup", () => {
    if (confirm("\u00bfSalir del grupo?")) {
      api(`/groups/${id}/members/${me.id}`, { method: "DELETE" })
        .then(() => { toast("Saliste del grupo"); location.hash = "#/groups"; })
        .catch(e => toast(e.message, true));
    }
  });
  view.querySelectorAll("button[data-remove]").forEach(b => b.addEventListener("click", () => {
    if (confirm(`\u00bfQuitar a ${b.dataset.name} del grupo?`)) {
      run(() => api(`/groups/${id}/members/${b.dataset.remove}`, { method: "DELETE" }), "Listo");
    }
  }));
  const ef = document.getElementById("editGroup");
  if (ef) ef.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = ev.target;
    run(() => api(`/groups/${id}`, { method: "PATCH", body: {
      name: f.name.value.trim(),
      budget_max: f.budget_max.value === "" ? null : Number(f.budget_max.value),
      event_date: f.event_date.value || null,
    } }), "Guardado");
  });
}

async function renderInvite(code) {
  let info;
  try {
    info = await api(`/invites/${encodeURIComponent(code)}`);
  } catch (e) {
    view.innerHTML = `<div class="empty">Esta invitaci\u00f3n no existe o ya no es v\u00e1lida. Pedile el link nuevo a quien organiza.</div>`;
    return;
  }
  const details = [];
  if (info.budget_max != null) details.push("Tope: <b>" + money(info.budget_max) + "</b>");
  if (info.event_date) details.push("Fecha: <b>" + fday(info.event_date) + "</b>");
  details.push(info.member_count === 1 ? "1 persona anotada" : info.member_count + " personas anotadas");
  const drawn = info.status !== "open";

  view.innerHTML = `
    <div class="auth card invite">
      <div class="meta">Amigo invisible</div>
      <h1>${esc(info.name)}</h1>
      <div class="result-person" style="justify-content:center">
        ${avatarHtml(info.owner, 40)} <span>Organiza <b>${esc(info.owner.display_name)}</b></span>
      </div>
      <p class="sub" style="text-align:center">${details.join(" \u00b7 ")}</p>
      ${drawn
        ? `<div class="empty">Este grupo ya se sorte\u00f3. Si te quer\u00e9s sumar, pedile a quien organiza que rehaga el sorteo.</div>`
        : me
          ? `<button id="joinBtn" style="width:100%">Sumarme</button>`
          : `<a class="button" href="#/register" id="joinRegister" style="display:block;text-align:center">Crear cuenta y sumarme</a>
             <div class="switch">\u00bfYa ten\u00e9s cuenta? <a href="#/login" id="joinLogin">Entr\u00e1</a></div>`}
      <p class="meta" style="text-align:center;margin-top:14px">Cuando se sortee, vas a ver a qui\u00e9n le regal\u00e1s y su lista de deseos.</p>
    </div>`;

  const jb = document.getElementById("joinBtn");
  if (jb) jb.addEventListener("click", async () => {
    try {
      const g = await api(`/invites/${encodeURIComponent(code)}/join`, { method: "POST" });
      toast("Te sumaste a " + g.name);
      location.hash = "#/g/" + g.id;
    } catch (e) { toast(e.message, true); }
  });
  ["joinRegister", "joinLogin"].forEach(idn => {
    const el = document.getElementById(idn);
    if (el) el.addEventListener("click", () => setPendingJoin(code));
  });
}

function updateVerifyBanner() {
  const el = document.getElementById("verifyBanner");
  if (!me || me.email_verified) {
    el.classList.add("hidden");
    el.innerHTML = "";
    return;
  }
  el.classList.remove("hidden");
  el.innerHTML = `
    <span>Confirm\u00e1 tu mail: te mandamos un link a <b>${esc(me.email)}</b>. Revis\u00e1 tambi\u00e9n spam.</span>
    <button type="button" class="secondary" id="resendVerify">Reenviar mail</button>`;
  document.getElementById("resendVerify").addEventListener("click", async (ev) => {
    ev.target.disabled = true;
    try {
      const r = await api("/me/resend-verification", { method: "POST" });
      toast(r.detail);
    } catch (e) {
      toast(e.message, true);
      ev.target.disabled = false;
    }
  });
}

function updateTopbar(page) {
  updateVerifyBanner();
  document.getElementById("topbar").classList.remove("hidden");
  document.getElementById("whoami").textContent = "@" + me.username;
  document.getElementById("meAvatar").innerHTML = avatarHtml(me, 28);
  const pa = document.querySelector('nav a[data-route="following"]');
  if (pa) pa.innerHTML = "Personas" + (me.pending_requests ? ` <span class="count">${me.pending_requests}</span>` : "");
  document.querySelectorAll("nav a").forEach(a => {
    const r = a.dataset.route;
    a.classList.toggle("active", r === page || (page === "u" && r === "following") || (page === "lista" && r === "mine")
      || ((page === "g" || page === "i") && r === "groups"));
  });
}

// ---------- recuperar contrasena ----------

function renderForgot() {
  view.innerHTML = `
    <div class="auth card">
      <h1>Recuperar contrase\u00f1a</h1>
      <p class="sub" style="text-align:center">Pon\u00e9 el mail con el que te registraste y te mandamos un link para elegir una nueva.</p>
      <form id="forgotForm">
        <label>Email <input name="email" type="email" required autocomplete="email"></label>
        <button type="submit">Mandarme el link</button>
      </form>
      <div id="forgotDone" class="hidden"></div>
      <div class="switch"><a href="#/login">Volver a entrar</a></div>
    </div>`;
  document.getElementById("forgotForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const btn = ev.target.querySelector("button");
    btn.disabled = true;
    try {
      const r = await api("/auth/forgot", { method: "POST", body: { email: ev.target.email.value.trim() } });
      ev.target.classList.add("hidden");
      const done = document.getElementById("forgotDone");
      done.classList.remove("hidden");
      done.innerHTML = `<p class="sub" style="text-align:center">${esc(r.detail)}</p>`;
    } catch (e) {
      toast(e.message, true);
      btn.disabled = false;
    }
  });
}

function renderReset(resetToken) {
  view.innerHTML = `
    <div class="auth card">
      <h1>Nueva contrase\u00f1a</h1>
      <form id="resetForm">
        <label>Nueva contrase\u00f1a
          <input name="password" type="password" required minlength="8" maxlength="64" autocomplete="new-password">
        </label>
        <label>Repetila
          <input name="password2" type="password" required minlength="8" maxlength="64" autocomplete="new-password">
        </label>
        <button type="submit">Guardar y entrar</button>
      </form>
      <div class="switch"><a href="#/forgot">Pedir otro link</a></div>
    </div>`;
  document.getElementById("resetForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    if (f.password.value !== f.password2.value) {
      toast("Las contrase\u00f1as no coinciden", true);
      return;
    }
    try {
      const res = await api("/auth/reset", { method: "POST", body: { token: resetToken, password: f.password.value } });
      token = res.access_token;
      localStorage.setItem("token", token);
      toast("Listo, ya cambiaste tu contrase\u00f1a");
      // saca el token de la URL (y del historial); afterLogin navega a #/mine
      history.replaceState(null, "", location.pathname + "#/");
      await afterLogin();
      await route();
    } catch (e) {
      toast(e.message, true);
    }
  });
}

// ---------- confirmar mail ----------

async function renderVerify(verifyToken) {
  view.innerHTML = `<div class="auth card"><h1>Confirmando tu mail...</h1></div>`;
  try {
    await api("/auth/verify-email", { method: "POST", body: { token: verifyToken } });
    history.replaceState(null, "", location.pathname + "#/verified");
    if (me) me.email_verified = true;
    view.innerHTML = `
      <div class="auth card">
        <h1>\u00a1Mail confirmado!</h1>
        <p class="sub" style="text-align:center">Ya te pueden llegar los avisos del amigo invisible y de tus reservas.</p>
        <a class="button" href="#/${me ? "mine" : "login"}" style="display:block;text-align:center">${me ? "Ir a mi lista" : "Entrar"}</a>
      </div>`;
  } catch (e) {
    view.innerHTML = `
      <div class="auth card">
        <h1>No pudimos confirmar tu mail</h1>
        <p class="sub" style="text-align:center">${esc(e.message)}</p>
        <a class="button" href="#/${me ? "mine" : "login"}" style="display:block;text-align:center">${me ? "Ir a mi lista y pedir otro" : "Entrar"}</a>
      </div>`;
  }
}

// ---------- router ----------

async function route() {
  const hash = location.hash || "#/mine";
  const [path, query] = hash.replace(/^#\//, "").split("?");
  const parts = path.split("/");
  const page = parts[0];
  const params = new URLSearchParams(query || "");

  // Invitacion al amigo invisible: /i/<codigo>
  if (page === "i" && parts[1]) {
    if (token && !me) await loadMe();
    document.getElementById("topbar").classList.toggle("hidden", !me);
    if (me) updateTopbar(page);
    await renderInvite(decodeURIComponent(parts[1]));
    return;
  }

  // Link secreto de una cuenta privada: /s/<clave>. La clave no queda en la barra:
  // se guarda en la sesion del navegador y se muestra /l/<usuario>.
  if (page === "s" && parts[1]) {
    const k = decodeURIComponent(parts[1]);
    if (token && !me) await loadMe();
    let data = null;
    try { data = await api(`/public/s/${encodeURIComponent(k)}`); } catch (e) { /* vencido o invalido */ }
    if (!data) {
      document.getElementById("topbar").classList.toggle("hidden", !me);
      if (me) updateTopbar(page);
      view.innerHTML = `<div class="auth card"><h1>Este link ya no funciona</h1>
        <p class="sub" style="text-align:center">Puede que lo hayan cambiado por uno nuevo. Pedile a la persona que te lo vuelva a pasar.</p>
        <a class="button" href="#/${me ? "mine" : "login"}" style="display:block;text-align:center">${me ? "Ir a mi lista" : "Entrar"}</a></div>`;
      return;
    }
    const username = data.user.username;
    if (me) {
      if (username !== me.username) {
        try { await api(`/users/${encodeURIComponent(username)}/follow`, { method: "POST", body: { k } }); } catch (e) { /* nada */ }
      }
      location.replace("#/u/" + encodeURIComponent(username));
      return;
    }
    rememberSecret(username, k);
    history.replaceState(null, "", location.pathname.replace(/\/s\/[^/]+\/?$/, "/") + "#/l/" + encodeURIComponent(username));
    document.getElementById("topbar").classList.add("hidden");
    await renderPublic(username, k);
    return;
  }

  // Lista publica: /l/<usuario> (llega desde el link compartido)
  if (page === "l" && parts[1]) {
    const username = decodeURIComponent(parts[1]).toLowerCase();
    const k = params.get("k");
    if (token && !me) await loadMe();
    if (me) {
      if (k && username !== me.username) {
        try {
          await api(`/users/${encodeURIComponent(username)}/follow`, { method: "POST", body: { k } });
        } catch (e) { /* el perfil muestra lo que corresponda */ }
      }
      location.replace("#/u/" + encodeURIComponent(username));
      return;
    }
    document.getElementById("topbar").classList.add("hidden");
    await renderPublic(username, k || recallSecret(username));
    return;
  }

  // Recuperar contrasena: no requieren sesion
  if (page === "forgot") {
    document.getElementById("topbar").classList.add("hidden");
    renderForgot();
    return;
  }
  if (page === "verify" && parts[1]) {
    if (token && !me) await loadMe();
    document.getElementById("topbar").classList.add("hidden");
    document.getElementById("verifyBanner").classList.add("hidden");
    await renderVerify(decodeURIComponent(parts[1]));
    return;
  }
  if (page === "reset" && parts[1]) {
    document.getElementById("topbar").classList.add("hidden");
    renderReset(decodeURIComponent(parts[1]));
    return;
  }

  if (!token || !me) {
    if (token && !me) await loadMe();
    if (!me) {
      document.getElementById("topbar").classList.add("hidden");
      renderAuth(page === "register" ? "register" : "login");
      return;
    }
  }

  actingAs = null;
  actingList = null;
  updateTopbar(page);

  try {
    if (page === "lista" && parts[1]) {
      actingAs = decodeURIComponent(parts[1]).toLowerCase();
      await renderMine();
    }
    else if (page === "following") await renderFollowing();
    else if (page === "reservations") await renderReservations();
    else if (page === "profile") await renderProfile();
    else if (page === "verified") location.replace("#/mine");
    else if (page === "u" && parts[1]) await renderUser(decodeURIComponent(parts[1]), params);
    else if (page === "groups") await renderGroups();
    else if (page === "g" && parts[1]) await renderGroup(Number(parts[1]));
    else if (page === "login" || page === "register") location.hash = "#/mine";
    else await renderMine();
  } catch (e) {
    if (actingAs) { actingAs = null; toast(e.message, true); location.replace("#/mine"); return; }
    view.innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
}

bindLightbox();
window.addEventListener("hashchange", route);
route();
