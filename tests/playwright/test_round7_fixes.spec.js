// PR #20 Round 7 checks (Jeff, Dec 29, 2026, 5:02 PM CT: one focused round with two items).
//  1. PRINT RECOVERY: an overlapped syllabus print attempt must self-recover without Escape/Close.
//     - the attempt's own trusted frame afterprint ends it when it is attributable to the attempt
//       (no late main-page delivery is still owed for that attempt);
//     - a late trusted child afterprint owed to an overlapping main-page print is still ignored;
//     - a bounded fallback (20 s after the overlapping main-page print closed, only when no print
//       is in progress and the page is visible) ends an overlapped attempt that never got an
//       attributable completion, so reprinting works without user action;
//     - no duplicate prints.
//  Synthetic saved list only (P01). Headless Chromium; page.pdf() is the native print-to-PDF path.
const { test, expect } = require("@playwright/test");
const h = require("./print_frame_helpers");
const origin = "http://127.0.0.1:4173";

test.describe.configure({ timeout: 180000 });

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
});

// Records native lifecycle events. The frame's print() is stubbed (attempt stays unresolved) but
// the native print is kept so the test can later run the attempt's OWN native print lifecycle.
// delayChildAfterprintMs delays delivery of trusted child-frame afterprint events to the app.
function r7Probe(opts) {
  localStorage.setItem("hwmg.saved", JSON.stringify(["P01"]));
  window.__r7 = [];
  window.__r7native = new WeakMap();
  const t0 = performance.now();
  const rec = (who, ev, e) => window.__r7.push({ t: Math.round(performance.now() - t0), who, ev, trusted: e ? e.isTrusted : null });
  const add = EventTarget.prototype.addEventListener;
  const patched = new WeakSet();
  function patchChild(w) {
    if (!w || patched.has(w)) return;
    patched.add(w);
    const cadd = w.addEventListener;
    w.addEventListener = function (type, listener, o) {
      if (type === "afterprint" && opts.delayChildAfterprintMs && this === w) {
        return cadd.call(w, type, function (e) {
          if (e.isTrusted) setTimeout(() => { rec("probe", "late child afterprint delivered", e); listener.call(w, e); }, opts.delayChildAfterprintMs);
          else listener.call(w, e);
        }, o);
      }
      return cadd.call(this, type, listener, o);
    };
  }
  for (const ev of ["beforeprint", "afterprint"]) add.call(window, ev, e => rec("main", ev, e));
  const ddesc = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, "contentDocument");
  Object.defineProperty(HTMLIFrameElement.prototype, "contentDocument", {
    configurable: true,
    get() {
      const d = ddesc.get.call(this);
      if (this.classList.contains("wl-print-frame") && d && !d.__r7) {
        d.__r7 = true;
        const close = d.close;
        d.close = function () {
          const r = close.call(this);
          patchChild(this.defaultView);
          const w = this.defaultView;
          const id = w.frameElement ? w.frameElement.id : "?";
          for (const ev of ["beforeprint", "afterprint"]) add.call(w, ev, e => rec(id, ev, e));
          const pr = w.print;
          window.__r7native.set(w, pr);
          w.print = function () { rec(id, "print() stub", null); return undefined; };
          return r;
        };
      }
      return d;
    }
  });
}

const frameState = page => page.evaluate(() => [...document.querySelectorAll("iframe.wl-print-frame")].map(f => ({
  id: f.id, released: f.hasAttribute("data-wl-print-released"),
})));
const activeFrames = async page => (await frameState(page)).filter(f => !f.released);
const events = page => page.evaluate(() => window.__r7);
const printCalls = async page => (await events(page)).filter(e => e.ev === "print() stub").length;

async function syllabusAttempt(page) {
  await page.goto("/");
  await h.openSyllabus(page);
  await h.clickPrint(page);
  await page.evaluate(() => {
    const f = [...document.querySelectorAll("iframe.wl-print-frame")].find(x => !x.hasAttribute("data-wl-print-released"));
    f.contentWindow.dispatchEvent(new Event("beforeprint"));
  });
  const a = await activeFrames(page);
  expect(a).toHaveLength(1);
  return a[0].id;
}
async function nativeMainPrint(page, testInfo, name) {
  await page.pdf({ path: testInfo.outputPath(name + ".pdf") });
  await page.waitForTimeout(500);
}
// Runs the attempt's own native print lifecycle in its frame (trusted beforeprint + afterprint).
const ownNativePrint = (page, id) => page.evaluate(fid => {
  const f = document.getElementById(fid);
  const w = f.contentWindow;
  window.__r7native.get(w).call(w);
}, id);
// Delivers a trusted-like late child afterprint that the page cannot tell from a native one is not
// possible from script; instead the delayed native delivery (probe) is used for stale events.

test("R7-1a. overlapped attempt ends on its own trusted frame afterprint (attributable: the main print's child delivery arrived in its window), no Escape", async ({ page }, testInfo) => {
  await page.addInitScript(r7Probe, {});
  const id = await syllabusAttempt(page);
  await nativeMainPrint(page, testInfo, "r7-1a");
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]);
  const ev = await events(page);
  expect(ev.some(e => e.who === id && e.ev === "afterprint" && e.trusted === true)).toBe(true); // main print delivered to child
  await ownNativePrint(page, id);
  await expect.poll(async () => (await activeFrames(page)).length, { timeout: 3000 }).toBe(0);
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible(); // no Escape / Close was used
});

