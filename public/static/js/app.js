"use strict";
/* The signed-in app: a small client-side router plus one function per page. */

const CATEGORIES = ["Engineering", "Writing", "Marketing", "Learning", "Productivity", "Design", "General"];
const NAV = [
  { href: "/app", label: "Library", icon: "library", match: (p, q) => p === "/app" && q.get("scope") !== "public" || p.startsWith("/app/prompt") || p === "/app/new" },
  { href: "/app?scope=public", label: "Public library", icon: "globe", match: (p, q) => p === "/app" && q.get("scope") === "public" },
  { href: "/app/templates", label: "Templates", icon: "template" },
  { href: "/app/playground", label: "Playground", icon: "play" },
  { href: "/app/collections", label: "Collections", icon: "folder" },
  { href: "/app/insights", label: "Insights", icon: "chart" },
  { href: "/app/keys", label: "API keys", icon: "key" },
  { href: "/app/settings", label: "Settings", icon: "settings" },
];
const view = $("#view");
let me = null, dirty = false;

/* ---------- small shared pieces ---------- */
const pageHead = (title, ...actions) => h("div", { class: "page-head" }, h("h1", {}, title), h("div", { class: "row" }, actions));
const skeletonGrid = (n = 6) => h("div", { class: "grid-cards" }, Array.from({ length: n }, () => h("div", { class: "skeleton" })));
const emptyState = (title, text, action) => h("div", { class: "empty card" }, h("h3", {}, title), h("p", {}, text), action ? h("div", { class: "row" }, action) : null);
const errorState = (msg) => h("div", { class: "empty card" }, h("h3", {}, "That did not load"), h("p", {}, msg), h("a", { class: "btn", href: "/app", "data-link": true }, "Back to library"));
const selectBox = (id, options, value) => h("select", { id }, options.map((o) => h("option", { value: o, selected: o === value }, o)));
const visLabel = { PRIVATE: "Private", TEAM: "Team", PUBLIC: "Public" };

function remember(p) {
  try {
    const list = JSON.parse(localStorage.getItem("pm_recent") || "[]").filter((r) => r.id !== p.id);
    localStorage.setItem("pm_recent", JSON.stringify([{ id: p.id, title: p.title }, ...list].slice(0, 6)));
  } catch { /* storage may be blocked; recent list is optional */ }
}
const recent = () => { try { return JSON.parse(localStorage.getItem("pm_recent") || "[]"); } catch { return []; } };

function diffView(ops) {
  return h("div", { class: "diff", role: "region", "aria-label": "Changes" }, ops.map((o) => h("div", { class: o.t === "same" ? "" : o.t }, (o.t === "add" ? "+ " : o.t === "del" ? "- " : "  ") + o.text)));
}

function healthPanel(hc) {
  const cls = hc.score >= 70 ? "high" : hc.score >= 40 ? "mid" : "low";
  return h("div", { class: "card" },
    h("div", { class: "score " + cls }, h("b", {}, hc.score), h("span", { class: "muted" }, "/ 100 prompt health")),
    h("ul", { class: "checks" }, hc.checks.map((c) => h("li", { class: c.ok ? "ok" : "miss" }, h("span", { class: "dot" }), h("span", {}, c.ok ? c.label : c.tip)))),
    hc.unfilled ? h("p", { class: "notice", role: "status" }, `Fill in the ${hc.unfilled} [bracketed] part${hc.unfilled === 1 ? "" : "s"}. Brackets do not count toward the score.`) : null);
}

/* ---------- router ---------- */
const ROUTES = [
  [/^\/app\/?$/, library], [/^\/app\/new$/, editor], [/^\/app\/prompt\/([A-Za-z0-9]+)$/, editor], [/^\/app\/templates$/, templatesPage],
  [/^\/app\/playground$/, playground], [/^\/app\/collections$/, collections], [/^\/app\/collections\/([A-Za-z0-9]+)$/, collectionDetail],
  [/^\/app\/insights$/, insights], [/^\/app\/keys$/, keysPage], [/^\/app\/settings$/, settings],
];

function buildNav() {
  const q = new URLSearchParams(location.search);
  $("#nav").replaceChildren(...NAV.map((n) => {
    const active = n.match ? n.match(location.pathname, q) : location.pathname === n.href;
    return h("a", { class: "nav" + (active ? " active" : ""), href: n.href, "data-link": true, "aria-current": active ? "page" : null }, icon(n.icon), n.label);
  }));
}

async function render() {
  buildNav();
  $("#side").classList.remove("open");
  const route = ROUTES.find(([re]) => re.test(location.pathname));
  view.replaceChildren(skeletonGrid(3));
  if (!route) { view.replaceChildren(errorState("That page does not exist.")); return; }
  const page = h("div", { class: "enter" });
  try {
    await route[1](page, ...(route[0].exec(location.pathname) || []).slice(1));
    view.replaceChildren(page);
    window.scrollTo(0, 0);
  } catch (e) {
    view.replaceChildren(errorState(e.status === 404 ? "That item does not exist, or you do not have access to it." : e.message));
  }
}

function navigate(url) {
  if (dirty && !confirm("You have unsaved changes. Leave this page anyway?")) return;
  dirty = false;
  history.pushState({}, "", url);
  render();
}
document.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-link]");
  if (!a || e.ctrlKey || e.metaKey || e.shiftKey || a.target) return;
  e.preventDefault(); navigate(a.getAttribute("href"));
});
window.addEventListener("popstate", () => { dirty = false; render(); });
window.addEventListener("beforeunload", (e) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });

