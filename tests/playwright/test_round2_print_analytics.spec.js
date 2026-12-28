// PR #20 Round 2 regression tests (Dot review 003 on bridge PR #125):
//  R2-A  start-grace timer must not tear down the syllabus layout after beforeprint;
//  R2-B  an abandoned/timed-out attempt must not capture an immediate retry's afterprint;
//  bounded bookkeeping of tracked print() calls (observed through stale-completion behaviour);
//  privacy-preserving analytics: noncanonical queries suppress analytics without rewriting the URL.
//
// PR #20 Round 4 adaptation: the syllabus prints from its own isolated iframe document, and
// syllabus print attempts are serialized (a click while an attempt is unresolved is declined).
// "Active" = the attempt's own unreleased print iframe exists. Completions are delivered to the
// iframe that owns them, so an abandoned attempt's late completion can only reach its own
// released iframe. Ordinary whole-page printing of the main page is checked to stay normal in
// every state, including the former D-B2 ambiguous state (before any Escape).
// The iframe print() is stubbed; lifecycle events are synthetic; the clock is fake. No native print.
const { test, expect } = require("@playwright/test");
const h = require("./print_frame_helpers");
const origin = "http://127.0.0.1:4173";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await page.clock.install();
  await h.installHarness(page, "manual");
});
const openSyllabus = h.openSyllabus, clickPrint = h.clickPrint, clickDialogButton = h.clickDialogButton;
const fire = h.fireActive;
const wholePagePrintUnaffected = h.wholePagePrintUnaffected;
const active = h.printActive;

