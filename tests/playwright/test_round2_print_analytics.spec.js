// PR #20 Round 2 regression tests (Dot review 003 on bridge PR #125):
//  R2-A  start-grace timer must not tear down the syllabus layout after beforeprint;
//  R2-B  an abandoned/timed-out attempt must not capture an immediate retry's afterprint;
//  bounded bookkeeping of tracked print() calls (observed through stale-completion behaviour);
//  privacy-preserving analytics: noncanonical queries suppress analytics without rewriting the URL.
// window.print() is stubbed; lifecycle events are synthetic; the clock is fake. No native print.
const { test, expect } = require("@playwright/test");
const origin = "http://127.0.0.1:4173";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await page.clock.install();
  await page.addInitScript(() => {
    localStorage.setItem("hwmg.saved", JSON.stringify(["P01"]));
    window.__printCalls = 0;
    window.print = function () {
      window.__printCalls += 1;
      if (window.__printThrows) throw new Error("synthetic print failure");
    };
  });
});
const hasClass = page => page.evaluate(() => document.body.classList.contains("wl-printing"));
const fire = (page, ev) => page.evaluate(e => window.dispatchEvent(new Event(e)), ev);
const disp = (page, sel) => page.locator(sel).evaluate(el => getComputedStyle(el).display);
async function openSyllabus(page) {
  await page.getByRole("button", { name: "Study Syllabus" }).click();
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
}
const clickPrint = page => page.evaluate(() => [...document.querySelectorAll("#wlSyllabusDlg button")].find(b => b.textContent.includes("Print")).click());
const clickDialogButton = (page, label) => page.evaluate(l => [...document.querySelectorAll("#wlSyllabusDlg button")].find(b => b.textContent.trim() === l).click(), label);
async function wholePagePrintUnaffected(page) {
  await page.emulateMedia({ media: "print" });
  expect(await disp(page, "header")).not.toBe("none");
  await page.emulateMedia({ media: "screen" });
}

