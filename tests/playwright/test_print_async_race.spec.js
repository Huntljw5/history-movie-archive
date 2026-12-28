// PR #89 async print race tests (Dot review): delayed print-media entry, overlapping/repeated
// attempts, stale timers, and cancel/error/Escape/close/timeout recovery.
// PR #20 Round 4 adaptation: the syllabus prints from its own isolated iframe document, and
// syllabus print attempts are serialized. "Active" = the attempt's own unreleased print iframe
// exists. Repeated clicks while an attempt is unresolved are declined (they no longer supersede
// it), so R3, R4 and R7 now assert that the declined click leaves the unresolved attempt intact
// and that a new attempt can start once it ends. Guarantees are unchanged: stale timers and
// stale completions never end a live attempt, and every recovery path still works.
const { test, expect } = require("@playwright/test");
const h = require("./print_frame_helpers");
const origin = "http://127.0.0.1:4173";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await page.clock.install();
  await h.installHarness(page, "manual"); // non-blocking stub: lifecycle driven by the test
});
const openSyllabus = h.openSyllabus, clickPrint = h.clickPrint;

test("R1. delayed print-media entry: the syllabus print stays active when print() returns before media flips", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  const c = (await h.calls(page))[0];
  expect({ frame: c.frame, printMedia: c.printMedia }).toEqual({ frame: true, printMedia: false });
  await page.clock.runFor(2000); // old zero-delay timer would already have cleared it here
  expect(await h.printActive(page)).toBe(true);
  await h.fireActive(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(500);
  expect(await h.printActive(page)).toBe(true);
  expect(await h.disp(page, "header")).not.toBe("none"); // main page never takes the syllabus layout
  await page.emulateMedia({ media: "screen" });
  await h.fireActive(page, "afterprint");
  expect(await h.printActive(page)).toBe(false);
  await h.wholePagePrintUnaffected(page);
});

test("R2. delayed entry ended by leaving print media alone (no afterprint)", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(1500);
  expect(await h.printActive(page)).toBe(true);
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300); // print rendering lasts longer than one watch interval
  expect(await h.printActive(page)).toBe(true);
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300); // allow the attempt's media-state watch to observe the exit
  expect(await h.printActive(page)).toBe(false);
});

test("R3. repeated click while unresolved is declined: attempt #1 fallback timer still ends attempt #1 only", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);            // attempt 1, schedules 10 s start grace
  await h.rememberActive(page, "a1");
  await page.clock.runFor(6000);
  await clickPrint(page);            // declined: attempt 1 unresolved
  expect(await h.callCount(page)).toBe(1);
  expect(await h.statusText(page)).toContain("still open");
  await page.clock.runFor(5000);     // t=11s: attempt 1 never started, start grace ends it
  expect(await h.printActive(page)).toBe(false);
  await clickPrint(page);            // attempt 2 after attempt 1 ended
  expect(await h.callCount(page)).toBe(2);
  await h.fireRemembered(page, "a1", "afterprint"); // stale completion of attempt 1
  expect(await h.printActive(page)).toBe(true);
  await h.fireActive(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  expect(await h.printActive(page)).toBe(true);
  await h.fireActive(page, "afterprint");
  expect(await h.printActive(page)).toBe(false);
});

test("R4. repeated click declined; late afterprint of attempt #1 does not end attempt #2", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await h.rememberActive(page, "a1");
  await page.clock.runFor(300);
  await clickPrint(page);            // declined
  expect(await h.callCount(page)).toBe(1);
  expect(await h.printActive(page)).toBe(true);
  await h.fireActive(page, "afterprint"); // attempt 1 completes
  expect(await h.printActive(page)).toBe(false);
  await clickPrint(page);            // attempt 2
  expect(await h.callCount(page)).toBe(2);
  await h.fireRemembered(page, "a1", "afterprint"); // stale completion from attempt #1
  await page.clock.runFor(100);
  expect(await h.printActive(page)).toBe(true);
  await h.fireActive(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  expect(await h.printActive(page)).toBe(true);
  await h.fireActive(page, "afterprint"); // attempt #2 completes
  expect(await h.printActive(page)).toBe(false);
});

test("R5. Escape / cancel during a delayed-entry attempt ends and invalidates it", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(500);
  expect(await h.printActive(page)).toBe(true);
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await h.printActive(page)).toBe(false);
  await openSyllabus(page);
  await page.emulateMedia({ media: "print" });
  expect(await h.printActive(page)).toBe(false);
  expect(await h.disp(page, "header")).not.toBe("none");
});

test("R6. Close button during an active delayed-entry attempt ends it", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(500);
  expect(await h.printActive(page)).toBe(true);
  await page.locator("#wlSyllabusDlg").getByRole("button", { name: "Close" }).click();
  // PR #20 Round 2: the dialog close event is queued as a task, and a fixed 50 ms fake-clock
  // wait flaked under stress. Assert the same guarantee (the attempt is ended by the close)
  // with a bounded poll: advance the fake clock in 10 ms steps, at most 200 steps (2 s of
  // fake time), and fail if the attempt is still active at the bound. Not weakened: it still
  // requires the end, still requires the dialog to be closed, and still fails if the end
  // depends on the 10 s fallback.
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  let clearedAfterMs = null;
  for (let elapsed = 0; elapsed <= 2000; elapsed += 10) {
    if (!(await h.printActive(page))) { clearedAfterMs = elapsed; break; }
    await page.clock.runFor(10);
  }
  expect(clearedAfterMs, "syllabus print attempt ended within 2 s of fake time after Close").not.toBeNull();
  expect(await h.printActive(page)).toBe(false);
  await page.clock.runFor(15000);
  expect(await h.printActive(page)).toBe(false);
});

test("R7. print() throwing on a later attempt ends it; a declined click never reaches print()", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(300);
  await page.evaluate(() => { window.__printThrows = true; });
  await clickPrint(page);            // declined while attempt 1 unresolved: print() not called
  expect(await h.callCount(page)).toBe(1);
  expect(await h.printActive(page)).toBe(true);
  await h.fireActive(page, "afterprint"); // attempt 1 completes
  expect(await h.printActive(page)).toBe(false);
  const failure = page.waitForEvent("pageerror");
  await clickPrint(page);            // attempt 2 throws
  expect((await failure).message).toContain("synthetic print failure");
  expect(await h.callCount(page)).toBe(2);
  expect(await h.printActive(page)).toBe(false);
  await page.clock.runFor(15000);
  expect(await h.printActive(page)).toBe(false);
});

test("R8. bounded fallback timeout ends an attempt whose rendering never starts", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(9000);
  expect(await h.printActive(page)).toBe(true);
  await page.clock.runFor(1500);
  expect(await h.printActive(page)).toBe(false);
});

test("R9. fallback never ends the attempt while print media is still active; ends after leaving it", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(20000);
  expect(await h.printActive(page)).toBe(true);
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300); // allow the attempt's media-state watch to observe the exit
  expect(await h.printActive(page)).toBe(false);
});

test("R10. blocking print (beforeprint + afterprint inside print()) ends immediately", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await page.evaluate(() => { window.__printMode = "blocking"; });
  await clickPrint(page);
  expect(await h.callCount(page)).toBe(1);
  expect(await h.printActive(page)).toBe(false);
  expect(await h.activeFrameCount(page)).toBe(0);
});
