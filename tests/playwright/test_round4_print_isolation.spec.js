// PR #20 Round 4 acceptance tests (Dot bridge PR #138 reply, owner-approved bounded correction):
// isolated syllabus print document + serialized syllabus print attempts.
//  CP-1  long first attempt (beforeprint, >= 61 s), then a retry, then the first attempt's delayed
//        completion: the retry must keep its syllabus document (High r5049399464);
//  CP-2  nine or more attempts with beforeprint each, older completions arriving in order and out
//        of order: the rendering attempt must keep its document (High r5049399495);
//  CP-3b no-media ambiguous prefix (R2-B partial): the retry's own completion ends it, and ordinary
//        whole-page print is normal before any Escape;
//  plus serialization, declined-click status, recovery, print-document content safety, bounded
//  released frames, and ordinary main-page printing during and after every state.
// Synthetic headless Chromium only; the iframe print() is stubbed; fake clock.
const { test, expect } = require("@playwright/test");
const h = require("./print_frame_helpers");
const origin = "http://127.0.0.1:4173";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await page.clock.install();
  await h.installHarness(page, "manual");
});
const active = h.printActive;

async function syllabusDocIntact(page) {
  return page.evaluate(() => {
    const f = [...document.querySelectorAll("iframe.wl-print-frame")].find(x => !x.hasAttribute("data-wl-print-released"));
    if (!f) return false;
    const d = f.contentDocument;
    return !!d && d.body.innerText.includes("Study Syllabus") && d.querySelectorAll("button, .wl-actions, script").length === 0;
  });
}

for (const secs of [30, 61, 120, 600]) {
  test("R4-CP1. first attempt open " + secs + " s, retry declined, delayed completion of attempt 1 ends only attempt 1", async ({ page }) => {
    await page.goto("/"); await h.openSyllabus(page);
    await h.clickPrint(page); await h.rememberActive(page, "a1");
    await h.fireActive(page, "beforeprint");
    await page.clock.runFor(secs * 1000);
    expect(await active(page)).toBe(true); // R2-A: started attempt is not torn down by time
    await h.clickPrint(page); // retry while unresolved: declined, not superseded
    expect(await h.callCount(page)).toBe(1);
    expect(await h.statusText(page)).toContain("still open");
    expect(await syllabusDocIntact(page)).toBe(true);
    await h.fireRemembered(page, "a1", "afterprint"); // attempt 1 completes
    expect(await active(page)).toBe(false);
    await h.clickPrint(page); // retry after terminal state is accepted
    expect(await h.callCount(page)).toBe(2);
    await h.fireActive(page, "beforeprint");
    await page.emulateMedia({ media: "print" });
    await page.clock.runFor(300);
    expect(await syllabusDocIntact(page)).toBe(true);
    await h.fireRemembered(page, "a1", "afterprint"); // delayed duplicate completion of attempt 1
    expect(await active(page)).toBe(true);
    expect(await syllabusDocIntact(page)).toBe(true);
    await h.wholePagePrintUnaffected(page);
    await page.emulateMedia({ media: "print" });
    await h.fireActive(page, "afterprint");
    expect(await active(page)).toBe(false);
  });
}

for (const n of [8, 9, 12, 30]) {
  for (const order of ["in-order", "reverse"]) {
    test("R4-CP2. " + n + " rapid clicks with beforeprint each (" + order + " stray completions): only one attempt exists and completes on its own", async ({ page }) => {
      await page.goto("/"); await h.openSyllabus(page);
      await h.clickPrint(page); await h.rememberActive(page, "a1");
      await h.fireActive(page, "beforeprint");
      for (let i = 1; i < n; i++) { await h.clickPrint(page); await page.clock.runFor(200); }
      expect(await h.callCount(page)).toBe(1); // serialized: every later click declined
      expect(await h.activeFrameCount(page)).toBe(1);
      await page.emulateMedia({ media: "print" });
      await page.clock.runFor(300);
      expect(await syllabusDocIntact(page)).toBe(true);
      const idx = [...Array(n - 1).keys()];
      if (order === "reverse") idx.reverse();
      for (const k of idx) {
        await h.fireMain(page, k % 2 ? "afterprint" : "beforeprint");
        expect(await active(page), "after stray event " + k).toBe(true);
      }
      expect(await syllabusDocIntact(page)).toBe(true);
      await h.fireActive(page, "afterprint");
      expect(await active(page)).toBe(false);
      await h.wholePagePrintUnaffected(page);
    });
  }
}

