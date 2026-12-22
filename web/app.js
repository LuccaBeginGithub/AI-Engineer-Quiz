/* Keepstack single-page client. Vanilla JS, no build step. */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const state = { token: localStorage.getItem("keepstack_token"), user: null };

// ---------- API helper ----------
async function api(path, opts = {}) {
  const headers = opts.headers || {};
  const token = state.token;
  if (token) headers["Authorization"] = "Bearer " + token;
  if (opts.json) {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.json);
    opts.method ??= "POST";
  }
  const res = await fetch(path, { ...opts, headers });
  if (res.status === 401) {
    if (token && token === state.token && !opts.signal?.aborted) logout();
    throw new Error("unauthorised");
  }
  if (!res.ok) { const t = await res.text(); throw new Error(t || res.statusText); }
  return res.headers.get("content-type")?.includes("json") ? res.json() : res;
}

function toast(msg, kind = "ok") {
  const t = $("#toast"); t.textContent = msg; t.className = "toast " + kind;
  setTimeout(() => t.classList.add("hidden"), 2600);
}
const fmtBytes = (b) => { if (!b) return "0 B"; const u = ["B","KB","MB","GB","TB"]; const i = Math.floor(Math.log(b)/Math.log(1024)); return (b/Math.pow(1024,i)).toFixed(i?1:0)+" "+u[i]; };
const esc = (s) => (s ?? "").toString().replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));

// ---------- auth ----------
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const r = await api("/api/auth/login", { json: { username: $("#login-user").value, password: $("#login-pass").value } });
    state.token = r.token; localStorage.setItem("keepstack_token", r.token);
    state.user = r.user; enterApp();
  } catch { $("#login-error").textContent = "Invalid credentials"; $("#login-error").classList.remove("hidden"); }
});
$("#btn-logout").addEventListener("click", logout);
function logout() {
  localStorage.removeItem("keepstack_token"); state.token = null; state.user = null;
  clearTimeout(searchTimer);
  libraryRequest?.abort();
  optionsRequest?.abort();
  $("#app").classList.add("hidden"); $("#login").classList.remove("hidden");
}

function enterApp() {
  $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
  $("#user-label").textContent = `${state.user.username} (${state.user.role})`;
  const isAdmin = state.user.role === "admin";
  $$(".admin-only").forEach(el => el.classList.toggle("hidden", !isAdmin));
  showView("library");
}

// ---------- navigation ----------
$$(".nav-item").forEach(btn => btn.addEventListener("click", () => showView(btn.dataset.view)));

function showView(view, { debounce = false } = {}) {
  $$(".nav-item").forEach(btn => btn.classList.toggle("active", btn.dataset.view === view));
  $$(".view").forEach(v => v.classList.add("hidden"));
  $("#view-" + view).classList.remove("hidden");
  $("#facets").classList.toggle("hidden", view !== "library");
  if (view === "library") {
    refreshLibraryOptions();
    loadLibrary({ debounce });
  }
  if (view === "collections") loadCollections();
  if (view === "dashboard") loadDashboard();
  if (view === "users") loadUsers();
  if (view === "audit") loadAudit();
}

// ---------- library / search ----------
const PAGE_SIZE = 12;
const library = {
  q: "", sort: "newest", media: "", collection: "", offset: 0,
  includeTags: new Set(), excludeTags: new Set(),
};
const libraryOptions = { collections: new Map(), media: [] };
let searchTimer;
let libraryRequest;
let optionsRequest;