/* ---------- library ---------- */
async function library(page) {
  const params = new URLSearchParams(location.search);
  const st = { scope: params.get("scope") === "public" ? "public" : "mine", q: "", category: "", tag: params.get("tag") || "", favorites: false, sort: "updated", offset: 0 };
  const grid = h("div", { class: "grid-cards stagger" });
  const more = h("button", { class: "btn", type: "button", hidden: true }, "Load more");
  const status = h("p", { class: "muted", role: "status" });
  const q = h("input", { id: "q", type: "search", placeholder: "Describe what the prompt does", "aria-label": "Search prompts", autocomplete: "off" });
  const tagChip = h("button", { class: "tag", type: "button", hidden: true, title: "Clear tag filter" });

  async function load(append = false) {
    if (!append) { st.offset = 0; grid.replaceChildren(...Array.from({ length: 6 }, () => h("div", { class: "skeleton" }))); }
    const qs = new URLSearchParams({ scope: st.scope, sort: st.sort, offset: st.offset, limit: 24 });
    if (st.q) qs.set("q", st.q);
    if (st.category) qs.set("category", st.category);
    if (st.tag) qs.set("tag", st.tag);
    if (st.favorites) qs.set("favorites", "1");
    try {
      const res = await api("/api/prompts?" + qs);
      if (!append) grid.replaceChildren();
      res.prompts.forEach((p) => grid.append(card(p)));
      st.offset += res.prompts.length;
      more.hidden = !!st.q || st.offset >= res.total;
      status.textContent = res.total ? `${res.total} prompt${res.total === 1 ? "" : "s"}${st.q ? ` for "${st.q}"` : ""}` : "";
      if (!res.total) grid.replaceChildren(h("div", { class: "grow" }, emptyState(
        st.q ? "Nothing close to that yet" : st.scope === "public" ? "No public prompts yet" : "Your library is empty",
        st.q ? "Try describing the goal in different words, or clear the filters." : st.scope === "public" ? "Prompts that people mark Public appear here." : "Write your first prompt, or start from a template.",
        st.scope === "mine" && !st.q ? [h("a", { class: "btn primary", href: "/app/new", "data-link": true }, "New prompt"), h("a", { class: "btn", href: "/app/templates", "data-link": true }, "Browse templates")] : null)));
    } catch (e) { grid.replaceChildren(errorState(e.message)); }
  }
  function card(p) {
    const star = h("button", { class: "starbtn" + (p.is_favorite ? " on" : ""), type: "button", "aria-pressed": String(p.is_favorite), "aria-label": p.is_favorite ? "Remove from favorites" : "Add to favorites",
      onclick: async (e) => { e.stopPropagation(); try { const r = await api(`/api/prompts/${p.id}/favorite`, { method: "POST", data: { value: !p.is_favorite } }); p.is_favorite = r.is_favorite; star.classList.toggle("on", p.is_favorite); star.setAttribute("aria-pressed", String(p.is_favorite)); } catch (err) { toast(err.message, "error"); } } }, icon("star"));
    const go = () => navigate("/app/prompt/" + p.id);
    return h("article", { class: "card pcard", tabindex: "0", role: "link", "aria-label": p.title, onclick: go, onkeydown: (e) => { if (e.key === "Enter") go(); } },
      h("div", { class: "row spread" }, h("div", { class: "row" }, h("span", { class: "tag" }, p.category), p.visibility !== "PRIVATE" ? h("span", { class: "tag plain" }, visLabel[p.visibility]) : null), star),
      h("h3", {}, p.title), h("p", { class: "snippet" }, p.body.slice(0, 260)),
      h("div", { class: "row" }, p.tags.slice(0, 3).map((t) => h("button", { class: "tag plain", type: "button", onclick: (e) => { e.stopPropagation(); st.tag = t; syncTag(); load(); } }, t))),
      h("div", { class: "foot" }, h("span", {}, st.scope === "public" || !p.is_owner ? `${p.author_name}${p.upvotes_count ? ", " + p.upvotes_count + " upvotes" : ""}` : `Updated ${fmtDate(p.updated_at)}`),
        p.match != null ? h("span", { class: "match" }, p.match + "% match") : h("span", {}, `~${p.tokens} tokens`)));
  }
  const syncTag = () => { tagChip.hidden = !st.tag; tagChip.textContent = st.tag ? `tag: ${st.tag}  x` : ""; };
  tagChip.onclick = () => { st.tag = ""; syncTag(); load(); };
  q.addEventListener("input", debounce(() => { st.q = q.value.trim(); load(); }, 320));
  more.onclick = () => busy(more, () => load(true));
  const cat = h("select", { "aria-label": "Category", onchange: () => { st.category = cat.value; load(); } }, h("option", { value: "" }, "All categories"), CATEGORIES.map((c) => h("option", { value: c }, c)));
  const sort = h("select", { "aria-label": "Sort", onchange: () => { st.sort = sort.value; load(); } }, h("option", { value: "updated" }, "Recently updated"), h("option", { value: "new" }, "Newest"), h("option", { value: "votes" }, "Most upvoted"));
  const fav = h("label", { class: "row" }, h("input", { type: "checkbox", onchange: (e) => { st.favorites = e.target.checked; load(); } }), "Favorites only");
  page.append(pageHead(st.scope === "public" ? "Public library" : "Library", h("a", { class: "btn primary", href: "/app/new", "data-link": true }, icon("plus"), "New prompt")),
    h("div", { class: "searchbar" }, icon("search"), q), h("div", { class: "filters" }, cat, sort, fav, tagChip), status, grid, h("div", { class: "row" }, more));
  syncTag();
  window.__focusSearch = () => q.focus();
  await load();
}

