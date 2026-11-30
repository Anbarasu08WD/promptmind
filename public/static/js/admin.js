"use strict";
/* Administrator dashboard. Shows account details and counts only; prompt text is never exposed here. */

const root = $("#admin-view");

async function start() {
  let admin;
  try { admin = (await api("/api/admin/me", { quiet: true })).user; } catch { location.href = "/admin/login"; return; }
  $("#admin-email").textContent = admin.email;
  $("#admin-out").addEventListener("click", async () => { await api("/api/admin/logout", { method: "POST", quiet: true }).catch(() => {}); location.href = "/admin/login"; });
  await draw();
}

async function draw() {
  root.replaceChildren(h("div", { class: "skeleton" }));
  let stats, audit;
  try { [stats, audit] = await Promise.all([api("/api/admin/stats"), api("/api/admin/audit")]); }
  catch (e) { root.replaceChildren(h("p", { class: "form-error", role: "alert" }, e.message)); return; }

  const kpi = (label, v) => h("div", { class: "card kpi" }, h("span", { class: "muted" }, label), h("b", {}, v.toLocaleString()));
  const max = Math.max(...stats.signups.map((s) => s.signups), 1);
  const bars = h("div", { class: "bars", role: "img", "aria-label": "Sign-ups in the last 14 days" }, stats.signups.map((s) => {
    const bar = h("div", { class: "bar", title: `${s.signups} sign-ups` }); bar.style.height = "0%";
    requestAnimationFrame(() => requestAnimationFrame(() => { bar.style.height = s.signups ? Math.max(4, s.signups / max * 100) + "%" : "2px"; }));
    return h("div", { class: "col" }, h("span", {}, s.signups), bar, h("span", {}, s.date.slice(8)));
  }));

  const tbody = h("tbody", {}), search = h("input", { type: "search", placeholder: "Search by name or email", "aria-label": "Search users" });
  async function loadUsers() {
    tbody.replaceChildren(h("tr", {}, h("td", { colspan: 7 }, h("div", { class: "skeleton line" }))));
    try {
      const { users } = await api("/api/admin/users?q=" + encodeURIComponent(search.value.trim()));
      tbody.replaceChildren(...(users.length ? users.map(userRow) : [h("tr", {}, h("td", { colspan: 7, class: "muted" }, "No matching users."))]));
    } catch (e) { tbody.replaceChildren(h("tr", {}, h("td", { colspan: 7, class: "form-error" }, e.message))); }
  }
  function userRow(u) {
    const admin = u.role === "ADMIN";
    return h("tr", {}, h("td", {}, u.name), h("td", {}, u.email), h("td", {}, u.prompt_count), h("td", {}, fmtDate(u.created_at)), h("td", {}, u.last_login_at ? fmtDate(u.last_login_at) : "never"),
      h("td", { class: u.is_active ? "status-on" : "status-off" }, admin ? "Administrator" : u.is_active ? "Active" : "Suspended"),
      h("td", {}, admin ? null : h("div", { class: "row" },
        h("button", { class: "btn small", type: "button", onclick: (e) => busy(e.currentTarget, async () => { await api("/api/admin/users/" + u.id, { method: "PATCH", data: { is_active: !u.is_active } }); toast(u.is_active ? "Account suspended" : "Account reactivated"); await draw(); }) }, u.is_active ? "Suspend" : "Reactivate"),
        h("button", { class: "btn danger small", type: "button", onclick: () => confirmDelete(u) }, "Delete"))));
  }
  function confirmDelete(u) {
    const typed = h("input", { id: "confirm-email", type: "text", autocomplete: "off", placeholder: u.email });
    modal({ title: "Delete this account?", body: h("div", { class: "stack" }, h("p", {}, `This permanently deletes ${u.name} and all of their prompts, versions, runs and keys. It cannot be undone.`), h("div", {}, h("label", { for: "confirm-email" }, "Type the email address to confirm"), typed)),
      actions: [{ label: "Cancel", close: true }, { label: "Delete account", kind: "danger", onClick: async () => {
        if (typed.value.trim().toLowerCase() !== u.email.toLowerCase()) { toast("The email did not match.", "error"); return false; }
        try { await api("/api/admin/users/" + u.id, { method: "DELETE" }); toast("Account deleted"); await draw(); } catch (e) { toast(e.message, "error"); return false; }
      } }] });
  }
  search.addEventListener("input", debounce(loadUsers, 300));

  root.replaceChildren(h("div", { class: "enter stack" },
    h("div", { class: "page-head" }, h("h1", {}, "Administration"), h("span", { class: "tag " + (stats.ai_configured ? "" : "warn") }, stats.ai_configured ? "Gemini connected" : "Gemini not connected")),
    h("p", { class: "notice info" }, "This page shows account details and counts only. It never shows the text of anyone's prompts."),
    h("div", { class: "kpis stagger" }, kpi("Users", stats.users), kpi("New this week", stats.new_7d), kpi("Suspended", stats.suspended), kpi("Prompts", stats.prompts), kpi("Public prompts", stats.public_prompts), kpi("Playground runs", stats.runs), kpi("Searches", stats.searches)),
    h("div", { class: "card" }, h("h3", {}, "Sign-ups, last 14 days"), bars),
    h("div", { class: "card stack" }, h("div", { class: "row spread" }, h("h3", {}, "Users"), h("div", { class: "grow" }, search)),
      h("div", { class: "table-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["Name", "Email", "Prompts", "Joined", "Last sign-in", "Status", ""].map((t) => h("th", {}, t)))), tbody))),
    h("div", { class: "card stack" }, h("h3", {}, "Recent admin actions"),
      audit.entries.length ? h("ul", { class: "versions" }, audit.entries.map((a) => h("li", {}, h("span", {}, `${a.action} ${a.target || ""}`), h("span", { class: "muted" }, `${a.actor || "unknown"}, ${fmtDateTime(a.created_at)}`)))) : h("p", { class: "muted" }, "Nothing yet."))));
  await loadUsers();
}
start();