$("#search").addEventListener("input", e => changeLibraryFilters({ q: e.target.value }, { debounce: true }));
$("#sort").addEventListener("change", e => changeLibraryFilters({ sort: e.target.value }));
$("#filter-collection").addEventListener("change", e => changeLibraryFilters({ collection: e.target.value }));
$("#filter-media").addEventListener("change", e => changeLibraryFilters({ media: e.target.value }));
for (const [selector, tags] of [["#include-tag", library.includeTags], ["#exclude-tag", library.excludeTags]]) {
  $(selector).addEventListener("change", e => {
    const name = e.target.value;
    e.target.value = "";
    if (name && !tags.has(name)) {
      tags.add(name);
      changeLibraryFilters();
    }
  });
}
$("#clear-filters").addEventListener("click", () => {
  library.includeTags.clear();
  library.excludeTags.clear();
  changeLibraryFilters({ q: "", media: "", collection: "" });
});
$("#retry-library").addEventListener("click", () => loadLibrary());
$("#retry-options").addEventListener("click", refreshLibraryOptions);
$("#previous-page").addEventListener("click", () => {
  library.offset -= PAGE_SIZE;
  loadLibrary();
});
$("#next-page").addEventListener("click", () => {
  library.offset += PAGE_SIZE;
  loadLibrary();
});

function changeLibraryFilters(changes, { debounce = false } = {}) {
  Object.assign(library, changes, { offset: 0 });
  renderLibraryFilters();
  if ($("#view-library").classList.contains("hidden")) showView("library", { debounce });
  else loadLibrary({ debounce });
}

function libraryParams() {
  const params = new URLSearchParams({ q: library.q, sort: library.sort });
  if (library.media) params.set("media_type", library.media);
  if (library.collection) params.set("collection_id", library.collection);
  for (const tag of library.includeTags) params.append("include_tag", tag);
  for (const tag of library.excludeTags) params.append("exclude_tag", tag);
  return params;
}

function loadLibrary({ debounce = false } = {}) {
  clearTimeout(searchTimer);
  libraryRequest?.abort();
  if (!state.token) return;
  const request = new AbortController();
  libraryRequest = request;
  const offset = library.offset;
  const params = libraryParams();
  params.set("limit", PAGE_SIZE);
  params.set("offset", offset);
  $("#grid").replaceChildren();
  $("#grid").setAttribute("aria-busy", "true");
  $("#library-error").classList.add("hidden");
  $("#result-summary").textContent = "Loading assets…";
  $("#page-number").textContent = "";
  $("#previous-page").disabled = true;
  $("#next-page").disabled = true;
  if (debounce) searchTimer = setTimeout(() => fetchLibrary(params, offset, request.signal), 250);
  else fetchLibrary(params, offset, request.signal);
}

async function fetchLibrary(params, offset, signal) {
  try {
    const data = await api("/api/assets?" + params, { signal });
    if (signal.aborted) return;
    if (offset > 0 && offset >= data.total) {
      library.offset = Math.floor(Math.max(0, data.total - 1) / PAGE_SIZE) * PAGE_SIZE;
      loadLibrary();
      return;
    }
    libraryOptions.media = data.facets.media_types.filter(item => item.value);
    renderFacets(data.facets);
    renderLibraryFilters();
    renderGrid(data.items);
    $("#result-summary").textContent = data.total === 0
      ? "0 matches. No assets match the current filters."
      : `${data.total} ${data.total === 1 ? "match" : "matches"}`;
    $("#page-number").textContent = data.total ? `Page ${offset / PAGE_SIZE + 1} of ${Math.ceil(data.total / PAGE_SIZE)}` : "";
    $("#previous-page").disabled = offset === 0;
    $("#next-page").disabled = offset + PAGE_SIZE >= data.total;
  } catch {
    if (signal.aborted) return;
    $("#result-summary").textContent = "";
    $("#library-error").classList.remove("hidden");
  } finally {
    if (!signal.aborted) $("#grid").setAttribute("aria-busy", "false");
  }
}

function setFilterOptions(selector, placeholder, options, selected = "", selectedLabel = selected) {
  const select = $(selector);
  select.replaceChildren(new Option(placeholder, ""));
  for (const [value, label] of options) select.add(new Option(label, value));
  if (selected && !Array.from(select.options).some(option => option.value === selected)) {
    select.add(new Option(selectedLabel, selected));
  }
  select.value = selected;
}