/* ---------- editor ---------- */
async function editor(page, id) {
  let p = null, versions = [], tmpl = null, hc = null;
  if (id) { const r = await api("/api/prompts/" + id); p = r.prompt; versions = r.versions; hc = r.health; remember(p); }
  else { const t = new URLSearchParams(location.search).get("template"); if (t) tmpl = (await api("/api/templates")).templates.find((x) => x.id === t); }
  const owner = !p || p.is_owner;
  const f = {
    title: h("input", { id: "title", type: "text", maxlength: 200, value: p ? p.title : tmpl ? tmpl.title : "", disabled: !owner, placeholder: "A short name. Leave blank to suggest one." }),
    body: h("textarea", { id: "body", rows: 16, value: p ? p.body : tmpl ? tmpl.body : "", disabled: !owner, placeholder: "Write the prompt. Use {variable} for parts that change." }),
    desc: h("input", { id: "desc", type: "text", maxlength: 2000, value: p?.description || (tmpl ? tmpl.description : ""), disabled: !owner, placeholder: "Optional note about when to use it" }),
    cat: selectBox("cat", CATEGORIES, p ? p.category : tmpl ? tmpl.category : "General"),
    vis: h("select", { id: "vis", disabled: !owner }, ["PRIVATE", "TEAM", "PUBLIC"].map((v) => h("option", { value: v, selected: p && p.visibility === v }, visLabel[v]))),
    tags: h("input", { id: "tags", type: "text", value: p ? p.tags.join(", ") : "", disabled: !owner, placeholder: "comma, separated, tags" }),
    note: h("input", { id: "note", type: "text", maxlength: 500, placeholder: "What changed? (optional)" }),
  };
  if (!f.cat.querySelector(`[value="${f.cat.value}"]`)) f.cat.append(h("option", { value: f.cat.value }, f.cat.value));
  f.cat.disabled = !owner;
  const counter = h("p", { class: "hint", "aria-live": "polite" });
  const healthSlot = h("div", {}), varSlot = h("div", {}), dupSlot = h("div", {});

  const updateCounter = () => { const n = f.body.value.length; counter.textContent = `${n} characters, about ${Math.ceil(n / 4)} tokens`; };
  const runLint = debounce(async () => {
    if (!f.body.value.trim()) { healthSlot.replaceChildren(); return; }
    try { healthSlot.replaceChildren(healthPanel(await api("/api/ai/lint", { method: "POST", data: { body: f.body.value }, quiet: true }))); } catch { /* the health panel is optional */ }
  }, 450);
  const checkDup = debounce(async () => {
    if (!owner || f.body.value.trim().length < 20) { dupSlot.replaceChildren(); return; }
    try {
      const r = await api("/api/prompts/check", { method: "POST", data: { body: f.body.value, exclude_id: id || null }, quiet: true });
      dupSlot.replaceChildren(r.similar.length ? h("div", { class: "notice", role: "status" }, "Heads up, this looks very similar to: ", r.similar.map((s, i) => [i ? ", " : "", h("a", { href: "/app/prompt/" + s.id, "data-link": true }, `${s.title} (${s.match}%)`)])) : "");
    } catch { /* duplicate check is optional */ }
  }, 900);
  const vars = () => Array.from(new Set(Array.from(f.body.value.matchAll(/\{([a-zA-Z0-9_-]+)\}/g), (m) => m[1])));
  function renderVars() {
    const names = vars();
    const old = Object.fromEntries($$("input[data-var]", varSlot).map((i) => [i.dataset.var, i.value]));
    if (!names.length) { varSlot.replaceChildren(); return; }
    varSlot.replaceChildren(h("div", { class: "card stack" }, h("h3", {}, "Fill variables"),
      names.map((n) => h("div", {}, h("label", { for: "v-" + n }, n), h("input", { id: "v-" + n, "data-var": n, type: "text", value: old[n] || "" }))),
      h("button", { class: "btn small", type: "button", onclick: () => { let t = f.body.value; $$("input[data-var]", varSlot).forEach((i) => { if (i.value) t = t.split("{" + i.dataset.var + "}").join(i.value); }); copyText(t); } }, "Copy filled prompt")));
  }
  const touch = () => { dirty = true; updateCounter(); runLint(); renderVars(); checkDup(); };
  [f.title, f.body, f.desc, f.cat, f.vis, f.tags].forEach((el) => el.addEventListener("input", touch));
  updateCounter(); renderVars();
  if (hc) healthSlot.append(healthPanel(hc)); else if (f.body.value) runLint();

  async function save(btn) {
    const data = { title: f.title.value, body: f.body.value, description: f.desc.value, category: f.cat.value, visibility: f.vis.value,
      tags: f.tags.value.split(",").map((t) => t.trim()).filter(Boolean) };
    try {
      if (!f.body.value.trim()) throw new Error("Write the prompt text first.");
      if (!id) {
        const r = await busy(btn, () => api("/api/prompts", { method: "POST", data }));
        dirty = false; toast(r.similar.length ? `Saved. Heads up: similar to "${r.similar[0].title}".` : "Saved");
        navigate("/app/prompt/" + r.prompt.id);
      } else {
        const r = await busy(btn, () => api("/api/prompts/" + id, { method: "PUT", data: { ...data, expected_version: p.current_version, change_summary: f.note.value } }));
        dirty = false; toast("Saved as version " + r.prompt.current_version); await render();
      }
    } catch (e) {
      if (e.status === 409) modal({ title: "This prompt changed elsewhere", body: h("p", {}, e.message), actions: [{ label: "Reload latest", kind: "primary", onClick: () => { dirty = false; render(); } }, { label: "Stay here", close: true }] });
      else toast(e.message, "error");
    }
  }

  async function improve(btn) {
    if (!f.body.value.trim()) return toast("Write the prompt text first.", "error");
    try {
      const r = await busy(btn, () => api("/api/ai/improve", { method: "POST", data: { body: f.body.value } }));
      modal({ title: "Review the improved prompt",
        body: h("div", { class: "stack" },
          h("p", {}, h("span", { class: "tag" }, r.source === "gemini" ? "Rewritten by Gemini" : "Built-in rules"), "  ", h("span", { class: "muted" }, `Health ${r.health_before} to ${r.health_after}`)),
          r.note ? h("p", { class: "notice" }, r.note) : null,
          r.changes.length ? h("ul", {}, r.changes.map((c) => h("li", {}, c))) : null,
          diffView(r.ops)),
        actions: [{ label: "Keep mine", close: true }, { label: "Use improved text", kind: "primary", onClick: () => { f.body.value = r.improved; touch(); toast("Improved text applied. Review it, then save."); } }] });
    } catch (e) { toast(e.message, "error"); }
  }

  const actions = [];
  if (owner) {
    const saveBtn = h("button", { class: "btn primary", type: "button", onclick: (e) => save(e.currentTarget) }, id ? "Save changes" : "Save prompt");
    actions.push(saveBtn, h("button", { class: "btn", type: "button", onclick: (e) => improve(e.currentTarget) }, "Improve"));
    if (id) actions.push(h("button", { class: "btn danger", type: "button", onclick: () => modal({ title: "Delete this prompt?", body: h("p", {}, "This removes the prompt and all of its versions. It cannot be undone."),
      actions: [{ label: "Cancel", close: true }, { label: "Delete", kind: "danger", onClick: async () => { await api("/api/prompts/" + id, { method: "DELETE" }); dirty = false; toast("Deleted"); navigate("/app"); } }] }) }, "Delete"));
  } else {
    actions.push(h("button", { class: "btn primary", type: "button", onclick: async (e) => { const r = await busy(e.currentTarget, () => api(`/api/prompts/${id}/fork`, { method: "POST" })); toast("Copied to your library"); navigate("/app/prompt/" + r.prompt.id); } }, "Copy to my library"),
      h("button", { class: "btn", type: "button", onclick: async (e) => { try { const r = await api(`/api/prompts/${id}/vote`, { method: "POST" }); toast(r.voted ? "Upvoted" : "Upvote removed"); } catch (err) { toast(err.message, "error"); } } }, "Upvote"));
  }

  const side = h("div", { class: "side-panel" }, healthSlot, varSlot);
  if (id) {
    const vList = h("ul", { class: "versions" }, versions.map((v) => h("li", {},
      h("span", {}, `v${v.version_number}`, h("span", { class: "muted" }, ` ${v.change_summary || ""}`)),
      v.version_number === p.current_version ? h("span", { class: "tag" }, "current") : h("span", { class: "row" },
        h("button", { class: "btn ghost small", type: "button", onclick: async () => { const d = await api(`/api/prompts/${id}/diff?a=${v.version_number}&b=current`); modal({ title: `Version ${v.version_number} compared with current`, body: diffView(d.ops), actions: [{ label: "Close", close: true }] }); } }, "Compare"),
        owner ? h("button", { class: "btn ghost small", type: "button", onclick: () => modal({ title: `Restore version ${v.version_number}?`, body: h("p", {}, "This saves that text as a new version. Nothing is lost."), actions: [{ label: "Cancel", close: true }, { label: "Restore", kind: "primary", onClick: async () => { await api(`/api/prompts/${id}/rollback`, { method: "POST", data: { version: v.version_number } }); toast("Restored"); render(); } }] }) }, "Restore") : null))));
    side.append(h("div", { class: "card stack" }, h("h3", {}, "Version history"), vList));
    side.append(h("a", { class: "btn", href: "/app/playground?prompt=" + id, "data-link": true }, icon("play"), "Open in Playground"));
    if (owner) {
      const colls = (await api("/api/collections")).collections.filter((c) => c.is_owner);
      if (colls.length) {
        const sel = h("select", { "aria-label": "Collection" }, colls.map((c) => h("option", { value: c.id }, c.name)));
        side.append(h("div", { class: "card stack" }, h("h3", {}, "Add to collection"), sel, h("button", { class: "btn small", type: "button", onclick: async (e) => { await busy(e.currentTarget, () => api(`/api/collections/${sel.value}/prompts`, { method: "POST", data: { prompt_id: id } })); toast("Added to collection"); } }, "Add")));
      }
    }
  }
  const starBtn = id ? h("button", { class: "starbtn" + (p.is_favorite ? " on" : ""), type: "button", "aria-pressed": String(p.is_favorite), "aria-label": "Favorite", onclick: async () => { const r = await api(`/api/prompts/${id}/favorite`, { method: "POST", data: { value: !p.is_favorite } }); p.is_favorite = r.is_favorite; starBtn.classList.toggle("on", r.is_favorite); } }, icon("star")) : null;
  page.append(pageHead(id ? (owner ? "Edit prompt" : "Prompt") : tmpl ? "New prompt from template" : "New prompt", starBtn, h("a", { class: "btn ghost", href: "/app", "data-link": true }, "Back")),
    h("div", { class: "editor" },
      h("div", { class: "stack" },
        !owner ? h("p", { class: "notice info" }, `This prompt belongs to ${p.author_name}. Copy it to your library to edit your own version.`) : null,
        h("div", {}, h("label", { for: "title" }, "Title"), f.title),
        h("div", {}, h("label", { for: "body" }, "Prompt"), f.body, counter),
        dupSlot,
        h("div", {}, h("label", { for: "desc" }, "Description"), f.desc),
        h("div", { class: "row" }, h("div", { class: "grow" }, h("label", { for: "cat" }, "Category"), f.cat), h("div", { class: "grow" }, h("label", { for: "vis" }, "Who can see it"), f.vis)),
        h("div", {}, h("label", { for: "tags" }, "Tags"), f.tags),
        owner && id ? h("div", {}, h("label", { for: "note" }, "Change note"), f.note) : null,
        h("div", { class: "row" }, actions)),
      side));
}