test("R4-CP3b. no-media ambiguous prefix: the retry's own afterprint ends the retry; ordinary print normal before Escape", async ({ page }) => {
  await page.goto("/"); await h.openSyllabus(page);
  await h.clickPrint(page); await h.rememberActive(page, "a1");
  await page.clock.runFor(11000); // attempt 1 times out with no signal
  expect(await active(page)).toBe(false);
  await h.clickPrint(page);
  await h.fireActive(page, "beforeprint");
  await h.fireActive(page, "afterprint"); // untagged in the old design; owned by the retry's iframe now
  expect(await active(page)).toBe(false);
  await page.clock.runFor(10500);
  expect(await active(page)).toBe(false);
  await h.wholePagePrintUnaffected(page); // before any Escape
  await h.fireRemembered(page, "a1", "afterprint"); // attempt 1's late completion afterwards
  expect(await active(page)).toBe(false);
  await h.wholePagePrintUnaffected(page);
});

test("R4-CP3b-late. old completion arriving before the retry's own does not end the retry early, and the retry still ends", async ({ page }) => {
  await page.goto("/"); await h.openSyllabus(page);
  await h.clickPrint(page); await h.rememberActive(page, "a1");
  await page.clock.runFor(11000);
  await h.clickPrint(page);
  await h.fireActive(page, "beforeprint");
  await h.fireRemembered(page, "a1", "afterprint");
  expect(await active(page)).toBe(true);
  await h.fireActive(page, "afterprint");
  expect(await active(page)).toBe(false);
});

test("R4-ISO. ordinary Ctrl+P during an unresolved syllabus print prints the normal page, before any Escape", async ({ page }) => {
  await page.goto("/"); await h.openSyllabus(page);
  await h.clickPrint(page);
  await h.fireActive(page, "beforeprint");
  await page.clock.runFor(90000); // long preview
  expect(await active(page)).toBe(true);
  await h.fireMain(page, "beforeprint");
  await page.emulateMedia({ media: "print" }); // main-page print preview
  expect(await h.mainClass(page)).toBe(false);
  expect(await h.disp(page, "header")).not.toBe("none");
  expect(await h.disp(page, "main")).not.toBe("none");
  expect(await h.disp(page, "#wlTools")).not.toBe("none");
  expect(await page.evaluate(() => [...document.querySelectorAll("iframe.wl-print-frame")].filter(f => getComputedStyle(f).display !== "none").length)).toBe(0);
  await h.fireMain(page, "afterprint");
  expect(await active(page)).toBe(true); // main-page completion does not end the syllabus print
  expect(await syllabusDocIntact(page)).toBe(true);
  // Note: print media is page-wide, so leaving it ends the syllabus attempt through its own
  // media-exit rule (the same signal its preview closing would give). Ordinary output stays normal.
  await page.emulateMedia({ media: "screen" });
  await page.clock.runFor(300);
  await h.wholePagePrintUnaffected(page);
});

test("R4-SER. declined click shows status; status clears when the attempt ends; retry then works", async ({ page }) => {
  await page.goto("/"); await h.openSyllabus(page);
  expect(await h.statusText(page)).toBe("");
  await h.clickPrint(page);
  await h.clickPrint(page);
  expect(await h.callCount(page)).toBe(1);
  expect(await h.statusText(page)).toContain("still open");
  await expect(page.locator("#wlSyllabusDlg .wl-print-status")).toHaveAttribute("aria-live", "polite");
  await h.fireActive(page, "beforeprint");
  await h.fireActive(page, "afterprint");
  expect(await active(page)).toBe(false);
  expect(await h.statusText(page)).toBe("");
  await h.clickPrint(page);
  expect(await h.callCount(page)).toBe(2);
  expect(await active(page)).toBe(true);
});

