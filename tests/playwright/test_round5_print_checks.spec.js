// PR #20 Round 5 checks (Dot bridge PR #149 Round 4 conditional PASS, gaps 1 and 2; #154 priority 2):
//  (a) unrelated printing must not remove the print frame: a native main-page print (page.pdf,
//      Chromium's print-to-PDF pipeline) delivers trusted beforeprint / afterprint and page-wide
//      print-media changes to the syllabus print iframe. An unresolved syllabus attempt must keep
//      its own frame through that, stay serialized, and still end on its own completion.
//  (b) a failed setup must clean up only the new frame: construction failing after the new iframe
//      is appended, while an earlier released frame is retained, removes only the new frame.
//  (c) actual browser printing must work: native (unstubbed) iframe print() runs the print
//      lifecycle, and Chromium print-to-PDF of the syllabus print document contains the syllabus.
// Synthetic saved list only (P01). Headless Chromium. No native print dialog exists in headless
// mode; page.pdf() is the print-to-PDF path.
const { test, expect } = require("@playwright/test");
const { execFileSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");
const h = require("./print_frame_helpers");
const origin = "http://127.0.0.1:4173";

// Native page.pdf() of the full guide takes about 8-17 s per call in headless Chromium here.
test.describe.configure({ timeout: 150000 });

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
});

// Records native print lifecycle events (trusted) on the main window and on each syllabus print
// frame, and records calls of the frame's own print(). stubFramePrint: keep the syllabus attempt
// unresolved by replacing only the frame's print() (the main page still prints natively).
function nativeRecorder(stubFramePrint) {
  localStorage.setItem("hwmg.saved", JSON.stringify(["P01"]));
  window.__r5 = [];
  const t0 = performance.now();
  const rec = (who, ev, e) => window.__r5.push({ t: Math.round(performance.now() - t0), who, ev, trusted: e ? e.isTrusted : null });
  for (const ev of ["beforeprint", "afterprint"]) window.addEventListener(ev, e => rec("main", ev, e));
  matchMedia("print").addEventListener("change", e => rec("main-media", e.matches ? "print" : "screen", e));
  const ddesc = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, "contentDocument");
  Object.defineProperty(HTMLIFrameElement.prototype, "contentDocument", {
    configurable: true,
    get() {
      const d = ddesc.get.call(this);
      if (this.classList.contains("wl-print-frame") && d && !d.__r5) {
        d.__r5 = true;
        const close = d.close;
        d.close = function () {
          const r = close.call(this);
          const w = this.defaultView;
          const id = w.frameElement ? w.frameElement.id : "?";
          for (const ev of ["beforeprint", "afterprint"]) w.addEventListener(ev, e => rec(id, ev, e));
          w.matchMedia("print").addEventListener("change", e => rec(id + "-media", e.matches ? "print" : "screen", e));
          const pr = w.print;
          w.print = function () {
            rec(id, "print()", null);
            if (stubFramePrint) return undefined;
            return pr.call(this);
          };
          return r;
        };
      }
      return d;
    }
  });
}

const frameState = page => page.evaluate(() => [...document.querySelectorAll("iframe.wl-print-frame")].map(f => ({
  id: f.id, released: f.hasAttribute("data-wl-print-released"), connected: f.isConnected,
  text: (f.contentDocument && f.contentDocument.body && f.contentDocument.body.innerText) || "",
})));
const activeFrames = async page => (await frameState(page)).filter(f => !f.released);
const events = page => page.evaluate(() => window.__r5);

async function syllabusAttempt(page, { beforeprint = true } = {}) {
  await page.goto("/");
  await h.openSyllabus(page);
  await h.clickPrint(page);
  if (beforeprint) {
    await page.evaluate(() => {
      const f = [...document.querySelectorAll("iframe.wl-print-frame")].find(x => !x.hasAttribute("data-wl-print-released"));
      f.contentWindow.dispatchEvent(new Event("beforeprint")); // the syllabus preview starts (synthetic)
    });
  }
  const a = await activeFrames(page);
  expect(a).toHaveLength(1);
  return a[0].id;
}

async function unrelatedNativePrint(page, testInfo, name) {
  const pdf = testInfo.outputPath(name + ".pdf");
  await page.pdf({ path: pdf });
  await page.waitForTimeout(700);
  return pdf;
}