/* ---------- templates ---------- */
async function templatesPage(page) {
  const { templates } = await api("/api/templates");
  page.append(pageHead("Starter templates"), h("p", { class: "muted" }, "Plain, reusable starting points. Pick one, fill in the {variables}, and make it yours."),
    h("div", { class: "grid-cards stagger" }, templates.map((t) => h("article", { class: "card pcard" },
      h("span", { class: "tag" }, t.category), h("h3", {}, t.title), h("p", { class: "muted" }, t.description), h("p", { class: "snippet" }, t.body),
      h("div", { class: "foot" }, h("span", {}), h("a", { class: "btn small primary", href: "/app/new?template=" + t.id, "data-link": true }, "Use template"))))));
}

/* ---------- playground ---------- */
async function playground(page) {
  const status = await api("/api/ai/status");
  const pid = new URLSearchParams(location.search).get("prompt");
  const text = h("textarea", { id: "pg", rows: 12, "aria-label": "Prompt", placeholder: "Write a prompt. Use {variable} for values you fill in below." });
  if (pid) { try { text.value = (await api("/api/prompts/" + pid)).prompt.body; } catch { /* ignore */ } }
  const varSlot = h("div", { class: "stack" }), out = h("div", { class: "stack", "aria-live": "polite" });
  const models = status.models.length > 1 ? h("fieldset", { class: "row" }, h("legend", { class: "muted" }, "Models to compare"), status.models.map((m, i) => h("label", { class: "row" }, h("input", { type: "checkbox", value: m, checked: i === 0, "data-model": true }), h("span", { class: "mono" }, m)))) : null;
  const renderVars = () => {
    const names = Array.from(new Set(Array.from(text.value.matchAll(/\{([a-zA-Z0-9_-]+)\}/g), (m) => m[1])));
    const old = Object.fromEntries($$("input[data-var]", varSlot).map((i) => [i.dataset.var, i.value]));
    varSlot.replaceChildren(...names.map((n) => h("div", {}, h("label", { for: "pv-" + n }, n), h("input", { id: "pv-" + n, "data-var": n, type: "text", value: old[n] || "" }))));
  };
  text.addEventListener("input", renderVars); renderVars();
  const run = h("button", { class: "btn primary", type: "button", disabled: !status.configured, onclick: (e) => busy(e.currentTarget, async () => {
    out.replaceChildren(h("div", { class: "skeleton" }));
    try {
      const picked = $$("input[data-model]:checked").map((i) => i.value);
      const r = await api("/api/ai/playground", { method: "POST", data: { body: text.value, prompt_id: pid, models: picked.length ? picked : undefined, variables: Object.fromEntries($$("input[data-var]", varSlot).map((i) => [i.dataset.var, i.value])) } });
      out.replaceChildren(...r.results.map((x) => h("article", { class: "card stack" }, h("h3", { class: "mono" }, x.model),
        x.error ? h("p", { class: "form-error", role: "alert" }, x.error) : [h("pre", { class: "diff" }, x.output), h("div", { class: "row spread" }, h("span", { class: "hint mono" }, `${(x.latency_ms / 1000).toFixed(1)}s, ${x.prompt_tokens} prompt tokens, ${x.completion_tokens} response tokens`), h("button", { class: "btn small", type: "button", onclick: () => copyText(x.output) }, "Copy"))])));
    } catch (err) { out.replaceChildren(h("p", { class: "form-error", role: "alert" }, err.message)); }
  }) }, icon("play"), "Run prompt");
  page.append(pageHead("Playground"), !status.configured ? h("p", { class: "notice" }, "The playground needs a Gemini API key on the server. Nothing is simulated while it is missing.") : null,
    h("div", { class: "two" }, h("div", { class: "stack" }, text, varSlot, models, h("div", { class: "row" }, run)), out));
}

