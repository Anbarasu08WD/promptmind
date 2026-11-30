/* Shared helpers. Everything is built with the DOM API, never innerHTML with user text, so content cannot run as script. */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (["value", "checked", "disabled", "selected"].includes(k)) e[k] = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    e.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return e;
}

const ICONS = {
  library: "M4 5h6v14H4zM14 5h6v14h-6z", search: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-5-5",
  play: "M7 4l12 8-12 8z", folder: "M3 6h6l2 2h10v11H3z", chart: "M4 20V10M10 20V4M16 20v-7M22 20H2",
  key: "M15 8a4 4 0 1 1-7.5 2L3 14.5V18h3.5v-2H9v-2h2l1.5-1.5A4 4 0 0 0 15 8z", settings: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2",
  plus: "M12 5v14M5 12h14", star: "M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z",
  template: "M4 4h16v6H4zM4 14h7v6H4zM15 14h5v6h-5z", users: "M9 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM3 20c0-3 3-5 6-5s6 2 6 5M17 11a3 3 0 1 0 0-6M21 20c0-2-1.5-4-4-4.6",
  globe: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18",
};
function icon(name) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor");
  s.setAttribute("stroke-width", "1.8"); s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round"); s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", ICONS[name] || ""); s.append(p);
  return s;
}

/* top loading bar, shared by every request */
const progress = (() => {
  let active = 0, timer = null;
  const bar = () => document.getElementById("progress");
  return {
    start() { active++; const b = bar(); if (!b) return; clearTimeout(timer); b.classList.add("on"); b.style.width = "65%"; },
    done() { active = Math.max(0, active - 1); if (active) return; const b = bar(); if (!b) return; b.style.width = "100%"; timer = setTimeout(() => { b.classList.remove("on"); b.style.width = "0"; }, 250); },
  };
})();

async function api(path, { method = "GET", data, quiet = false } = {}) {
  progress.start();
  try {
    const res = await fetch(path, {
      method, credentials: "same-origin",
      headers: { "X-Requested-With": "pm", ...(data !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: data !== undefined ? JSON.stringify(data) : undefined,
    });
    const json = await res.json().catch(() => ({}));
    if (!res.ok) {
      const e = new Error(json.error || "Something went wrong. Please try again.");
      e.status = res.status; e.data = json;
      if (res.status === 401 && !quiet && !location.pathname.startsWith("/admin") && !path.includes("/auth/")) location.href = "/login";
      throw e;
    }
    return json;
  } catch (e) {
    if (!e.status) e.message = "Network problem. Check your connection and try again.";
    throw e;
  } finally { progress.done(); }
}

function toast(message, kind = "ok") {
  const box = document.getElementById("toasts");
  if (!box) return;
  const t = h("div", { class: "toast" + (kind === "error" ? " error" : ""), role: kind === "error" ? "alert" : "status" }, message);
  box.append(t);
  setTimeout(() => t.remove(), kind === "error" ? 6000 : 3200);
}

/* button helper: shows a spinner and blocks double submits while work is running */
async function busy(btn, fn) {
  if (btn.disabled) return;
  btn.disabled = true; btn.classList.add("loading");
  try { return await fn(); } finally { btn.disabled = false; btn.classList.remove("loading"); }
}

function modal({ title, body, actions = [], onClose }) {
  const prevFocus = document.activeElement;
  const close = () => { overlay.remove(); document.removeEventListener("keydown", onKey); if (prevFocus && prevFocus.focus) prevFocus.focus(); onClose && onClose(); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const box = h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": title },
    h("h2", {}, title), body,
    h("div", { class: "actions" }, actions.map((a) => h("button", { class: "btn " + (a.kind || ""), type: "button", onclick: async (ev) => {
      const res = a.onClick ? await busy(ev.currentTarget, () => a.onClick(close)) : undefined;
      if (a.close !== false && res !== false) close();
    } }, a.label))));
  const overlay = h("div", { class: "overlay", onmousedown: (e) => { if (e.target === overlay) close(); } }, box);
  document.body.append(overlay); document.addEventListener("keydown", onKey);
  const first = $("input, textarea, select, button", box); first && first.focus();
  return { close, box };
}

const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const fmtDate = (iso) => iso ? new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "never";
const fmtDateTime = (iso) => iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "never";
const copyText = async (text) => { try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Could not copy. Select the text and copy it manually.", "error"); } };