// Round 6 (Dot bridge #177 issue 3): Poppler is a documented system dependency. When
// pdftotext is missing, PDF text checks skip with an actionable message instead of ENOENT.
function popplerAvailable() {
  try { execFileSync("pdftotext", ["-v"], { stdio: "ignore" }); return true; }
  catch (e) { return !(e && e.code === "ENOENT"); }
}
const POPPLER_SKIP = "Poppler pdftotext not found on PATH: PDF text checks skipped. Install Poppler (Debian/Ubuntu: sudo apt-get install poppler-utils; macOS: brew install poppler) and rerun. See tests/README_PLAYWRIGHT_PILOT.md.";
function pdfText(file) {
  return execFileSync("pdftotext", ["-layout", file, "-"], { encoding: "utf8" });
}

for (const beforeprint of [true, false]) {
  test("R5-A" + (beforeprint ? "1" : "2") + ". unrelated native main-page print does not release an unresolved syllabus attempt (" + (beforeprint ? "beforeprint seen" : "no beforeprint yet, start grace pending") + ")", async ({ page }, testInfo) => {
    test.skip(!popplerAvailable(), POPPLER_SKIP);
    await page.addInitScript(nativeRecorder, true);
    const id = await syllabusAttempt(page, { beforeprint });
    const pdf = await unrelatedNativePrint(page, testInfo, "main");
    const ev = await events(page);
    // Native evidence: the main-page print delivered trusted lifecycle events to the child frame.
    expect(ev.some(e => e.who === "main" && e.ev === "beforeprint" && e.trusted === true)).toBe(true);
    expect(ev.some(e => e.who === id && e.ev === "beforeprint" && e.trusted === true)).toBe(true);
    expect(ev.some(e => e.who === id && e.ev === "afterprint" && e.trusted === true)).toBe(true);
    expect(ev.some(e => e.who === id + "-media" && e.ev === "screen")).toBe(true);
    const after = await activeFrames(page);
    expect(after.map(f => f.id)).toEqual([id]);
    expect(after[0].text).toContain("Study Syllabus");
    // Ordinary whole-page output is the normal page.
    const text = pdfText(pdf);
    expect(text).toContain("The History & War Movie Guide");
    // Round 6 (Copilot on c8e4091): the syllabus also contains the guide name, so also require
    // markers unique to the main page and reject syllabus-dialog markers.
    expect(text).toContain("Two angles on the same event, sourced accuracy notes, and the history book to read next");
    expect(text).not.toContain("Read the Book, Watch the Film: Study Syllabus");
    expect(text).not.toContain("Print / Save as PDF");
    // (wholePagePrintUnaffected is not used here: its emulateMedia print->screen cycle is
    // page-wide print media without a main-page beforeprint, i.e. the attempt's own media exit.)
    expect(await h.mainClass(page)).toBe(false);
    // Still serialized: a retry is declined and creates no new frame.
    await h.clickPrint(page);
    expect((await activeFrames(page)).map(f => f.id)).toEqual([id]);
    expect(await h.statusText(page)).toContain("still open");
    // The attempt's own completion still ends it.
    await page.evaluate(() => {
      const f = [...document.querySelectorAll("iframe.wl-print-frame")].find(x => !x.hasAttribute("data-wl-print-released"));
      f.contentWindow.dispatchEvent(new Event("afterprint"));
    });
    expect(await activeFrames(page)).toHaveLength(0);
    // A fresh attempt afterwards is accepted, and a second unrelated print leaves it alone too.
    await h.clickPrint(page);
    const again = await activeFrames(page);
    expect(again).toHaveLength(1);
    expect(again[0].id).not.toBe(id);
    await unrelatedNativePrint(page, testInfo, "main2");
    expect((await activeFrames(page)).map(f => f.id)).toEqual([again[0].id]);
    await testInfo.attach("native-event-log", { body: JSON.stringify(ev, null, 1), contentType: "application/json" });
  });
}

test("R5-A3. unrelated native print while the syllabus attempt is in its own print media keeps the attempt; its own media exit still ends it", async ({ page }, testInfo) => {
  await page.addInitScript(nativeRecorder, true);
  const id = await syllabusAttempt(page);
  await page.emulateMedia({ media: "print" }); // the syllabus attempt's own print media (page-wide emulation)
  await page.waitForTimeout(300);
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]);
  await unrelatedNativePrint(page, testInfo, "main-media");
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]);
  await page.emulateMedia({ media: "screen" }); // the syllabus attempt leaves its own print media
  await expect.poll(async () => (await activeFrames(page)).length, { timeout: 3000 }).toBe(0);
});