async function refreshLibraryOptions() {
  optionsRequest?.abort();
  if (!state.token) return;
  const request = new AbortController();
  optionsRequest = request;
  const { signal } = request;
  $("#options-error").classList.add("hidden");
  const [collections, tags] = await Promise.allSettled([
    api("/api/collections", { signal }), api("/api/tags", { signal }),
  ]);
  if (signal.aborted) return;
  if (collections.status === "fulfilled") {
    libraryOptions.collections = new Map(collections.value.collections.map(c => [String(c.id), c.name]));
    renderLibraryFilters();
  }
  if (tags.status === "fulfilled") {
    const names = tags.value.tags.map(t => t.name).sort((a, b) => a.localeCompare(b));
    const options = names.map(name => [name, name]);
    setFilterOptions("#include-tag", "Add required tag", options);
    setFilterOptions("#exclude-tag", "Add excluded tag", options);
  }
  $("#options-error").classList.toggle("hidden", collections.status === "fulfilled" && tags.status === "fulfilled");
}

function renderLibraryFilters() {
  if ($("#search").value !== library.q) $("#search").value = library.q;
  $("#sort").value = library.sort;
  const collectionName = libraryOptions.collections.get(library.collection) ?? `Collection #${library.collection}`;
  setFilterOptions("#filter-collection", "Any collection", libraryOptions.collections, library.collection, collectionName);
  setFilterOptions("#filter-media", "Any type", libraryOptions.media.map(item => [item.value, item.value]), library.media);
  const chips = $("#filter-chips");
  chips.replaceChildren();
  function addChip(label, clear) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chip";
    button.textContent = label;
    button.setAttribute("aria-label", `Remove ${label}`);
    button.addEventListener("click", clear);
    chips.append(button);
  }
  if (library.q.trim()) addChip(`Keyword ${library.q.trim()}`, () => changeLibraryFilters({ q: "" }));
  if (library.collection) addChip(`Collection ${collectionName}`, () => changeLibraryFilters({ collection: "" }));
  if (library.media) addChip(`Type ${library.media}`, () => changeLibraryFilters({ media: "" }));
  for (const [label, tags] of [["Includes", library.includeTags], ["Excludes", library.excludeTags]]) {
    for (const tag of tags) {
      addChip(`${label} ${tag}`, () => {
        tags.delete(tag);
        changeLibraryFilters();
      });
    }
  }
  $("#active-filters").classList.toggle("hidden", !chips.childElementCount);
}

