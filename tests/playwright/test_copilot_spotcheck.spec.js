// MVHC-132 regression tests for the Copilot spot-check findings on PR #20:
// (1) analytics route pattern must accept every catalog pair P01..P135;
// (2) a stale afterprint from an earlier print attempt must not clear a newer attempt.
const { test, expect } = require("@playwright/test");
const origin = "http://127.0.0.1:4173";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await page.clock.install();
  await page.addInitScript(() => {
    localStorage.setItem("hwmg.saved", JSON.stringify(["P01"]));
    window.__printCalls = 0;
    window.print = function () { window.__printCalls += 1; }; // non-blocking, lifecycle driven by the test
  });
});
const hasClass = page => page.evaluate(() => document.body.classList.contains("wl-printing"));
const fire = (page, ev) => page.evaluate(e => window.dispatchEvent(new Event(e)), ev);
const route = page => page.evaluate(() => window.goatcounter.path(location.pathname));
async function setHash(page, h) { await page.evaluate(x => history.replaceState(null, "", "/" + x), h); }
async function openSyllabus(page) {
  await page.getByRole("button", { name: "Study Syllabus" }).click();
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
}
// Works while print media hides the dialog actions.
const clickPrint = page => page.evaluate(() => [...document.querySelectorAll("#wlSyllabusDlg button")].find(b => b.textContent.includes("Print")).click());

test("C1. every catalog pair P01..P135 is reported as its canonical #pair route", async ({ page }) => {
  await page.goto("/");
  const ids = await page.evaluate(() => DATA.pairs.map(p => p.pair_id));
  expect(ids.length).toBe(135);
  const wrong = [];
  for (const id of ids) {
    await setHash(page, "#pair=" + id);
    const got = await route(page);
    if (got !== "/#pair=" + id) wrong.push(id + " -> " + got);
  }
  expect(wrong).toEqual([]);
});

test("C2. previously rejected P106-P109, P116-P119, P126-P129 keep attribution; out-of-range and malformed ids fall back", async ({ page }) => {
  await page.goto("/");
  for (const id of ["P106", "P107", "P108", "P109", "P116", "P117", "P118", "P119", "P126", "P127", "P128", "P129"]) {
    await setHash(page, "#pair=" + id);
    expect(await route(page), id).toBe("/#pair=" + id);
  }
  for (const bad of ["#pair=P00", "#pair=P136", "#pair=P199", "#pair=P1", "#pair=P0106", "#pair=P106&utm_source=x", "#pair=p106", "#pair=P106%20", "#pair=%50%31%30%36"]) {
    await setHash(page, bad);
    expect(await route(page), bad).toBe("/");
  }
});

// C3 adapted in PR #20 Round 2 (was: "UTM query is stripped and the canonical pair hash is still
// reported"). Dot review 003 asked for the privacy-preserving fail-closed rule instead of URL
// rewriting: a noncanonical (UTM) query now SUPPRESSES analytics and the URL is left unchanged.
// Same scenario and the same privacy guarantee (no UTM value is ever transmitted), plus an
// explicit check that count.js is not injected. Canonical behaviour is covered by D-U1.
test("C3. UTM query is left unchanged, analytics is suppressed, and the canonical pair hash is still computed", async ({ page }) => {
  await page.goto("/?utm_source=newsletter&utm_medium=email&utm_campaign=x#pair=P107");
  expect(await page.evaluate(() => location.search)).toBe("?utm_source=newsletter&utm_medium=email&utm_campaign=x");
  expect(await page.evaluate(() => location.hash)).toBe("#pair=P107");
  expect(await page.evaluate(() => document.querySelectorAll('script[src*="count.js"], script[data-goatcounter]').length)).toBe(0);
  expect(await page.evaluate(() => window.goatcounter.no_onload)).toBe(true);
  expect(await route(page)).toBe("/#pair=P107");
  await page.goto("/?utm_source=newsletter#pair=P126");
  expect(await page.evaluate(() => location.search)).toBe("?utm_source=newsletter");
  expect(await page.evaluate(() => document.querySelectorAll('script[src*="count.js"], script[data-goatcounter]').length)).toBe(0);
  expect(await route(page)).toBe("/#pair=P126");
});

test("C4. stale afterprint after the newer attempt has seen beforeprint does not clear it", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);            // attempt 1
  await fire(page, "beforeprint");   // attempt 1 rendering
  await clickPrint(page);            // attempt 2
  await fire(page, "beforeprint");   // attempt 2 rendering
  await fire(page, "afterprint");    // stale completion of attempt 1
  expect(await page.evaluate(() => window.__printCalls)).toBe(2);
  expect(await hasClass(page)).toBe(true);
  await page.emulateMedia({ media: "print" });
  expect(await page.locator("header").evaluate(el => getComputedStyle(el).display)).toBe("none");
  await fire(page, "afterprint");    // attempt 2 completes
  expect(await hasClass(page)).toBe(false);
});

test("C5. newer attempt started while print media is active survives the earlier attempt's afterprint", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  await clickPrint(page);            // attempt 2 inherits active print media
  await fire(page, "afterprint");    // stale completion of attempt 1
  expect(await hasClass(page)).toBe(true);
  expect(await page.locator("header").evaluate(el => getComputedStyle(el).display)).toBe("none");
  await fire(page, "afterprint");    // attempt 2 completes
  expect(await hasClass(page)).toBe(false);
});

test("C6. late afterprint of an attempt that timed out does not clear a newer rendering attempt", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(11000);    // attempt 1 fallback ends it without afterprint
  expect(await hasClass(page)).toBe(false);
  await clickPrint(page);            // attempt 2
  await fire(page, "beforeprint");
  await fire(page, "afterprint");    // late completion of attempt 1
  expect(await hasClass(page)).toBe(true);
  await fire(page, "afterprint");    // attempt 2 completes
  expect(await hasClass(page)).toBe(false);
});

test("C7. late afterprint after Escape closed the dialog does not clear a reopened attempt", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(300);
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  await openSyllabus(page);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await fire(page, "afterprint");    // late completion of the cancelled attempt
  expect(await hasClass(page)).toBe(true);
  await fire(page, "afterprint");
  expect(await hasClass(page)).toBe(false);
});

test("C8. an attempt that timed out and never produced afterprint stops blocking later completions", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(11000);    // attempt 1 ends without afterprint, and none ever comes
  expect(await hasClass(page)).toBe(false);
  await page.clock.runFor(61000);    // stale window passes
  await clickPrint(page);            // attempt 2
  await fire(page, "beforeprint");
  await fire(page, "afterprint");    // attempt 2's own completion
  expect(await hasClass(page)).toBe(false);
});

test("C9. normal page print afterprint with no syllabus print outstanding leaves wl-printing off", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await fire(page, "beforeprint");
  await fire(page, "afterprint");
  expect(await hasClass(page)).toBe(false);
  await clickPrint(page);
  await fire(page, "beforeprint");
  await fire(page, "afterprint");
  expect(await hasClass(page)).toBe(false);
  await fire(page, "afterprint");    // extra stray afterprint
  expect(await hasClass(page)).toBe(false);
});