/* ---------- collections ---------- */
async function collections(page) {
  const { collections: list } = await api("/api/collections");
  const create = () => {
    const name = h("input", { id: "cn", type: "text", maxlength: 100 }), desc = h("input", { id: "cd", type: "text", maxlength: 1000 }), priv = h("input", { type: "checkbox", checked: true });
    modal({ title: "New collection", body: h("div", { class: "stack" }, h("div", {}, h("label", { for: "cn" }, "Name"), name), h("div", {}, h("label", { for: "cd" }, "Description"), desc), h("label", { class: "row" }, priv, "Keep private")),
      actions: [{ label: "Cancel", close: true }, { label: "Create", kind: "primary", onClick: async () => { try { await api("/api/collections", { method: "POST", data: { name: name.value, description: desc.value, is_private: priv.checked } }); toast("Collection created"); render(); } catch (e) { toast(e.message, "error"); return false; } } }] });
  };
  page.append(pageHead("Collections", h("button", { class: "btn primary", type: "button", onclick: create }, icon("plus"), "New collection")),
    list.length ? h("div", { class: "grid-cards stagger" }, list.map((c) => h("a", { class: "card pcard", href: "/app/collections/" + c.id, "data-link": true }, h("h3", {}, c.name), h("p", { class: "muted" }, c.description || "No description"), h("div", { class: "foot" }, h("span", {}, `${c.prompt_count} prompt${c.prompt_count === 1 ? "" : "s"}`), h("span", {}, c.is_private ? "Private" : "Shared")))))
      : emptyState("No collections yet", "Collections group related prompts, like everything for hiring or for one client.", h("button", { class: "btn primary", type: "button", onclick: create }, "Create one")));
}
async function collectionDetail(page, id) {
  const r = await api("/api/collections/" + id), c = r.collection;
  page.append(pageHead(c.name, c.is_owner ? h("button", { class: "btn danger", type: "button", onclick: () => modal({ title: "Delete this collection?", body: h("p", {}, "The prompts inside are kept. Only the collection is removed."), actions: [{ label: "Cancel", close: true }, { label: "Delete", kind: "danger", onClick: async () => { await api("/api/collections/" + id, { method: "DELETE" }); toast("Deleted"); navigate("/app/collections"); } }] }) }, "Delete collection") : null),
    c.description ? h("p", { class: "muted" }, c.description) : null,
    r.prompts.length ? h("div", { class: "grid-cards stagger" }, r.prompts.map((p) => h("article", { class: "card pcard" }, h("span", { class: "tag" }, p.category), h("h3", {}, p.title), h("p", { class: "snippet" }, p.body.slice(0, 200)),
      h("div", { class: "foot" }, h("a", { class: "btn small", href: "/app/prompt/" + p.id, "data-link": true }, "Open"), c.is_owner ? h("button", { class: "btn ghost small", type: "button", onclick: async () => { await api(`/api/collections/${id}/prompts/${p.id}`, { method: "DELETE" }); toast("Removed"); render(); } }, "Remove") : null))))
      : emptyState("This collection is empty", "Open a prompt and use Add to collection.", null));
}

