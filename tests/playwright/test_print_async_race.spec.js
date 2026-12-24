// PR #89 async print race tests (Dot review): delayed print-media entry, overlapping/repeated
// attempts, stale timers, and cancel/error/Escape/close/timeout recovery. window.print() is stubbed.
const { test, expect } = require("@playwright/test");
const origin = "http://127.0.0.1:4173";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await page.clock.install();
  await page.addInitScript(() => {
    localStorage.setItem("hwmg.saved", JSON.stringify(["P01"]));
    window.__printCalls = [];
    // Non-blocking stub: returns synchronously, fires no beforeprint/afterprint (async lifecycle driven by the test).
    window.print = function () {
      window.__printCalls.push({ wlPrinting: document.body.classList.contains("wl-printing"), printMedia: matchMedia("print").matches });
      if (window.__printThrows) throw new Error("synthetic print failure");
    };
  });
});
const hasClass = page => page.evaluate(() => document.body.classList.contains("wl-printing"));
const disp = (page, sel) => page.locator(sel).evaluate(el => getComputedStyle(el).display);
async function openSyllabus(page) {
  await page.getByRole("button", { name: "Study Syllabus" }).click();
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
}
const clickPrint = page => page.locator("#wlSyllabusDlg").getByRole("button", { name: "Print / Save as PDF" }).click();
const fire = (page, ev) => page.evaluate(e => window.dispatchEvent(new Event(e)), ev);

test("R1. delayed print-media entry: wl-printing survives print() returning before media flips", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  expect(await page.evaluate(() => window.__printCalls[0])).toEqual({ wlPrinting: true, printMedia: false });
  await page.clock.runFor(2000); // old zero-delay timer would already have cleared it here
  expect(await hasClass(page)).toBe(true);
  await fire(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(500);
  expect(await hasClass(page)).toBe(true);
  expect(await disp(page, "header")).toBe("none");
  expect(await disp(page, "#wlSyllabusDlg")).not.toBe("none");
  await page.emulateMedia({ media: "screen" });
  await fire(page, "afterprint");
  expect(await hasClass(page)).toBe(false);
  await page.emulateMedia({ media: "print" });
  expect(await disp(page, "header")).not.toBe("none"); // back to ordinary whole-page print
});

test("R2. delayed entry cleared by leaving print media alone (no afterprint)", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(1500);
  expect(await hasClass(page)).toBe(true);
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(300); // print rendering lasts longer than one watch interval
  expect(await hasClass(page)).toBe(true);
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300); // allow the attempt's media-state watch to observe the exit
  expect(await hasClass(page)).toBe(false);
});

test("R3. overlapping attempts: attempt #1 fallback timer cannot clear attempt #2", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);            // attempt 1, schedules 10 s fallback
  await page.clock.runFor(6000);
  await clickPrint(page);            // attempt 2 at t=6s
  expect((await page.evaluate(() => window.__printCalls)).length).toBe(2);
  await page.clock.runFor(5000);     // t=11s: attempt 1's fallback would fire now if stale
  expect(await hasClass(page)).toBe(true);
  await fire(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  expect(await hasClass(page)).toBe(true);
  expect(await disp(page, "header")).toBe("none");
  await fire(page, "afterprint");
  expect(await hasClass(page)).toBe(false);
});

test("R4. repeated attempt before delayed media entry; late afterprint of attempt #1 does not cancel attempt #2", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(300);
  await clickPrint(page);
  await fire(page, "afterprint");    // stale completion from attempt #1
  await page.clock.runFor(100);
  expect(await hasClass(page)).toBe(true);
  await fire(page, "beforeprint");
  await page.emulateMedia({ media: "print" });
  expect(await hasClass(page)).toBe(true);
  await fire(page, "afterprint");    // attempt #2 completes
  expect(await hasClass(page)).toBe(false);
});

test("R5. Escape / cancel during a delayed-entry attempt clears and invalidates it", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(500);
  expect(await hasClass(page)).toBe(true);
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await hasClass(page)).toBe(false);
  await openSyllabus(page);
  await page.emulateMedia({ media: "print" });
  expect(await hasClass(page)).toBe(false);
  expect(await disp(page, "header")).not.toBe("none");
});

test("R6. Close button during an active delayed-entry attempt clears wl-printing", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(500);
  expect(await hasClass(page)).toBe(true);
  await page.locator("#wlSyllabusDlg").getByRole("button", { name: "Close" }).click();
  // PR #20 Round 2: the dialog close event is queued as a task, and a fixed 50 ms fake-clock
  // wait flaked under stress. Assert the same guarantee (wl-printing is removed by the close)
  // with a bounded poll: advance the fake clock in 10 ms steps, at most 200 steps (2 s of
  // fake time), and fail if the class is still set at the bound. Not weakened: it still
  // requires removal, still requires the dialog to be closed, and still fails if removal
  // depends on the 10 s fallback.
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  let clearedAfterMs = null;
  for (let elapsed = 0; elapsed <= 2000; elapsed += 10) {
    if (!(await hasClass(page))) { clearedAfterMs = elapsed; break; }
    await page.clock.runFor(10);
  }
  expect(clearedAfterMs, "wl-printing removed within 2 s of fake time after Close").not.toBeNull();
  expect(await hasClass(page)).toBe(false);
  await page.clock.runFor(15000);
  expect(await hasClass(page)).toBe(false);
});

test("R7. window.print() throwing on a repeated attempt clears wl-printing", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(300);
  await page.evaluate(() => { window.__printThrows = true; });
  const failure = page.waitForEvent("pageerror");
  await clickPrint(page);
  expect((await failure).message).toContain("synthetic print failure");
  expect(await hasClass(page)).toBe(false);
  await page.clock.runFor(15000);
  expect(await hasClass(page)).toBe(false);
});

test("R8. bounded fallback timeout clears an attempt whose rendering never starts", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.clock.runFor(9000);
  expect(await hasClass(page)).toBe(true);
  await page.clock.runFor(1500);
  expect(await hasClass(page)).toBe(false);
});

test("R9. fallback never clears while print media is still active; clears after leaving it", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await clickPrint(page);
  await page.emulateMedia({ media: "print" });
  await page.clock.runFor(20000);
  expect(await hasClass(page)).toBe(true);
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300); // allow the attempt's media-state watch to observe the exit
  expect(await hasClass(page)).toBe(false);
});

test("R10. blocking print (beforeprint + afterprint inside print()) clears immediately", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await page.evaluate(() => {
    window.print = function () {
      window.dispatchEvent(new Event("beforeprint"));
      window.__during = document.body.classList.contains("wl-printing");
      window.dispatchEvent(new Event("afterprint"));
    };
  });
  await clickPrint(page);
  expect(await page.evaluate(() => window.__during)).toBe(true);
  expect(await hasClass(page)).toBe(false);
});
