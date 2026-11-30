"use strict";
/* Login, signup, forgot, reset and admin login forms, with show/hide password and a strength meter. */

$$(".pw").forEach((wrap) => {
  const input = $("input", wrap), btn = $(".pw-toggle", wrap);
  btn.addEventListener("click", () => {
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    btn.textContent = show ? "Hide" : "Show";
    btn.setAttribute("aria-pressed", String(show));
    btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
  });
});

function strength(pw) {
  let s = 0;
  if (pw.length >= 10) s++;
  if (pw.length >= 14) s++;
  if (/[A-Za-z]/.test(pw) && /\d/.test(pw)) s++;
  if (/[^A-Za-z0-9]/.test(pw) || (/[a-z]/.test(pw) && /[A-Z]/.test(pw))) s++;
  return pw.length < 10 ? 1 : Math.max(s, 2);
}
$$("input[data-meter]").forEach((input) => {
  const meter = document.getElementById(input.dataset.meter);
  input.addEventListener("input", () => { meter.className = "meter" + (input.value ? " l" + strength(input.value) : ""); });
});

const FORMS = {
  login: { url: "/api/auth/login", next: "/app" },
  signup: { url: "/api/auth/signup", next: "/app" },
  "admin-login": { url: "/api/admin/login", next: "/admin" },
  forgot: { url: "/api/auth/forgot" },
  reset: { url: "/api/auth/reset" },
};

$$("form[data-form]").forEach((form) => {
  const kind = form.dataset.form, cfg = FORMS[kind];
  const errBox = $(".form-error", form), okBox = $(".form-ok", form), btn = $("button[type=submit]", form);
  const fail = (m) => { errBox.textContent = m; errBox.hidden = false; if (okBox) okBox.hidden = true; };
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    errBox.hidden = true; if (okBox) okBox.hidden = true;
    const data = Object.fromEntries(new FormData(form).entries());
    if (kind === "reset") {
      if (data.password !== data.confirm) return fail("The two passwords do not match.");
      data.token = new URLSearchParams(location.search).get("token") || "";
      delete data.confirm;
      if (!data.token) return fail("This reset link is incomplete. Open the link from your email again.");
    }
    if (!form.checkValidity()) return fail("Please fill in every field.");
    try {
      const res = await busy(btn, () => api(cfg.url, { method: "POST", data, quiet: true }));
      if (cfg.next) { location.href = cfg.next; return; }
      okBox.textContent = res.message; okBox.hidden = false;
      if (kind === "reset") form.replaceChildren(okBox, h("a", { class: "btn primary block", href: "/login" }, "Go to sign in"));
      if (kind === "forgot" && res.dev_link) {
        const box = $("#dev-link");
        box.replaceChildren("Development mode, no email server is set up. Open this link to continue: ", h("a", { href: res.dev_link }, "reset link"));
        box.hidden = false;
      }
    } catch (err) { fail(err.message); }
  });
});