/* ---------- insights (your own real numbers) ---------- */
async function insights(page) {
  const a = await api("/api/analytics");
  const kpi = (label, v) => h("div", { class: "card kpi" }, h("span", { class: "muted" }, label), h("b", {}, v.toLocaleString()));
  const max = Math.max(...a.trend.map((t) => t.runs), 1);
  const bars = h("div", { class: "bars", role: "img", "aria-label": "Playground runs in the last 7 days" }, a.trend.map((t) => {
    const bar = h("div", { class: "bar", title: `${t.runs} runs` }); bar.style.height = "0%";
    requestAnimationFrame(() => requestAnimationFrame(() => { bar.style.height = t.runs ? Math.max(4, t.runs / max * 100) + "%" : "2px"; }));
    return h("div", { class: "col" }, h("span", {}, t.runs), bar, h("span", {}, t.date.slice(5)));
  }));
  const list = (items, empty, fn) => items.length ? h("ul", { class: "versions" }, items.map(fn)) : h("p", { class: "muted" }, empty);
  page.append(pageHead("Insights"), h("p", { class: "muted" }, "These numbers come only from your own activity. Nothing is estimated."),
    h("div", { class: "kpis stagger" }, kpi("Your prompts", a.prompts), kpi("Searches", a.searches), kpi("Playground runs", a.runs), kpi("Tokens used", a.tokens)),
    h("div", { class: "card" }, h("h3", {}, "Playground runs, last 7 days"), bars),
    h("div", { class: "two" },
      h("div", { class: "card stack" }, h("h3", {}, "Categories"), list(a.categories, "No prompts yet.", (c) => h("li", {}, h("span", {}, c.category), h("b", {}, c.n)))),
      h("div", { class: "card stack" }, h("h3", {}, "Top tags"), list(a.top_tags, "No tags yet.", (t) => h("li", {}, h("span", {}, t.name), h("b", {}, t.n)))),
      h("div", { class: "card stack" }, h("h3", {}, "Most-run prompts"), list(a.most_run, "Run a saved prompt in the Playground and it appears here.", (m) => h("li", {}, h("a", { href: "/app/prompt/" + m.id, "data-link": true }, m.title), h("b", {}, m.n)))),
      h("div", { class: "card stack" }, h("h3", {}, "Recent searches"), list(a.recent_searches, "No searches yet.", (s) => h("li", {}, h("span", {}, s.query), h("span", { class: "muted" }, `${s.results_count} results`))))));
}

