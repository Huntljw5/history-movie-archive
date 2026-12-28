// MVHC-132 regression tests for the Copilot spot-check findings on PR #20:
// (1) analytics route pattern must accept every catalog pair P01..P135;
// (2) a stale afterprint from an earlier print attempt must not clear a newer attempt.
// PR #20 Round 4 adaptation: the syllabus prints from its own isolated iframe document and
// syllabus print attempts are serialized, so a newer attempt can only start after the earlier
// one ended (completion, start-grace timeout, Escape/Close). C4-C8 keep the same guarantee (a
// stale completion delivered to an earlier attempt's iframe never ends a newer attempt) under
// that contract; "active" = the newer attempt's own unreleased print iframe exists.
const { test, expect } = require("@playwright/test");
const h = require("./print_frame_helpers");
const origin = "http://127.0.0.1:4173";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await page.clock.install();
  await h.installHarness(page, "manual"); // non-blocking, lifecycle driven by the test
});
const route = page => page.evaluate(() => window.goatcounter.path(location.pathname));
async function setHash(page, hh) { await page.evaluate(x => history.replaceState(null, "", "/" + x), hh); }
const openSyllabus = h.openSyllabus, clickPrint = h.clickPrint;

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

test("C4. stale afterprint of attempt 1 does not end attempt 2 (attempt 2 starts after attempt 1 completed)", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);            // attempt 1
  await h.rememberActive(page, "a1");
  await h.fireActive(page, "beforeprint"); // attempt 1 rendering
  await clickPrint(page);            // declined while attempt 1 unresolved (serialized)
  expect(await h.callCount(page)).toBe(1);
  expect(await h.printActive(page)).toBe(true);
  await h.fireActive(page, "afterprint"); // attempt 1 completes
  expect(await h.printActive(page)).toBe(false);
  await clickPrint(page);            // attempt 2
  await h.fireActive(page, "beforeprint"); // attempt 2 rendering
  await h.fireRemembered(page, "a1", "afterprint"); // stale completion of attempt 1
  expect(await h.callCount(page)).toBe(2);
  expect(await h.printActive(page)).toBe(true);
  await page.emulateMedia({ media: "print" });
  expect(await page.locator("header").evaluate(el => getComputedStyle(el).display)).not.toBe("none");
  await h.fireActive(page, "afterprint"); // attempt 2 completes
  expect(await h.printActive(page)).toBe(false);
});

test("C5. attempt 2 started after attempt 1 ended while print media is active survives attempt 1's afterprint", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await h.rememberActive(page, "a1");
  await h.fireActive(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300);
  await clickPrint(page);            // declined while attempt 1 unresolved
  expect(await h.callCount(page)).toBe(1);
  await page.keyboard.press("Escape"); // end attempt 1 (dialog close)
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await h.printActive(page)).toBe(false);
  await openSyllabus(page);
  await clickPrint(page);            // attempt 2 inherits active print media
  await h.fireRemembered(page, "a1", "afterprint"); // stale completion of attempt 1
  await page.clock.runFor(300);
  expect(await h.printActive(page)).toBe(true);
  expect(await page.locator("header").evaluate(el => getComputedStyle(el).display)).not.toBe("none");
  await h.fireActive(page, "afterprint"); // attempt 2 completes
  expect(await h.printActive(page)).toBe(false);
});

test("C6. late afterprint of an attempt that timed out does not end a newer rendering attempt", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await h.rememberActive(page, "a1");
  await page.clock.runFor(11000);    // attempt 1 fallback ends it without afterprint
  expect(await h.printActive(page)).toBe(false);
  await clickPrint(page);            // attempt 2
  await h.fireActive(page, "beforeprint");
  await h.fireRemembered(page, "a1", "afterprint"); // late completion of attempt 1
  expect(await h.printActive(page)).toBe(true);
  await h.fireActive(page, "afterprint"); // attempt 2 completes
  expect(await h.printActive(page)).toBe(false);
});

test("C7. late afterprint after Escape closed the dialog does not end a reopened attempt", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await h.rememberActive(page, "a1");
  await page.clock.runFor(300);
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  await openSyllabus(page);
  await clickPrint(page);
  await h.fireActive(page, "beforeprint");
  await h.fireRemembered(page, "a1", "afterprint"); // late completion of the cancelled attempt
  expect(await h.printActive(page)).toBe(true);
  await h.fireActive(page, "afterprint");
  expect(await h.printActive(page)).toBe(false);
});

test("C8. an attempt that timed out and never produced afterprint stops blocking later attempts", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(11000);    // attempt 1 ends without afterprint, and none ever comes
  expect(await h.printActive(page)).toBe(false);
  await page.clock.runFor(61000);    // stale window passes
  await clickPrint(page);            // attempt 2
  expect(await h.callCount(page)).toBe(2);
  await h.fireActive(page, "beforeprint");
  await h.fireActive(page, "afterprint"); // attempt 2's own completion
  expect(await h.printActive(page)).toBe(false);
});

test("C9. normal page print afterprint with no syllabus print outstanding starts nothing; main-page events never end a syllabus print", async ({ page }) => {
  await page.goto("/"); await openSyllabus(page);
  await h.fireMain(page, "beforeprint");
  await h.fireMain(page, "afterprint");
  expect(await h.printActive(page)).toBe(false);
  await clickPrint(page);
  await h.fireActive(page, "beforeprint");
  await h.fireMain(page, "afterprint"); // ordinary main-page completion is not the iframe's
  expect(await h.printActive(page)).toBe(true);
  await h.fireActive(page, "afterprint");
  expect(await h.printActive(page)).toBe(false);
  await h.fireMain(page, "afterprint"); // extra stray afterprint
  expect(await h.printActive(page)).toBe(false);
});