test("R5-A4. delayed and duplicate parent-delivered events after the unrelated print do not release the attempt", async ({ page }, testInfo) => {
  await page.addInitScript(nativeRecorder, true);
  const id = await syllabusAttempt(page);
  await unrelatedNativePrint(page, testInfo, "main-dup");
  // Duplicated trusted-like delivery is not reproducible from script (script events are untrusted),
  // so deliver the parent sequence again natively and then synthetic child duplicates.
  await unrelatedNativePrint(page, testInfo, "main-dup2");
  await page.evaluate(() => {
    const f = [...document.querySelectorAll("iframe.wl-print-frame")].find(x => !x.hasAttribute("data-wl-print-released"));
    f.contentWindow.dispatchEvent(new Event("beforeprint"));
  });
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]);
  await page.keyboard.press("Escape"); // explicit cancel still ends it
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await activeFrames(page)).toHaveLength(0);
});

test("R5-A5. start grace still ends an attempt that never starts, after an unrelated print has passed", async ({ page }, testInfo) => {
  await page.addInitScript(nativeRecorder, true);
  await syllabusAttempt(page, { beforeprint: false });
  await unrelatedNativePrint(page, testInfo, "main-grace");
  expect(await activeFrames(page)).toHaveLength(1);
  // Grace is 10 s from the restart after the unrelated print; allow scheduling slack.
  await expect.poll(async () => (await activeFrames(page)).length, { timeout: 20000 }).toBe(0);
});

// (b) construction failure after append
function failImportAfterAppend() {
  localStorage.setItem("hwmg.saved", JSON.stringify(["P01"]));
  window.__r5Fail = null; // "import" | "style"
  const patchImport = D => {
    const orig = D.prototype.importNode;
    D.prototype.importNode = function (n, deep) {
      if (window.__r5Fail === "import" && this !== document) { window.__r5Fail = null; throw new Error("synthetic import failure"); }
      return orig.call(this, n, deep);
    };
  };
  const patchStyle = D => {
    const orig = D.prototype.createElement;
    D.prototype.createElement = function (tag) {
      if (window.__r5Fail === "style" && this !== document && String(tag).toLowerCase() === "style") { window.__r5Fail = null; throw new Error("synthetic style failure"); }
      return orig.call(this, tag);
    };
  };
  const app = Node.prototype.appendChild;
  Node.prototype.appendChild = function (n) {
    const r = app.call(this, n);
    if (n.tagName === "IFRAME" && n.classList.contains("wl-print-frame")) { patchImport(n.contentWindow.Document); patchStyle(n.contentWindow.Document); }
    return r;
  };
}

for (const failure of ["import", "style"]) {
  test("R5-B-" + failure + ". construction failure (" + failure + ") after append removes only the new frame; earlier released frame kept; retry works", async ({ page }) => {
    await page.addInitScript(failImportAfterAppend);
    await page.addInitScript(nativeRecorder, false);
    await page.goto("/");
    await h.openSyllabus(page);
    await h.clickPrint(page); // native print: completes at once in headless, frame released and retained
    await expect.poll(async () => (await frameState(page)).length).toBe(1);
    const before = await frameState(page);
    expect(before[0].released).toBe(true);
    await page.evaluate(f => { window.__r5Fail = f; }, failure);
    await h.clickPrint(page);
    await page.waitForTimeout(200);
    const afterFail = await frameState(page);
    expect(afterFail.map(f => f.id)).toEqual([before[0].id]); // old released frame untouched
    expect(afterFail[0].released).toBe(true);
    expect(afterFail[0].text).toContain("Study Syllabus");
    expect(await activeFrames(page)).toHaveLength(0); // no orphaned, unreleased new frame
    const ids = await page.evaluate(() => [...document.querySelectorAll("iframe.wl-print-frame")].map(f => f.id));
    expect(new Set(ids).size).toBe(ids.length);
    await h.clickPrint(page); // retry
    await expect.poll(async () => (await frameState(page)).length).toBe(2);
    const retry = await frameState(page);
    expect(retry[0].id).toBe(before[0].id);
    expect(retry[1].text).toContain("Study Syllabus");
    expect(retry[1].id).not.toBe(before[0].id);
    expect(await activeFrames(page)).toHaveLength(0);
  });
}