/* ---------- API keys ---------- */
async function keysPage(page) {
  const { keys } = await api("/api/keys");
  const create = () => {
    const name = h("input", { id: "kn", type: "text", maxlength: 60, placeholder: "For example: backup script" });
    modal({ title: "New API key", body: h("div", {}, h("label", { for: "kn" }, "Name"), name),
      actions: [{ label: "Cancel", close: true }, { label: "Create key", kind: "primary", onClick: async () => {
        try {
          const r = await api("/api/keys", { method: "POST", data: { name: name.value } });
          modal({ title: "Copy your key now", body: h("div", { class: "stack" }, h("p", { class: "notice" }, r.note), h("pre", { class: "diff mono" }, r.key)),
            actions: [{ label: "Copy key", kind: "primary", close: false, onClick: () => copyText(r.key) }, { label: "Done", close: true, onClick: () => render() }] });
        } catch (e) { toast(e.message, "error"); return false; }
      } }] });
  };
  page.append(pageHead("API keys", h("button", { class: "btn primary", type: "button", onclick: create }, icon("plus"), "New key")),
    keys.length ? h("div", { class: "card table-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["Name", "Key", "Created", "Last used", ""].map((t) => h("th", {}, t)))),
      h("tbody", {}, keys.map((k) => h("tr", {}, h("td", {}, k.name), h("td", { class: "mono" }, k.key_prefix + "..."), h("td", {}, fmtDate(k.created_at)), h("td", {}, k.last_used_at ? fmtDate(k.last_used_at) : "never"),
        h("td", {}, h("button", { class: "btn danger small", type: "button", onclick: () => modal({ title: "Revoke this key?", body: h("p", {}, "Anything using it will stop working immediately."), actions: [{ label: "Cancel", close: true }, { label: "Revoke", kind: "danger", onClick: async () => { await api("/api/keys/" + k.id, { method: "DELETE" }); toast("Key revoked"); render(); } }] }) }, "Revoke")))))))
      : emptyState("No API keys", "Create a key to read and write your prompts from scripts.", null),
    h("div", { class: "card stack" }, h("h3", {}, "Using a key"), h("pre", { class: "diff mono" }, `curl ${location.origin}/api/v1/prompts \\\n  -H "Authorization: Bearer pm_live_..."`), h("p", { class: "hint" }, "GET lists prompts you can read. POST with {\"title\", \"body\"} creates one. Limit: 60 requests a minute per key.")));
}

/* ---------- settings ---------- */
async function settings(page) {
  const [ws, st] = await Promise.all([api("/api/workspace"), api("/api/ai/status")]);
  const msg = (box, ok, t) => { box.className = ok ? "form-ok" : "form-error"; box.textContent = t; box.hidden = false; };
  const pName = h("input", { id: "sn", type: "text", maxlength: 80, value: me.name }), pMsg = h("p", { hidden: true, role: "status" });
  const cur = h("input", { id: "cp", type: "password", autocomplete: "current-password" }), nw = h("input", { id: "np", type: "password", autocomplete: "new-password" }), wMsg = h("p", { hidden: true, role: "status" });
  const delPw = h("input", { id: "dp", type: "password", autocomplete: "current-password" });
  page.append(pageHead("Settings"), h("div", { class: "stack", "data-narrow": true },
    h("form", { class: "card stack", onsubmit: async (e) => { e.preventDefault(); try { await api("/api/account", { method: "PATCH", data: { name: pName.value } }); me.name = pName.value; $("#who-name").textContent = me.name; msg(pMsg, true, "Name saved."); } catch (err) { msg(pMsg, false, err.message); } } },
      h("h3", {}, "Profile"), h("div", {}, h("label", { for: "se" }, "Email"), h("input", { id: "se", type: "text", value: me.email, disabled: true })), h("div", {}, h("label", { for: "sn" }, "Name"), pName), pMsg, h("div", {}, h("button", { class: "btn primary", type: "submit" }, "Save name"))),
    h("form", { class: "card stack", onsubmit: async (e) => { e.preventDefault(); try { await api("/api/account/password", { method: "POST", data: { current: cur.value, next: nw.value } }); cur.value = nw.value = ""; msg(wMsg, true, "Password changed. Other devices were signed out."); } catch (err) { msg(wMsg, false, err.message); } } },
      h("h3", {}, "Password"), h("div", {}, h("label", { for: "cp" }, "Current password"), cur), h("div", {}, h("label", { for: "np" }, "New password"), nw, h("p", { class: "hint" }, "At least 10 characters with a letter and a number.")), wMsg, h("div", {}, h("button", { class: "btn primary", type: "submit" }, "Change password"))),
    h("div", { class: "card stack" }, h("h3", {}, "AI features"), h("p", {}, st.configured ? `Gemini is connected (${st.models.join(", ")}). Improve, auto-suggest and the Playground send prompt text to Google when you use them.` : "Gemini is not connected, so Improve uses built-in rules and the Playground is unavailable. The server owner can set GEMINI_API_KEY to enable it."),
      h("p", { class: "hint" }, "Search runs on this server" + (st.embeddings === "gemini" ? " and also uses Gemini embeddings." : "."))),
    h("div", { class: "card stack" }, h("h3", {}, "Workspace members"), h("p", { class: "muted" }, ws.workspace.name), h("ul", { class: "versions" }, ws.members.map((m) => h("li", {}, h("span", {}, m.name, h("span", { class: "muted" }, " " + m.email)), h("span", { class: "tag plain" }, m.role.toLowerCase())))), h("p", { class: "hint" }, "Inviting other people is not available yet. Prompts marked Team are visible to the members listed here.")),
    h("div", { class: "card stack" }, h("h3", {}, "Your data"), h("div", { class: "row" }, ["json", "csv", "markdown"].map((f) => h("a", { class: "btn small", href: "/api/export?format=" + f }, "Download " + f.toUpperCase())))),
    h("div", { class: "card stack" }, h("h3", {}, "Delete account"), h("p", { class: "muted" }, "Removes your account, workspace, prompts, versions, runs and API keys permanently."),
      h("button", { class: "btn danger", type: "button", onclick: () => modal({ title: "Delete your account?", body: h("div", { class: "stack" }, h("p", {}, "This cannot be undone. Enter your password to confirm."), h("div", {}, h("label", { for: "dp" }, "Password"), delPw)),
        actions: [{ label: "Cancel", close: true }, { label: "Delete everything", kind: "danger", onClick: async () => { try { await api("/api/account", { method: "DELETE", data: { password: delPw.value } }); location.href = "/"; } catch (e) { toast(e.message, "error"); return false; } } }] }) }, "Delete my account"))));
}