test("R4-REC. Escape and Close recover a stuck started attempt and allow a new print", async ({ page }) => {
  await page.goto("/"); await h.openSyllabus(page);
  await h.clickPrint(page); await h.rememberActive(page, "a1");
  await h.fireActive(page, "beforeprint");
  await page.clock.runFor(120000);
  await h.clickPrint(page);
  expect(await h.callCount(page)).toBe(1);
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await active(page)).toBe(false);
  await h.openSyllabus(page);
  await h.clickPrint(page);
  expect(await h.callCount(page)).toBe(2);
  await h.fireRemembered(page, "a1", "afterprint");
  expect(await active(page)).toBe(true);
  await h.clickDialogButton(page, "Close");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  let ended = false;
  for (let t = 0; t <= 2000 && !ended; t += 10) { ended = !(await active(page)); if (!ended) await page.clock.runFor(10); }
  expect(ended).toBe(true);
  await h.wholePagePrintUnaffected(page);
});

test("R4-SAFE. print document is a static copy: no buttons, scripts or dialog actions; main dialog unchanged; focus stays on Print", async ({ page }) => {
  await page.goto("/"); await h.openSyllabus(page);
  const before = await page.locator("#wlSyllabusDlg").innerHTML();
  await page.locator("#wlSyllabusDlg").getByRole("button", { name: "Print / Save as PDF" }).focus();
  await h.clickPrint(page);
  const info = await page.evaluate(() => {
    const f = document.querySelector("iframe.wl-print-frame");
    const d = f.contentDocument;
    return {
      scripts: d.querySelectorAll("script").length,
      buttons: d.querySelectorAll("button").length,
      actions: d.querySelectorAll(".wl-actions").length,
      status: d.querySelectorAll(".wl-print-status").length,
      links: d.querySelectorAll("a").length,
      handlers: [...d.querySelectorAll("*")].filter(e => [...e.attributes].some(a => a.name.startsWith("on"))).length,
      hidden: f.getAttribute("aria-hidden"),
    };
  });
  expect(info.scripts).toBe(0);
  expect(info.buttons).toBe(0);
  expect(info.actions).toBe(0);
  expect(info.status).toBe(0);
  expect(info.handlers).toBe(0);
  expect(info.hidden).toBe("true");
  expect(await page.locator("#wlSyllabusDlg").innerHTML()).toBe(before);
  expect(await page.evaluate(() => document.activeElement && document.activeElement.textContent)).toContain("Print");
});

test("R4-BOUND. released print iframes stay bounded and are removed after the release grace", async ({ page }) => {
  await page.goto("/"); await h.openSyllabus(page);
  for (let i = 0; i < 25; i++) {
    await h.clickPrint(page);
    await h.fireActive(page, "beforeprint");
    await h.fireActive(page, "afterprint");
    expect(await active(page)).toBe(false);
    expect(await h.frameCount(page)).toBeLessThanOrEqual(3);
  }
  await page.clock.runFor(61000);
  expect(await h.frameCount(page)).toBe(0);
  await h.clickPrint(page);
  expect(await active(page)).toBe(true);
  await h.fireActive(page, "afterprint");
  expect(await active(page)).toBe(false);
});

test("R4-THROW. print() throwing releases the attempt; the next print is accepted", async ({ page }) => {
  await page.goto("/"); await h.openSyllabus(page);
  await page.evaluate(() => { window.__printThrows = true; });
  const failure = page.waitForEvent("pageerror");
  await h.clickPrint(page);
  expect((await failure).message).toContain("synthetic print failure");
  expect(await active(page)).toBe(false);
  await page.evaluate(() => { window.__printThrows = false; });
  await h.clickPrint(page);
  expect(await h.callCount(page)).toBe(2);
  expect(await active(page)).toBe(true);
});

test("R4-BLOCK. blocking iframe print (beforeprint + afterprint inside print()) ends immediately and leaves no active frame", async ({ page }) => {
  await page.goto("/"); await h.openSyllabus(page);
  await page.evaluate(() => { window.__printMode = "blocking"; });
  await h.clickPrint(page);
  expect(await h.callCount(page)).toBe(1);
  expect(await active(page)).toBe(false);
  await h.clickPrint(page);
  expect(await h.callCount(page)).toBe(2);
  await h.wholePagePrintUnaffected(page);
});