test("R7-1b. retry works after the overlapped attempt recovered on its own completion; no duplicate prints", async ({ page }, testInfo) => {
  await page.addInitScript(r7Probe, {});
  const id = await syllabusAttempt(page);
  await nativeMainPrint(page, testInfo, "r7-1b");
  await h.clickPrint(page);
  expect(await h.statusText(page)).toContain("still open"); // serialized while unresolved
  expect(await printCalls(page)).toBe(1);
  await ownNativePrint(page, id);
  await expect.poll(async () => (await activeFrames(page)).length, { timeout: 3000 }).toBe(0);
  await h.clickPrint(page);
  const again = await activeFrames(page);
  expect(again).toHaveLength(1);
  expect(again[0].id).not.toBe(id);
  expect(await h.statusText(page)).not.toContain("still open");
  expect(await printCalls(page)).toBe(2); // exactly one print() per accepted attempt
});

test("R7-1c. stale late child afterprint owed to the overlapping main print is still ignored; the attempt's own later trusted afterprint then ends it", async ({ page }, testInfo) => {
  await page.addInitScript(r7Probe, { delayChildAfterprintMs: 1500 });
  const id = await syllabusAttempt(page);
  await nativeMainPrint(page, testInfo, "r7-1c");
  await expect.poll(async () => (await events(page)).some(e => e.ev === "late child afterprint delivered"), { timeout: 5000 }).toBe(true);
  await page.waitForTimeout(300);
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]); // stale late delivery ignored
  await h.clickPrint(page);
  expect(await h.statusText(page)).toContain("still open");
  // The attempt's own native completion (its afterprint is also delayed by the probe, 1.5 s).
  await ownNativePrint(page, id);
  await expect.poll(async () => (await activeFrames(page)).length, { timeout: 5000 }).toBe(0);
  await h.clickPrint(page);
  expect(await activeFrames(page)).toHaveLength(1);
  expect(await h.statusText(page)).not.toContain("still open");
});

test("R7-1d. overlapped attempt whose own completion never arrives self-recovers by the bounded fallback, without Escape; retry works", async ({ page }, testInfo) => {
  await page.addInitScript(r7Probe, {});
  const id = await syllabusAttempt(page);
  await nativeMainPrint(page, testInfo, "r7-1d");
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]);
  await page.waitForTimeout(4000);
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]); // not ended prematurely
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect.poll(async () => (await activeFrames(page)).length, { timeout: 30000 }).toBe(0);
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
  expect(await h.statusText(page)).toBe("");
  await h.clickPrint(page);
  const again = await activeFrames(page);
  expect(again).toHaveLength(1);
  expect(again[0].id).not.toBe(id);
  expect(await h.statusText(page)).not.toContain("still open");
  expect(await printCalls(page)).toBe(2);
});

test("R7-1e. fallback never ends an overlapped attempt while it is in print media; its own media exit still ends it", async ({ page }, testInfo) => {
  await page.addInitScript(r7Probe, {});
  const id = await syllabusAttempt(page);
  await page.emulateMedia({ media: "print" });
  await page.waitForTimeout(300);
  await nativeMainPrint(page, testInfo, "r7-1e");
  await page.waitForTimeout(23000);
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]);
  await page.emulateMedia({ media: "screen" });
  await expect.poll(async () => (await activeFrames(page)).length, { timeout: 3000 }).toBe(0);
});

test("R7-1f. a stale late delivery that arrives after recovery and a retry does not end the retry, and does not cause a duplicate print", async ({ page }, testInfo) => {
  await page.addInitScript(r7Probe, { delayChildAfterprintMs: 6000 });
  const id = await syllabusAttempt(page);
  await nativeMainPrint(page, testInfo, "r7-1f");
  // Own completion ends the overlapped attempt (the delayed main delivery is still pending).
  await ownNativePrint(page, id);
  await page.waitForTimeout(2500);
  // Whatever ended it, recover and retry.
  if ((await activeFrames(page)).length) await expect.poll(async () => (await activeFrames(page)).length, { timeout: 30000 }).toBe(0);
  await h.clickPrint(page);
  const retry = await activeFrames(page);
  expect(retry).toHaveLength(1);
  await page.evaluate(() => {
    const f = [...document.querySelectorAll("iframe.wl-print-frame")].find(x => !x.hasAttribute("data-wl-print-released"));
    f.contentWindow.dispatchEvent(new Event("beforeprint"));
  });
  await page.waitForTimeout(6000); // delayed deliveries from the old frame arrive in this window
  expect((await activeFrames(page)).map(f => f.id)).toEqual([retry[0].id]);
  expect(await printCalls(page)).toBe(2);
  const ev = await events(page);
  await testInfo.attach("r7-1f-events", { body: JSON.stringify(ev, null, 1), contentType: "application/json" });
});

test("R7-1g. a never-overlapped started attempt is not ended by the fallback (Round 2 R2-A kept)", async ({ page }) => {
  await page.addInitScript(r7Probe, {});
  const id = await syllabusAttempt(page);
  await page.waitForTimeout(23000);
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]);
});