/* ---------- command palette and shortcuts ---------- */
function palette() {
  const input = h("input", { type: "text", placeholder: "Search prompts or jump to a page", "aria-label": "Command palette", autocomplete: "off" });
  const list = h("ul", { role: "listbox" });
  const overlay = h("div", { class: "overlay", onmousedown: (e) => { if (e.target === overlay) close(); } }, h("div", { class: "palette", role: "dialog", "aria-modal": "true", "aria-label": "Command palette" }, input, list));
  let items = [], sel = 0;
  const close = () => { overlay.remove(); document.removeEventListener("keydown", onKey, true); };
  const run = (it) => { close(); it.run(); };
  const draw = () => list.replaceChildren(...items.map((it, i) => it.group ? h("li", { class: "group" }, it.group) : h("li", { class: i === sel ? "sel" : "", role: "option", onclick: () => run(it) }, h("span", {}, it.label), it.hint ? h("span", { class: "muted" }, it.hint) : null)));
  const pages = [...NAV.map((n) => ({ label: "Go to " + n.label, run: () => navigate(n.href) })), { label: "New prompt", hint: "N", run: () => navigate("/app/new") }];
  async function build() {
    const q = input.value.trim().toLowerCase();
    const nav = pages.filter((p) => !q || p.label.toLowerCase().includes(q));
    let found = [];
    if (q.length > 1) { try { found = (await api("/api/prompts?scope=all&limit=6&q=" + encodeURIComponent(q), { quiet: true })).prompts.map((p) => ({ label: p.title, hint: p.match + "% match", run: () => navigate("/app/prompt/" + p.id) })); } catch { /* ignore */ } }
    const rec = !q ? recent().map((r) => ({ label: r.title, hint: "recent", run: () => navigate("/app/prompt/" + r.id) })) : [];
    items = [...(found.length ? [{ group: "Prompts" }, ...found] : []), ...(rec.length ? [{ group: "Recently opened" }, ...rec] : []), { group: "Pages" }, ...nav];
    sel = items.findIndex((i) => !i.group); draw();
  }
  const onKey = (e) => {
    if (e.key === "Escape") { e.stopPropagation(); close(); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); const d = e.key === "ArrowDown" ? 1 : -1; let n = sel; do { n = (n + d + items.length) % items.length; } while (items[n].group); sel = n; draw(); }
    else if (e.key === "Enter" && items[sel] && !items[sel].group) { e.preventDefault(); run(items[sel]); }
  };
  document.addEventListener("keydown", onKey, true);
  input.addEventListener("input", debounce(build, 200));
  document.body.append(overlay); input.focus(); build();
}
function shortcutsHelp() {
  const rows = [["Ctrl + K", "Open the command palette"], ["N", "New prompt"], ["/", "Focus search in the library"], ["?", "Show this list"], ["Esc", "Close a dialog"]];
  modal({ title: "Keyboard shortcuts", body: h("ul", { class: "versions" }, rows.map(([k, d]) => h("li", {}, h("span", {}, d), h("span", { class: "kbd" }, k)))), actions: [{ label: "Close", close: true }] });
}
document.addEventListener("keydown", (e) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); palette(); }
  else if (!typing && !e.ctrlKey && !e.metaKey && !e.altKey && !document.querySelector(".overlay")) {
    if (e.key === "n") { e.preventDefault(); navigate("/app/new"); }
    else if (e.key === "/" && window.__focusSearch) { e.preventDefault(); window.__focusSearch(); }
    else if (e.key === "?") { e.preventDefault(); shortcutsHelp(); }
  }
});

/* ---------- start ---------- */
(async function start() {
  try { me = (await api("/api/auth/me")).user; } catch { return; }
  $("#who-name").textContent = me.name; $("#who-email").textContent = me.email;
  $("#signout").addEventListener("click", async () => { await api("/api/auth/logout", { method: "POST", quiet: true }).catch(() => {}); location.href = "/login"; });
  $("#menuBtn").addEventListener("click", () => $("#side").classList.toggle("open"));
  render();
})();