// ---------------- R2-A ----------------
test("D-A1. R2-A: beforeprint fired, print media unobservable past 10 s: attempt stays active until its afterprint", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  expect(await active(page)).toBe(true);
  await page.clock.runFor(10500);
  expect(await active(page)).toBe(true);
  await page.clock.runFor(50000);
  expect(await active(page)).toBe(true); // still preserved long after the old start grace
  await fire(page, "afterprint");
  expect(await active(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

test("D-A2. R2-A: beforeprint fired, print media begins after 10 s, attempt active until media is left", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.clock.runFor(12000);
  expect(await active(page)).toBe(true);
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(500);
  expect(await active(page)).toBe(true);
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300);
  expect(await active(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

test("D-A3. no-start fallback still ends the attempt when beforeprint never fires", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(9000);
  expect(await active(page)).toBe(true);
  await page.clock.runFor(1500);
  expect(await active(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

test("D-A4. beforeprint without media or terminal event: Close and Escape recover; a repeated click is declined", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.clock.runFor(30000);
  expect(await active(page)).toBe(true);
  await clickDialogButton(page, "Close");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  let cleared = false;
  for (let t = 0; t <= 2000 && !cleared; t += 10) { cleared = !(await active(page)); if (!cleared) await page.clock.runFor(10); }
  expect(cleared).toBe(true);
  await wholePagePrintUnaffected(page);

  await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.clock.runFor(30000);
  expect(await active(page)).toBe(true);
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await active(page)).toBe(false);
  await wholePagePrintUnaffected(page);

  await openSyllabus(page);
  await clickPrint(page);
  await h.rememberActive(page, "a1");
  await fire(page, "beforeprint");
  await page.clock.runFor(30000);
  const before = await h.callCount(page);
  await clickPrint(page); // serialized: declined, the unresolved attempt keeps its own document
  expect(await h.callCount(page)).toBe(before);
  expect(await active(page)).toBe(true);
  await h.fireRemembered(page, "a1", "afterprint"); // attempt 1 completes
  expect(await active(page)).toBe(false);
  await clickPrint(page); // new attempt after completion
  expect(await h.callCount(page)).toBe(before + 1);
  await fire(page, "beforeprint");
  await h.fireRemembered(page, "a1", "afterprint"); // late duplicate completion of attempt 1
  expect(await active(page)).toBe(true);
  await fire(page, "afterprint"); // new attempt completes
  expect(await active(page)).toBe(false);
});

test("D-A5. print() throwing after an earlier beforeprint-started attempt ends cleanly", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.clock.runFor(20000);
  await page.evaluate(() => { window.__printThrows = true; });
  await clickPrint(page); // declined while unresolved: print() is not reached
  expect(await h.callCount(page)).toBe(1);
  await fire(page, "afterprint");
  expect(await active(page)).toBe(false);
  const failure = page.waitForEvent("pageerror");
  await clickPrint(page);
  expect((await failure).message).toContain("synthetic print failure");
  expect(await active(page)).toBe(false);
  await h.fireMain(page, "afterprint");
  expect(await active(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

// ---------------- R2-B ----------------
test("D-B1. R2-B: timed-out attempt, immediate retry completes with media cycle and afterprint: ended at once", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await h.rememberActive(page, "a1");
  await page.clock.runFor(11000);
  expect(await active(page)).toBe(false);
  await clickPrint(page); // immediate retry, well inside the old 60 s stale window
  await h.rememberActive(page, "retry");
  expect(await active(page)).toBe(true);
  await fire(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300);
  await page.emulateMedia({ media: "screen" });
  // The retry's own completion: leaving print media may already have ended it (media-exit watch),
  // otherwise its own afterprint does. Either way it must be ended now.
  await h.fireRemembered(page, "retry", "afterprint");
  expect(await active(page)).toBe(false);
  await h.fireRemembered(page, "a1", "afterprint");
  expect(await active(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

test("D-B2. R2-B completed: no-media retry afterprint ends the retry itself; ordinary whole-page print is normal before any Escape", async ({ page }) => {
  // Attempt 1 times out with no signal; retry; retry beforeprint; one afterprint in the retry's
  // own print document. Under isolation that afterprint belongs to the retry, so the retry ends
  // and nothing stays stuck. Ordinary Ctrl+P of the main page is normal throughout, without Escape.
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await h.rememberActive(page, "a1");
  await page.clock.runFor(11000);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await h.fireRemembered(page, "a1", "afterprint"); // old attempt's late completion, if it comes first
  expect(await active(page)).toBe(true);
  await fire(page, "afterprint"); // the retry's own completion
  expect(await active(page)).toBe(false);
  await page.clock.runFor(10500);
  expect(await active(page)).toBe(false);
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible(); // no Escape was needed
  await wholePagePrintUnaffected(page);
});

test("D-B3. R2-B: delayed media-exit delivery: retry ended by media exit without its afterprint", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await h.rememberActive(page, "a1");
  await page.clock.runFor(11000);
  await clickPrint(page);
  await h.rememberActive(page, "retry");
  await fire(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300);
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300); // media-state watch observes the exit
  expect(await active(page)).toBe(false);
  await h.fireRemembered(page, "retry", "afterprint"); // late afterprint afterwards is harmless
  await h.fireRemembered(page, "a1", "afterprint");
  expect(await active(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

test("D-B4. paired C6 ordering kept: timed-out attempt's late afterprint during the rendering retry does not end it", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await h.rememberActive(page, "a1");
  await fire(page, "beforeprint"); // attempt 1 really rendered
  await page.clock.runFor(11000);  // ... but no terminal signal, so the grace does not apply (R2-A): still active
  expect(await active(page)).toBe(true);
  await page.keyboard.press("Escape"); // user dismisses; attempt 1 ends without afterprint
  expect(await active(page)).toBe(false);
  await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await h.fireRemembered(page, "a1", "afterprint"); // late completion of attempt 1
  expect(await active(page)).toBe(true);
  await fire(page, "afterprint"); // retry completes
  expect(await active(page)).toBe(false);
});

test("D-B5. multiple immediate retries after timeouts each clean up on their own completion", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  for (let i = 0; i < 3; i++) {
    await clickPrint(page);
    await page.clock.runFor(11000); // times out without any signal
    expect(await active(page)).toBe(false);
  }
  for (let i = 0; i < 3; i++) {
    await clickPrint(page);
    await h.rememberActive(page, "retry" + i);
    await fire(page, "beforeprint");
    await page.emulateMedia({ media: "print" });
    await page.clock.runFor(300);
    expect(await active(page)).toBe(true);
    await page.emulateMedia({ media: "screen" });
    await page.clock.runFor(300); // leaving print media ends the attempt (as in D-B3)
    expect(await active(page), "retry " + i + " ended by leaving print media").toBe(false);
    await h.fireRemembered(page, "retry" + i, "afterprint"); // its own late afterprint is harmless
    expect(await active(page), "retry " + i).toBe(false);
    await page.clock.runFor(11000);
  }
  await wholePagePrintUnaffected(page);
});

test("D-B6. stale afterprint arriving after the newer attempt started but before it renders does not end it", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await h.rememberActive(page, "a1");
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300);
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300); // attempt 1 rendered and left print media without afterprint
  expect(await active(page)).toBe(false);
  await clickPrint(page); // attempt 2
  await h.fireRemembered(page, "a1", "afterprint"); // attempt 1's late afterprint
  expect(await active(page)).toBe(true);
  await fire(page, "beforeprint");
  await fire(page, "afterprint"); // attempt 2 completes
  expect(await active(page)).toBe(false);
});

// ---------------- bounded bookkeeping ----------------
test("D-K1. 40 abandoned attempts (timeout, Escape close/reopen) keep later completions correct and frames bounded", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  for (let i = 0; i < 20; i++) {
    await clickPrint(page);
    await page.clock.runFor(11000);
    expect(await active(page)).toBe(false);
  }
  for (let i = 0; i < 20; i++) {
    await clickPrint(page);
    await page.keyboard.press("Escape");
    await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
    expect(await active(page)).toBe(false);
    await openSyllabus(page);
  }
  expect(await h.frameCount(page)).toBeLessThanOrEqual(3); // released frames are bounded
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300);
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300); // leaving print media ends the attempt
  expect(await active(page)).toBe(false);
  await clickPrint(page);
  await h.rememberActive(page, "last");
  await fire(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300);
  expect(await active(page)).toBe(true);
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300);
  expect(await active(page)).toBe(false);
  await h.fireRemembered(page, "last", "afterprint");
  expect(await active(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

test("D-K2. 30 repeated clicks while unresolved are declined; the one attempt completes normally", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  for (let i = 0; i < 30; i++) {
    await clickPrint(page);
    await page.clock.runFor(100);
  }
  expect(await h.callCount(page)).toBe(1);
  expect(await h.activeFrameCount(page)).toBe(1);
  await fire(page, "beforeprint");
  await fire(page, "afterprint"); // completes the attempt
  expect(await active(page)).toBe(false);
  for (let i = 0; i < 5; i++) await h.fireMain(page, "afterprint"); // stray late completions
  expect(await active(page)).toBe(false);
  await clickPrint(page);
  await fire(page, "beforeprint");
  expect(await active(page)).toBe(true);
  await fire(page, "afterprint");
  expect(await active(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

// ---------------- analytics URL/UTM rule ----------------
const gcScripts = page => page.evaluate(() => document.querySelectorAll('script[src*="count.js"], script[data-goatcounter]').length);
const suppressed = page => page.evaluate(() => window.goatcounter.no_onload === true);

test("D-U1. canonical URLs load analytics and keep the URL unchanged", async ({ page }) => {
  for (const u of ["/", "/?view=pairs", "/?view=collections", "/?view=films", "/?view=timeline", "/?view=books", "/?view=extended", "/#pair=P107", "/?view=films#view=books"]) {
    await page.goto(u);
    expect(await gcScripts(page), u).toBe(1);
    expect(await suppressed(page), u).toBe(false);
    const want = new URL(u, origin);
    expect(await page.evaluate(() => location.search), u).toBe(want.search);
  }
  await page.goto("/?view=films");
  expect(await page.evaluate(() => window.goatcounter.path(location.pathname))).toBe("/?view=films");
});

test("D-U2. noncanonical and UTM queries suppress analytics (fail closed) and never rewrite the URL", async ({ page }) => {
  const cases = [
    "/?utm_source=newsletter&utm_medium=email&utm_campaign=x",
    "/?utm_source=newsletter#pair=P107",
    "/?view=films&utm_source=newsletter",
    "/?utm_source=newsletter&view=films",
    "/?view=films&view=books",
    "/?view=unknown",
    "/?private=example",
    "/?fbclid=abc",
    "/?view=films&",
    "/?VIEW=films",
  ];
  for (const u of cases) {
    await page.goto(u);
    const want = new URL(u, origin);
    expect(await page.evaluate(() => location.search), u).toBe(want.search);
    expect(await page.evaluate(() => location.hash), u).toBe(want.hash);
    expect(await gcScripts(page), u).toBe(0);
    expect(await suppressed(page), u).toBe(true);
  }
});

test("D-U3. no analytics request leaves the page for a UTM URL, and none carries a query value", async ({ page }) => {
  const external = [];
  page.on("request", r => { if (new URL(r.url()).origin !== origin) external.push(r.url()); });
  await page.goto("/?utm_source=newsletter&utm_campaign=spring");
  await page.waitForLoadState("load");
  await page.clock.runFor(1000);
  expect(external).toEqual([]);
  await page.goto("/?view=books");
  await page.waitForLoadState("load");
  expect(external.some(u => u.includes("count.js"))).toBe(true); // canonical still loads count.js (aborted by the route guard)
  expect(external.filter(u => u.includes("utm_") || u.includes("newsletter"))).toEqual([]);
});
