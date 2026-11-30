const { chromium } = require("playwright");
const BASE = "http://127.0.0.1:5055", SHOTS = "/home/claude/shots";
const results = [], problems = [];
const ok = (name, cond, extra = "") => { results.push(`${cond ? "PASS" : "FAIL"}  ${name} ${extra}`); if (!cond) problems.push(name); };

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  const consoleErrors = [];
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
  page.on("pageerror", (e) => consoleErrors.push("PAGEERROR " + e.message));
  const shot = async (n) => { await page.waitForTimeout(500); await page.screenshot({ path: `${SHOTS}/${n}.png` }); };
  const toastText = async () => (await page.locator(".toast").last().textContent({ timeout: 4000 }).catch(() => "")) || "";

  // landing
  await page.goto(BASE + "/"); await shot("01-landing");
  ok("landing has heading", (await page.locator("h1").textContent()).includes("prompts you keep rewriting"));
  ok("landing links to privacy and terms", (await page.locator('footer a[href="/privacy"]').count()) === 1 && (await page.locator('footer a[href="/terms"]').count()) === 1);

  // signup with show password + meter
  await page.goto(BASE + "/signup");
  await page.fill("#name", "Ann Tester"); await page.fill("#email", "ann@example.com");
  await page.fill("#password", "abc"); ok("meter weak for short password", (await page.locator("#m-password").getAttribute("class")).includes("l1"));
  await page.fill("#password", "Strong-pass-2026!");
  ok("meter strong", /l[34]/.test(await page.locator("#m-password").getAttribute("class")));
  await page.click(".pw-toggle"); ok("show password works", (await page.locator("#password").getAttribute("type")) === "text");
  await page.click(".pw-toggle"); ok("hide password works", (await page.locator("#password").getAttribute("type")) === "password");
  await shot("02-signup");
  await page.click('button[type=submit]'); await page.waitForURL("**/app");
  ok("signup lands in app", true);
  await page.waitForSelector(".empty"); await shot("03-library-empty");
  ok("empty state shown", (await page.locator(".empty h3").textContent()).includes("empty"));

  // create prompt with live health check
  await page.click('a[href="/app/new"]'); await page.waitForSelector("#body");
  await page.fill("#title", "Recruiter rejection email");
  await page.fill("#body", "Write a short email to a recruiter declining a job offer for {company}.");
  await page.waitForSelector(".score", { timeout: 5000 }); ok("live health panel appears", true);
  const before = parseInt(await page.locator(".score b").textContent());
  await page.click("text=Improve"); await page.waitForSelector(".modal .diff");
  await shot("04-improve-review");
  ok("improve modal shows source and diff", (await page.locator(".modal").textContent()).includes("Built-in rules") && (await page.locator(".modal .diff .add").count()) > 0);
  await page.click("text=Use improved text");
  await page.waitForFunction((b) => parseInt(document.querySelector(".score b")?.textContent || "0") > b, before, { timeout: 5000 });
  ok("health score rises after applying improvement", true);
  await page.click("text=Save prompt"); await page.waitForURL("**/app/prompt/**");
  ok("saved and opened prompt page", true);
  await page.waitForSelector(".versions");
  await page.fill("#note", "tweak"); await page.fill("#body", (await page.inputValue("#body")) + "\nAdd one example.");
  await page.click("text=Save changes"); await page.waitForFunction(() => document.querySelectorAll(".versions li").length === 2, null, { timeout: 5000 });
  ok("second save makes version 2", true); await shot("05-editor");
  await page.click("text=Compare"); await page.waitForSelector(".modal .diff"); ok("version compare modal", (await page.locator(".modal .diff .add").count()) > 0);
  await page.keyboard.press("Escape");

  // template -> new prompt
  await page.click('a.nav[href="/app/templates"]'); await page.waitForSelector(".pcard"); await shot("06-templates");
  await page.click("text=Use template >> nth=0"); await page.waitForSelector("#body");
  ok("template fills the editor", (await page.inputValue("#body")).length > 40);
  await page.click("text=Save prompt"); await page.waitForURL("**/app/prompt/**");

  // search + favorites + palette
  await page.goto(BASE + "/app"); await page.waitForSelector(".pcard");
  await page.fill("#q", "polite way to turn down a job"); await page.waitForSelector(".match", { timeout: 5000 });
  ok("search shows match percentage", /\d+% match/.test(await page.locator(".match").first().textContent())); await shot("07-search");
  await page.fill("#q", ""); await page.waitForTimeout(600);
  await page.locator(".starbtn").first().click(); await page.waitForTimeout(300);
  ok("favorite toggles", (await page.locator(".starbtn.on").count()) >= 1);
  await page.keyboard.press("Control+k"); await page.waitForSelector(".palette input");
  await page.fill(".palette input", "recruiter"); await page.waitForSelector(".palette li.sel", { timeout: 4000 }); await shot("08-palette");
  await page.keyboard.press("Enter"); await page.waitForURL("**/app/prompt/**"); ok("palette opens a prompt", true);

  // collections, keys, playground, insights, settings
  await page.goto(BASE + "/app/collections"); await page.waitForSelector(".empty");
  await page.click("text=New collection >> nth=0"); await page.fill("#cn", "Hiring"); await page.click(".modal >> text=Create");
  await page.waitForSelector(".pcard:has-text('Hiring')"); ok("collection created", true);
  await page.goto(BASE + "/app/keys"); await page.click("text=New key >> nth=0"); await page.fill("#kn", "script");
  await page.click(".modal >> text=Create key"); await page.waitForSelector(".modal pre"); ok("api key shown once", (await page.locator(".modal pre").textContent()).startsWith("pm_live_"));
  await page.click(".modal >> text=Done"); await page.waitForSelector("table");
  await page.goto(BASE + "/app/playground"); await page.waitForSelector(".notice");
  ok("playground says key is missing instead of faking", (await page.locator(".notice").textContent()).includes("Gemini API key"));
  ok("run button disabled without key", await page.locator("button:has-text('Run prompt')").isDisabled());
  await page.goto(BASE + "/app/insights"); await page.waitForSelector(".kpi"); await shot("09-insights");
  ok("insights shows real count of 2 prompts", (await page.locator(".kpi b").first().textContent()) === "2");
  await page.goto(BASE + "/app/settings"); await page.waitForSelector("text=Delete account"); await shot("10-settings");
  await page.goto(BASE + "/app/nonexistent"); await page.waitForSelector(".empty");
  ok("unknown app route shows friendly state", (await page.locator(".empty").textContent()).includes("does not exist"));

  // mobile
  const m = await browser.newContext({ viewport: { width: 390, height: 800 } }); const mp = await m.newPage();
  await mp.goto(BASE + "/login"); await mp.fill("#email", "ann@example.com"); await mp.fill("#password", "Strong-pass-2026!"); await mp.click("button[type=submit]"); await mp.waitForURL("**/app");
  await mp.waitForSelector(".pcard"); await mp.waitForTimeout(500); await mp.screenshot({ path: `${SHOTS}/11-mobile-library.png` });
  ok("no horizontal scroll on mobile", await mp.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
  await m.close();

  // logout + forgot/reset + login
  await page.goto(BASE + "/app"); await page.click("#signout"); await page.waitForURL("**/login"); ok("signout returns to login", true);
  await page.goto(BASE + "/app"); await page.waitForURL("**/login"); ok("signed-out /app redirects to login", true);
  await page.fill("#email", "ann@example.com"); await page.fill("#password", "wrong-password-1"); await page.click("button[type=submit]");
  await page.waitForSelector(".form-error:not([hidden])"); ok("wrong password shows generic error", (await page.locator(".form-error").textContent()) === "Incorrect email or password.");
  await page.click("text=Forgot your password?"); await page.waitForURL("**/forgot");
  await page.fill("#email", "ann@example.com"); await page.click("button[type=submit]"); await page.waitForSelector("#dev-link a", { timeout: 5000 }); await shot("12-forgot");
  const link = await page.locator("#dev-link a").getAttribute("href");
  await page.goto(link); await page.fill("#password", "Brand-new-pass-77"); await page.fill("#confirm", "Brand-new-pass-77"); await page.click("button[type=submit]");
  await page.waitForSelector("text=Go to sign in"); ok("password reset works", true);
  await page.click("text=Go to sign in"); await page.fill("#email", "ann@example.com"); await page.fill("#password", "Brand-new-pass-77"); await page.click("button[type=submit]"); await page.waitForURL("**/app");
  ok("login with new password works", true);
  await page.click("#signout"); await page.waitForURL("**/login");

  // admin
  await page.goto(BASE + "/admin"); await page.waitForURL("**/admin/login");
  await page.fill("#email", "ann@example.com"); await page.fill("#password", "Brand-new-pass-77"); await page.click("button[type=submit]");
  await page.waitForSelector(".form-error:not([hidden])"); ok("normal user cannot use admin login", true);
  await page.fill("#email", "boss@example.com"); await page.fill("#password", "Admin-pass-2026"); await page.click("button[type=submit]"); await page.waitForURL("**/admin");
  await page.waitForSelector("tbody tr:has-text('Ann Tester')"); await shot("13-admin");
  ok("admin sees user counts", (await page.locator(".kpi b").first().textContent()) === "1");
  ok("admin page never shows prompt text", !(await page.content()).includes("recruiter declining"));
  await page.click("tr:has-text('Ann Tester') >> text=Suspend"); await page.waitForSelector("tr:has-text('Ann Tester'):has-text('Suspended')"); ok("admin suspends a user", true);
  await page.goto(BASE + "/app"); await page.waitForURL("**/login"); ok("admin cannot open the user app", true);
  await page.goto(BASE + "/nope"); await page.waitForSelector(".err-page"); await shot("14-404");
  ok("custom 404 page", (await page.locator(".err-page .code").textContent()) === "404");

  const real = consoleErrors.filter((e) => !/Failed to load resource: the server responded with a status of (401|403|404|429)/.test(e));
  ok("no console or CSP errors", real.length === 0, real.join(" | "));
  await browser.close();
  console.log(results.join("\n")); console.log(problems.length ? `\n${problems.length} PROBLEM(S): ${problems.join("; ")}` : "\nALL BROWSER CHECKS PASSED");
})().catch((e) => { console.log(results.join("\n")); console.log("SCRIPT ERROR:", e.message.split("\n").slice(0, 4).join(" ")); process.exit(1); });