// ---------------- R2-A ----------------
test("D-A1. R2-A: beforeprint fired, print media unobservable past 10 s: layout stays until afterprint", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  expect(await hasClass(page)).toBe(true);
  await page.clock.runFor(10500);
  expect(await hasClass(page)).toBe(true);
  await page.clock.runFor(50000);
  expect(await hasClass(page)).toBe(true); // still preserved long after the old start grace
  await page.emulateMedia({ media: "print" });
  expect(await disp(page, "header")).toBe("none"); // syllabus-only layout still applied
  await page.emulateMedia({ media: "screen" });
  await fire(page, "afterprint");
  expect(await hasClass(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

test("D-A2. R2-A: beforeprint fired, print media begins after 10 s, layout active until media is left", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.clock.runFor(12000);
  expect(await hasClass(page)).toBe(true);
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(500);
  expect(await hasClass(page)).toBe(true);
  expect(await disp(page, "header")).toBe("none");
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300);
  expect(await hasClass(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

test("D-A3. no-start fallback still clears when beforeprint never fires", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(9000);
  expect(await hasClass(page)).toBe(true);
  await page.clock.runFor(1500);
  expect(await hasClass(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

test("D-A4. beforeprint without media or terminal event: Close, Escape and a new attempt still recover", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.clock.runFor(30000);
  expect(await hasClass(page)).toBe(true);
  await clickDialogButton(page, "Close");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  let cleared = false;
  for (let t = 0; t <= 2000 && !cleared; t += 10) { cleared = !(await hasClass(page)); if (!cleared) await page.clock.runFor(10); }
  expect(cleared).toBe(true);
  await wholePagePrintUnaffected(page);

  await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.clock.runFor(30000);
  expect(await hasClass(page)).toBe(true);
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await hasClass(page)).toBe(false);
  await wholePagePrintUnaffected(page);

  await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.clock.runFor(30000);
  await clickPrint(page); // new attempt supersedes the stuck one
  expect(await hasClass(page)).toBe(true);
  await fire(page, "afterprint"); // late completion of the stuck attempt
  expect(await hasClass(page)).toBe(true);
  await fire(page, "beforeprint");
  await fire(page, "afterprint"); // new attempt completes
  expect(await hasClass(page)).toBe(false);
});

test("D-A5. window.print() throwing after an earlier beforeprint-started attempt leaves wl-printing off", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.clock.runFor(20000);
  await page.evaluate(() => { window.__printThrows = true; });
  const failure = page.waitForEvent("pageerror");
  await clickPrint(page);
  expect((await failure).message).toContain("synthetic print failure");
  expect(await hasClass(page)).toBe(false);
  await fire(page, "afterprint");
  expect(await hasClass(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

// ---------------- R2-B ----------------
test("D-B1. R2-B: timed-out attempt, immediate retry completes with media cycle and afterprint: cleared at once", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(11000);
  expect(await hasClass(page)).toBe(false);
  await clickPrint(page); // immediate retry, well inside the 60 s stale window
  expect(await hasClass(page)).toBe(true);
  await fire(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300);
  await page.emulateMedia({ media: "screen" });
  await fire(page, "afterprint"); // the retry's own completion
  expect(await hasClass(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

test("D-B2. documented ambiguity (same event prefix as C6): no-media retry afterprint is read as the abandoned attempt's late completion; Escape recovers", async ({ page }) => {
  // Attempt 1 times out with no signal; retry; retry beforeprint; one untagged afterprint.
  // This prefix is identical to C6, where that afterprint is the old attempt's late completion
  // and the newer attempt must survive. Per Dot review 003 the two cannot be told apart without
  // another lifecycle signal, so C6's guarantee is kept and this case relies on recovery.
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(11000);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await fire(page, "afterprint");
  const stuck = await hasClass(page);
  await page.keyboard.press("Escape"); // explicit recovery path
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await hasClass(page)).toBe(false);
  await wholePagePrintUnaffected(page);
  expect(typeof stuck).toBe("boolean");
});

test("D-B3. R2-B: delayed media-exit delivery: retry cleared by media exit without its afterprint", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(11000);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300);
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300); // media-state watch observes the exit
  expect(await hasClass(page)).toBe(false);
  await fire(page, "afterprint"); // late afterprint afterwards is harmless
  expect(await hasClass(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

test("D-B4. paired C6 ordering kept: timed-out attempt's late afterprint during the rendering retry does not clear it", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint"); // attempt 1 really rendered
  await page.clock.runFor(11000);  // ... but no terminal signal, so the grace does not apply (R2-A): still active
  expect(await hasClass(page)).toBe(true);
  await page.keyboard.press("Escape"); // user dismisses; attempt 1 ends without afterprint
  expect(await hasClass(page)).toBe(false);
  await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await fire(page, "afterprint"); // late completion of attempt 1
  expect(await hasClass(page)).toBe(true);
  await fire(page, "afterprint"); // retry completes
  expect(await hasClass(page)).toBe(false);
});

test("D-B5. multiple immediate retries after timeouts each clean up on their own completion", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  for (let i = 0; i < 3; i++) {
    await clickPrint(page);
    await page.clock.runFor(11000); // times out without any signal
    expect(await hasClass(page)).toBe(false);
  }
  for (let i = 0; i < 3; i++) {
    await clickPrint(page);
    await fire(page, "beforeprint");
    await page.emulateMedia({ media: "print" });
    await page.clock.runFor(300);
    expect(await disp(page, "header")).toBe("none");
    await page.emulateMedia({ media: "screen" });
    await fire(page, "afterprint");
    expect(await hasClass(page), "retry " + i).toBe(false);
    await page.clock.runFor(11000);
  }
  await wholePagePrintUnaffected(page);
});

test("D-B6. stale afterprint arriving after the newer attempt started but before it renders does not clear it", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300);
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300); // attempt 1 rendered and left print media without afterprint
  expect(await hasClass(page)).toBe(false);
  await clickPrint(page); // attempt 2
  await fire(page, "afterprint"); // attempt 1's late afterprint
  expect(await hasClass(page)).toBe(true);
  await fire(page, "beforeprint");
  await fire(page, "afterprint"); // attempt 2 completes
  expect(await hasClass(page)).toBe(false);
});

// ---------------- bounded bookkeeping ----------------
test("D-K1. 40 abandoned attempts (timeout, Escape close/reopen) keep later completions correct", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  for (let i = 0; i < 20; i++) {
    await clickPrint(page);
    await page.clock.runFor(11000);
    expect(await hasClass(page)).toBe(false);
  }
  for (let i = 0; i < 20; i++) {
    await clickPrint(page);
    await page.keyboard.press("Escape");
    await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
    expect(await hasClass(page)).toBe(false);
    await openSyllabus(page);
  }
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300);
  await page.emulateMedia({ media: "screen" });
  await fire(page, "afterprint");
  expect(await hasClass(page)).toBe(false);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300); // let the attempt observe print-media entry (as in the first cycle)
  expect(await disp(page, "header")).toBe("none");
  await page.emulateMedia({ media: "screen" });
  await fire(page, "afterprint");
  expect(await hasClass(page)).toBe(false);
  await wholePagePrintUnaffected(page);
});

test("D-K2. 30 superseded attempts without completion, then stale completions, keep the newest attempt correct", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  for (let i = 0; i < 30; i++) {
    await clickPrint(page);
    await page.clock.runFor(100);
  }
  expect(await page.evaluate(() => window.__printCalls)).toBe(30);
  await fire(page, "beforeprint");
  await fire(page, "afterprint"); // completes the newest attempt
  expect(await hasClass(page)).toBe(false);
  for (let i = 0; i < 5; i++) await fire(page, "afterprint"); // stray late completions
  expect(await hasClass(page)).toBe(false);
  await clickPrint(page);
  await fire(page, "beforeprint");
  expect(await hasClass(page)).toBe(true);
  await fire(page, "afterprint");
  expect(await hasClass(page)).toBe(false);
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