test("R5-B-ids. every syllabus print frame gets a unique id", async ({ page }) => {
  await page.addInitScript(nativeRecorder, false);
  await page.goto("/");
  await h.openSyllabus(page);
  for (let i = 0; i < 3; i++) { await h.clickPrint(page); await page.waitForTimeout(150); }
  const ids = await page.evaluate(() => [...document.querySelectorAll("iframe.wl-print-frame")].map(f => f.id));
  expect(ids.length).toBeGreaterThanOrEqual(2);
  expect(new Set(ids).size).toBe(ids.length);
});

// (c) actual browser printing
test("R5-C1. native syllabus print() runs the frame print lifecycle and the syllabus print document prints to PDF", async ({ page, browser }, testInfo) => {
  test.skip(!popplerAvailable(), POPPLER_SKIP);
  await page.addInitScript(nativeRecorder, false);
  await page.goto("/");
  await h.openSyllabus(page);
  await h.clickPrint(page);
  await page.waitForTimeout(500);
  const ev = await events(page);
  const frames = await frameState(page);
  expect(frames).toHaveLength(1);
  const id = frames[0].id;
  expect(ev.some(e => e.who === id && e.ev === "print()")).toBe(true);
  expect(ev.some(e => e.who === id && e.ev === "beforeprint" && e.trusted === true)).toBe(true);
  expect(ev.some(e => e.who === id && e.ev === "afterprint" && e.trusted === true)).toBe(true);
  expect(ev.some(e => e.who === "main" && (e.ev === "beforeprint" || e.ev === "afterprint"))).toBe(false); // frame print does not print the main page
  expect(frames[0].released).toBe(true); // headless native print completes and ends the attempt
  expect(await page.evaluate(() => document.body.classList.contains("wl-printing"))).toBe(false);

  const html = await page.evaluate(() => document.querySelector("iframe.wl-print-frame").contentDocument.documentElement.outerHTML);
  const p2 = await browser.newPage();
  await p2.setContent(html, { waitUntil: "load" });
  const pdf = testInfo.outputPath("syllabus-print-document.pdf");
  await p2.pdf({ path: pdf, printBackground: true });
  await p2.close();
  const text = pdfText(pdf);
  fs.writeFileSync(testInfo.outputPath("syllabus-print-document.txt"), text);
  expect(text).toContain("Study Syllabus");
  expect(text).toContain("Dunkirk");
  expect(text).toContain("Darkest Hour");
  expect(text).not.toContain("Print / Save as PDF");
  expect(text).not.toContain("Pick Tonight");
  expect(fs.statSync(pdf).size).toBeGreaterThan(1000);

  // Ordinary main-page print afterwards is the normal page, not the syllabus-only layout.
  const mainPdf = testInfo.outputPath("main-after-syllabus.pdf");
  await page.keyboard.press("Escape");
  await page.pdf({ path: mainPdf });
  const mainText = pdfText(mainPdf);
  expect(mainText).toContain("The History & War Movie Guide");
  expect(mainText).toContain("Two angles on the same event, sourced accuracy notes, and the history book to read next");
  expect(mainText).not.toContain("Read the Book, Watch the Film: Study Syllabus");
  await testInfo.attach("native-event-log", { body: JSON.stringify(ev, null, 1), contentType: "application/json" });
});

test("R5-C2. native syllabus print, then unrelated native main print, then a second native syllabus print", async ({ page }, testInfo) => {
  await page.addInitScript(nativeRecorder, false);
  await page.goto("/");
  await h.openSyllabus(page);
  await h.clickPrint(page);
  await page.waitForTimeout(400);
  await unrelatedNativePrint(page, testInfo, "main-between");
  await h.clickPrint(page);
  await page.waitForTimeout(400);
  const frames = await frameState(page);
  expect(frames.length).toBe(2);
  expect(new Set(frames.map(f => f.id)).size).toBe(2);
  const ev = await events(page);
  for (const f of frames) {
    expect(f.released).toBe(true);
    expect(f.text).toContain("Study Syllabus");
    expect(ev.filter(e => e.who === f.id && e.ev === "print()")).toHaveLength(1);
    expect(ev.some(e => e.who === f.id && e.ev === "afterprint" && e.trusted === true)).toBe(true);
  }
});