$("#export-csv").addEventListener("click", async e => {
  const button = e.currentTarget;
  const error = $("#export-error");
  const token = state.token;
  button.disabled = true;
  button.textContent = "Exporting…";
  error.textContent = "";
  try {
    const response = await api("/api/assets/export.csv?" + libraryParams());
    const csv = await response.blob();
    if (token !== state.token) return;
    const url = URL.createObjectURL(csv);
    const link = document.createElement("a");
    link.href = url;
    link.download = "keepstack-assets.csv";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch {
    if (state.token) error.textContent = "Could not download the CSV. Try again.";
    else toast("Could not download the CSV. Sign in and try again.", "err");
  } finally {
    button.disabled = false;
    button.textContent = "Export CSV";
  }
});

function renderGrid(items) {
  $("#grid").innerHTML = items.map(a => `
    <div class="card" data-uuid="${a.uuid}">
      <img class="thumb" loading="lazy" src="/api/assets/${a.uuid}/thumb" alt="${esc(a.alt_text || a.title)}">
      <div class="meta">
        <span class="title" title="${esc(a.title)}">${esc(a.title)}</span>
        <span class="sub"><span class="badge">${a.media_type}</span><span>${fmtBytes(a.size)}</span></span>
      </div>
    </div>`).join("");
  $$("#grid .card").forEach(c => c.addEventListener("click", () => openAsset(c.dataset.uuid)));
}

function renderFacets(facets) {
  function renderOptions(selector, items, isSelected, onClick) {
    const list = $(selector);
    list.replaceChildren();
    for (const { value, count } of items) {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "facet-option";
      button.setAttribute("aria-pressed", isSelected(value));
      button.innerHTML = `<span>${esc(value)}</span><span class="count">${count}</span>`;
      button.addEventListener("click", () => onClick(value));
      item.append(button);
      list.append(item);
    }
  }
  renderOptions("#facet-media", libraryOptions.media, value => library.media === value, value => {
    changeLibraryFilters({ media: library.media === value ? "" : value });
  });
  renderOptions("#facet-tags", facets.tags.slice(0, 18), value => library.includeTags.has(value), value => {
    if (!library.includeTags.delete(value)) library.includeTags.add(value);
    changeLibraryFilters();
  });
}

// ---------- asset detail drawer ----------
const drawer = $("#drawer");
$("#drawer-close").addEventListener("click", closeDrawer);
$(".drawer-backdrop").addEventListener("click", closeDrawer);
function closeDrawer() { drawer.classList.add("hidden"); document.body.classList.remove("modal-open"); }

async function openAsset(uuid) {
  drawer.classList.remove("hidden");
  document.body.classList.add("modal-open");
  $("#drawer-body").innerHTML = '<p class="muted">Loading...</p>';
  const [d, meta, sim] = await Promise.all([
    api("/api/assets/" + uuid),
    api("/api/assets/" + uuid + "/metadata"),
    api("/api/assets/" + uuid + "/similar"),
  ]);
  const a = d.asset;
  const canEdit = ["admin","editor","contributor"].includes(state.user.role);
  const preview = a.media_type === "image"
    ? `<img class="detail-preview" src="/api/assets/${uuid}/preview" alt="${esc(a.alt_text||a.title)}">`
    : `<img class="detail-preview" src="/api/assets/${uuid}/thumb" alt="${esc(a.title)}">`;
  const dc = a.dublin_core || {};
  $("#drawer-body").innerHTML = `
    ${preview}
    <h2 class="detail-title">${esc(a.title)}</h2>
    <p class="muted">${a.media_type} &middot; ${a.ext?.toUpperCase()} &middot; ${fmtBytes(a.size)} ${a.width?`&middot; ${a.width}&times;${a.height}`:""}</p>
    <div class="btn-row">
      <a class="btn" href="/api/assets/${uuid}/file" download>Download</a>
      ${canEdit?`<button class="btn" id="d-share">Create share link</button>`:""}
      ${["admin","editor"].includes(state.user.role)?`<button class="btn btn-danger" id="d-delete">Delete</button>`:""}
    </div>

    ${canEdit ? `<div class="detail-section"><h4>Edit metadata</h4>
      <div class="edit-grid">
        <label>Title<input id="e-title" value="${esc(a.title)}"></label>
        <label>Description<textarea id="e-description" rows="2">${esc(a.description)}</textarea></label>
        <label>Alt text (accessibility)<input id="e-alt_text" value="${esc(a.alt_text)}"></label>
        <label>Creator<input id="e-dc_creator" value="${esc(a.dc_creator)}"></label>
        <label>Rights / license<input id="e-rights_statement" value="${esc(a.rights_statement)}"></label>
        <label>Retention until<input id="e-retention_until" type="date" value="${esc((a.retention_until||'').slice(0,10))}"></label>
      </div>
      <div class="btn-row"><button class="btn btn-primary" id="d-save">Save changes</button></div></div>` : ""}

    <div class="detail-section"><h4>Tags</h4>
      <div class="tag-row" id="tag-row">
        ${d.tags.map(t => `<span class="tag ${t.source==='ai'?'ai':''}">${esc(t.name)}${canEdit?`<span class="rm" data-tag="${esc(t.name)}">&times;</span>`:""}</span>`).join("")}
        ${canEdit?`<input class="tag-add" id="tag-add" placeholder="+ add tag">`:""}
      </div></div>

    ${sim.items.length?`<div class="detail-section"><h4>Similar assets</h4>
      <div class="similar-strip">${sim.items.slice(0,8).map(s=>`<img src="/api/assets/${s.uuid}/thumb" data-uuid="${s.uuid}" title="${esc(s.title)}">`).join("")}</div></div>`:""}

    <div class="detail-section"><h4>Dublin Core</h4>
      ${Object.entries(dc).filter(([,v])=>v).map(([k,v])=>`<div class="field-row"><span class="k">${k}</span><span class="v">${esc(v)}</span></div>`).join("")}
      <div class="btn-row"><a class="btn btn-ghost" href="/oai?verb=GetRecord&metadataPrefix=oai_dc&identifier=oai::${a.uuid}" target="_blank">View OAI-PMH XML</a></div>
    </div>

    ${Object.keys(meta.exif||{}).length||Object.keys(meta.iptc||{}).length?`<div class="detail-section"><h4>Embedded metadata (EXIF / IPTC)</h4>
      <div class="kv-scroll">${[...Object.entries(meta.iptc||{}),...Object.entries(meta.exif||{})].slice(0,40).map(([k,v])=>`<div class="field-row"><span class="k">${esc(k)}</span><span class="v">${esc(typeof v==='object'?JSON.stringify(v):v)}</span></div>`).join("")}</div></div>`:""}

    ${d.versions.length?`<div class="detail-section"><h4>Versions</h4>${d.versions.map(v=>`<div class="field-row"><span class="k">v${v.version_no}</span><span class="v">${esc(v.note||'')} &middot; ${fmtBytes(v.size)} &middot; ${(v.created_at||'').slice(0,10)}</span></div>`).join("")}</div>`:""}
  `;

  // wire detail actions
  $$("#drawer-body .similar-strip img").forEach(img => img.addEventListener("click", () => openAsset(img.dataset.uuid)));
  if (canEdit) {
    $("#d-save")?.addEventListener("click", async () => {
      const body = {};
      ["title","description","alt_text","dc_creator","rights_statement","retention_until"].forEach(f => { const el = $("#e-"+f); if (el) body[f] = el.value; });
      await api("/api/assets/"+uuid, { method: "PATCH", json: body });
      toast("Saved"); openAsset(uuid); loadLibrary();
    });
    $("#tag-add")?.addEventListener("keydown", async (e) => {
      if (e.key === "Enter" && e.target.value.trim()) {
        await api("/api/assets/"+uuid+"/tags", { json: { name: e.target.value.trim() } });
        openAsset(uuid);
        refreshLibraryOptions();
        loadLibrary();
      }
    });
    $$("#tag-row .rm").forEach(rm => rm.addEventListener("click", async () => {
      await api("/api/assets/"+uuid+"/tags/"+encodeURIComponent(rm.dataset.tag), { method: "DELETE" });
      openAsset(uuid);
      refreshLibraryOptions();
      loadLibrary();
    }));
    $("#d-share")?.addEventListener("click", async () => {
      const r = await api("/api/shares", { json: { target_type: "asset", target_id: a.id, permission: "download" } });
      await navigator.clipboard?.writeText(r.url).catch(()=>{});
      toast("Share link copied: " + r.url);
    });
  }
  $("#d-delete")?.addEventListener("click", async () => {
    if (!confirm("Delete this asset?")) return;
    await api("/api/assets/"+uuid, { method: "DELETE" });
    toast("Deleted"); closeDrawer(); loadLibrary();
  });
}

// ---------- upload ----------
const uploadModal = $("#upload-modal");
$("#btn-upload").addEventListener("click", () => { uploadModal.classList.remove("hidden"); document.body.classList.add("modal-open"); });
function closeUpload() {
  uploadModal.classList.add("hidden");
  document.body.classList.remove("modal-open");
  refreshLibraryOptions();
  loadLibrary();
}
$("#upload-cancel").addEventListener("click", closeUpload);
$(".modal-backdrop").addEventListener("click", closeUpload);
const dz = $("#dropzone"), fileInput = $("#file-input");
dz.addEventListener("click", () => fileInput.click());
dz.addEventListener("dragover", e => { e.preventDefault(); dz.classList.add("drag"); });
dz.addEventListener("dragleave", () => dz.classList.remove("drag"));
dz.addEventListener("drop", e => { e.preventDefault(); dz.classList.remove("drag"); uploadFiles(e.dataTransfer.files); });
fileInput.addEventListener("change", () => uploadFiles(fileInput.files));

async function uploadFiles(files) {
  const list = $("#upload-list");
  for (const file of files) {
    const row = document.createElement("div");
    row.className = "upload-item"; row.innerHTML = `<span>${esc(file.name)}</span><span>uploading...</span>`;
    list.prepend(row);
    const fd = new FormData(); fd.append("files", file); fd.append("run_ai", $("#ai-toggle").checked);
    try {
      const r = await api("/api/assets", { method: "POST", body: fd });
      const created = r.created[0];
      row.classList.add(created.duplicate ? "dup" : "ok");
      row.lastChild.textContent = created.duplicate ? "duplicate (deduped)" : "done";
    } catch (err) { row.classList.add("err"); row.lastChild.textContent = "failed"; }
  }
}

// ---------- collections ----------
async function loadCollections() {
  const data = await api("/api/collections");
  $("#collection-list").innerHTML = data.collections.map(c =>
    `<div class="collection-card" data-id="${c.id}"><span class="n">${esc(c.name)}</span><span class="muted">${c.asset_count} assets</span><span class="muted">${esc(c.description||"")}</span></div>`).join("")
    || '<p class="muted">No collections yet.</p>';
  $$("#collection-list .collection-card").forEach(card => card.addEventListener("click", () => {
    libraryOptions.collections.set(card.dataset.id, $(".n", card).textContent);
    changeLibraryFilters({ collection: card.dataset.id });
  }));
}
$("#btn-new-collection").addEventListener("click", async () => {
  const name = prompt("Collection name"); if (!name) return;
  await api("/api/collections", { json: { name } }); loadCollections();
});

// ---------- dashboard ----------
async function loadDashboard() {
  const s = await api("/api/stats");
  const cards = [
    ["Total assets", s.total_assets], ["Storage used", fmtBytes(s.total_bytes)],
    ["Saved by dedup", fmtBytes(s.dedup_saved_bytes)], ["Tags", s.tags], ["Collections", s.collections],
    ...Object.entries(s.by_type).map(([k,v]) => [k.charAt(0).toUpperCase()+k.slice(1), v]),
  ];
  $("#stat-cards").innerHTML = cards.map(([l,n]) => `<div class="stat-card"><div class="n">${n}</div><div class="l">${l}</div></div>`).join("");
}
$("#btn-fixity").addEventListener("click", async () => {
  $("#fixity-result").textContent = "Checking...";
  const r = await api("/api/admin/fixity", { method: "POST" });
  $("#fixity-result").textContent = r.ok ? `All ${r.checked} blobs verified. Integrity intact.` : `${r.failures.length} of ${r.checked} failed fixity.`;
});

// ---------- users ----------
async function loadUsers() {
  const data = await api("/api/users");
  $("#user-rows").innerHTML = data.users.map(u =>
    `<tr><td>${esc(u.username)}</td><td>${esc(u.email||"")}</td><td>${u.role}</td><td>${u.is_active?"Yes":"No"}</td><td>${(u.last_login||"").slice(0,16).replace("T"," ")}</td></tr>`).join("");
}
$("#btn-new-user").addEventListener("click", async () => {
  const username = prompt("Username"); if (!username) return;
  const password = prompt("Temporary password"); if (!password) return;
  const role = prompt("Role (admin/editor/contributor/viewer)", "contributor") || "viewer";
  await api("/api/users", { json: { username, password, role } }); loadUsers();
});

// ---------- audit ----------
async function loadAudit() {
  const data = await api("/api/audit");
  $("#audit-rows").innerHTML = data.entries.map(e =>
    `<tr><td>${(e.ts||"").slice(0,19).replace("T"," ")}</td><td>${esc(e.username||"-")}</td><td>${esc(e.action)}</td>
     <td>${esc(e.target_type||"")} ${esc((e.target_id||"").slice(0,8))}</td><td>${esc(e.detail||"")}</td><td>${esc(e.ip||"")}</td></tr>`).join("");
}

// ---------- boot ----------
(async function boot() {
  if (state.token) {
    try { state.user = await api("/api/auth/me"); enterApp(); return; } catch {}
  }
  $("#login").classList.remove("hidden");
})();
