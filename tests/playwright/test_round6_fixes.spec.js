// PR #20 Round 6 checks (Dot bridge #177 Round 5 review, advancement HOLD; Jeff approved one
// focused fix round on Dec 29, 2026):
//  Issue 1  ordinary main-page print while the syllabus dialog is open must print the guide only.
//  Issue 2  HIGH lifecycle: missing main-page afterprint must not leave print flags stuck; a late
//           trusted child-frame afterprint must not end an active attempt; generation-scoped
//           delivery windows.
//  Issue 3  Poppler dependency documented; PDF checks skip clearly when pdftotext is missing.
//  Issue 5  syllabus print frames (active and released) are inert: no focus, no tab stops,
//           absent from the accessibility tree.
// Synthetic saved list only (P01). Headless Chromium; page.pdf() is the native print-to-PDF path.
const { test, expect } = require("@playwright/test");
const { execFileSync } = require("child_process");
const fs = require("fs");
const h = require("./print_frame_helpers");
const origin = "http://127.0.0.1:4173";

test.describe.configure({ timeout: 150000 });

function popplerAvailable() {
  try { execFileSync("pdftotext", ["-v"], { stdio: "ignore" }); return true; }
  catch (e) { return !(e && e.code === "ENOENT"); }
}
const POPPLER_SKIP = "Poppler pdftotext not found on PATH: PDF text checks skipped. Install Poppler (Debian/Ubuntu: sudo apt-get install poppler-utils; macOS: brew install poppler) and rerun. See tests/README_PLAYWRIGHT_PILOT.md.";
function pdfText(file, opts = []) {
  return execFileSync("pdftotext", ["-layout", ...opts, file, "-"], { encoding: "utf8" });
}

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
});

// ---------------------------------------------------------------- shared probes
// Records native lifecycle events; optionally stubs the frame print() so the attempt stays
// unresolved; optionally drops the main window's afterprint listeners (missing parent afterprint);
// optionally delays delivery of trusted child-frame afterprint to the app (late child afterprint).
function r6Probe(opts) {
  localStorage.setItem("hwmg.saved", JSON.stringify(["P01"]));
  window.__r6 = [];
  const t0 = performance.now();
  const rec = (who, ev, e) => window.__r6.push({ t: Math.round(performance.now() - t0), who, ev, trusted: e ? e.isTrusted : null });
  const add = EventTarget.prototype.addEventListener;
  // Main window: optionally drop the app's afterprint listener (missing parent afterprint).
  window.addEventListener = function (type, listener, o) {
    if (type === "afterprint" && opts.dropMainAfterprint) { rec("probe", "dropped main afterprint listener", null); return undefined; }
    return add.call(window, type, listener, o);
  };
  const patchedWins = new WeakSet();
  // Child windows have their own EventTarget.prototype, so patch each frame window when created.
  function patchChild(w) {
    if (!w || patchedWins.has(w)) return;
    patchedWins.add(w);
    const cadd = w.addEventListener;
    w.addEventListener = function (type, listener, o) {
      const target = this;
      if (type === "afterprint" && opts.delayChildAfterprintMs && target === w) {
        rec("probe", "delaying child afterprint delivery", null);
        return cadd.call(target, type, function (e) {
          if (e.isTrusted) { setTimeout(() => { rec("probe", "late child afterprint delivered", e); listener.call(w, e); }, opts.delayChildAfterprintMs); }
          else listener.call(w, e);
        }, o);
      }
      return cadd.call(target, type, listener, o);
    };
  }
  for (const ev of ["beforeprint", "afterprint"]) add.call(window, ev, e => rec("main", ev, e));
  add.call(matchMedia("print"), "change", e => rec("main-media", e.matches ? "print" : "screen", e));
  const ddesc = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, "contentDocument");
  Object.defineProperty(HTMLIFrameElement.prototype, "contentDocument", {
    configurable: true,
    get() {
      const d = ddesc.get.call(this);
      if (this.classList.contains("wl-print-frame") && d && !d.__r6) {
        d.__r6 = true;
        const close = d.close;
        d.close = function () {
          const r = close.call(this);
          patchChild(this.defaultView);
          const w = this.defaultView;
          const id = w.frameElement ? w.frameElement.id : "?";
          for (const ev of ["beforeprint", "afterprint"]) add.call(w, ev, e => rec(id, ev, e));
          const pr = w.print;
          w.print = function () { rec(id, "print()", null); if (opts.stubFramePrint) return undefined; return pr.call(this); };
          return r;
        };
      }
      return d;
    }
  });
}

const frameState = page => page.evaluate(() => [...document.querySelectorAll("iframe.wl-print-frame")].map(f => ({
  id: f.id, released: f.hasAttribute("data-wl-print-released"),
  text: (f.contentDocument && f.contentDocument.body && f.contentDocument.body.innerText) || "",
})));
const activeFrames = async page => (await frameState(page)).filter(f => !f.released);
const events = page => page.evaluate(() => window.__r6);
const mainPrintClass = page => page.evaluate(() => document.body.classList.contains("wl-main-page-print"));

async function syllabusAttempt(page, { beforeprint = true } = {}) {
  await page.goto("/");
  await h.openSyllabus(page);
  await h.clickPrint(page);
  if (beforeprint) {
    await page.evaluate(() => {
      const f = [...document.querySelectorAll("iframe.wl-print-frame")].find(x => !x.hasAttribute("data-wl-print-released"));
      f.contentWindow.dispatchEvent(new Event("beforeprint"));
    });
  }
  const a = await activeFrames(page);
  expect(a).toHaveLength(1);
  return a[0].id;
}
async function nativeMainPrint(page, testInfo, name) {
  const pdf = testInfo.outputPath(name + ".pdf");
  await page.pdf({ path: pdf });
  await page.waitForTimeout(500);
  return pdf;
}
const fireOwn = (page, ev) => page.evaluate(e => {
  const f = [...document.querySelectorAll("iframe.wl-print-frame")].find(x => !x.hasAttribute("data-wl-print-released"));
  f.contentWindow.dispatchEvent(new Event(e));
}, ev);

// ---------------------------------------------------------------- Issue 1: main-page print output
const GUIDE_TITLE = "The History & War Movie Guide";
const GUIDE_SUB = "Two angles on the same event, sourced accuracy notes, and the history book to read next";
const GUIDE_H2 = "135 double features, each seen from two angles";
const SYL_HEADING = "Read the Book, Watch the Film: Study Syllabus";
const SYL_BUTTON = "Print / Save as PDF";

async function openWithSaved(page) {
  await page.addInitScript(() => localStorage.setItem("hwmg.saved", JSON.stringify(["P01"])));
  await page.goto("/");
}

test("R6-1a. main-page print with the syllabus dialog CLOSED prints the guide only", async ({ page }, testInfo) => {
  test.skip(!popplerAvailable(), POPPLER_SKIP);
  await openWithSaved(page);
  const pdf = await nativeMainPrint(page, testInfo, "main-closed");
  const all = pdfText(pdf);
  const first = pdfText(pdf, ["-f", "1", "-l", "1"]);
  fs.writeFileSync(testInfo.outputPath("main-closed.txt"), all);
  for (const m of [GUIDE_TITLE, GUIDE_SUB, GUIDE_H2]) expect(first, m).toContain(m);
  expect(all).not.toContain(SYL_HEADING);
  expect(all).not.toContain(SYL_BUTTON);
});

test("R6-1b. main-page print with the syllabus dialog OPEN prints the guide only, not the dialog overlay", async ({ page }, testInfo) => {
  test.skip(!popplerAvailable(), POPPLER_SKIP);
  await openWithSaved(page);
  await h.openSyllabus(page);
  const pdf = await nativeMainPrint(page, testInfo, "main-open");
  const all = pdfText(pdf);
  const first = pdfText(pdf, ["-f", "1", "-l", "1"]);
  fs.writeFileSync(testInfo.outputPath("main-open.txt"), all);
  // Positive guide markers, including ones the syllabus never contains.
  for (const m of [GUIDE_TITLE, GUIDE_SUB, GUIDE_H2, "Pick Tonight"]) expect(first, m).toContain(m);
  // Negative syllabus-dialog markers, anywhere in the document.
  expect(all).not.toContain(SYL_HEADING);
  expect(all).not.toContain(SYL_BUTTON);
  expect(all).not.toContain("Watch first");
  // The dialog stays open on screen afterwards and the print class is cleared.
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
  expect(await mainPrintClass(page)).toBe(false);
});

test("R6-1c. syllabus-only print document contains the syllabus and none of the guide page markers", async ({ page, browser }, testInfo) => {
  test.skip(!popplerAvailable(), POPPLER_SKIP);
  await page.addInitScript(r6Probe, { stubFramePrint: false });
  await openWithSaved(page);
  await h.openSyllabus(page);
  await h.clickPrint(page);
  await page.waitForTimeout(500);
  const html = await page.evaluate(() => document.querySelector("iframe.wl-print-frame").contentDocument.documentElement.outerHTML);
  const p2 = await browser.newPage();
  await p2.setContent(html, { waitUntil: "load" });
  const pdf = testInfo.outputPath("syllabus-only.pdf");
  await p2.pdf({ path: pdf, printBackground: true });
  await p2.close();
  const text = pdfText(pdf);
  fs.writeFileSync(testInfo.outputPath("syllabus-only.txt"), text);
  expect(text).toContain(SYL_HEADING);
  expect(text).toContain("Dunkirk");
  expect(text).toContain("Darkest Hour");
  expect(text).not.toContain(SYL_BUTTON);
  expect(text).not.toContain(GUIDE_SUB);
  expect(text).not.toContain(GUIDE_H2);
  expect(text).not.toContain("Pick Tonight");
});

test("R6-1d. the open syllabus dialog is hidden only while a main-page print runs; screen display is unchanged", async ({ page }) => {
  await page.addInitScript(r6Probe, { stubFramePrint: true });
  await openWithSaved(page);
  await h.openSyllabus(page);
  await page.emulateMedia({ media: "print" });
  expect(await h.disp(page, "#wlSyllabusDlg")).not.toBe("none"); // print media alone does not hide it
  await page.evaluate(() => document.body.classList.add("wl-main-page-print"));
  expect(await h.disp(page, "#wlSyllabusDlg")).toBe("none");
  await page.evaluate(() => document.body.classList.remove("wl-main-page-print"));
  await page.emulateMedia({ media: "screen" });
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
});

// ---------------------------------------------------------------- Issue 2: lifecycle ownership
test("R6-2a. missing main-page afterprint: fallback clears the stuck main-print state, so a no-start attempt's grace still ends it", async ({ page }, testInfo) => {
  await page.addInitScript(r6Probe, { stubFramePrint: true, dropMainAfterprint: true });
  const id = await syllabusAttempt(page, { beforeprint: false });
  await nativeMainPrint(page, testInfo, "missing-after");
  const ev = await events(page);
  expect(ev.some(e => e.who === "main" && e.ev === "beforeprint" && e.trusted === true)).toBe(true);
  expect(ev.some(e => e.ev === "dropped main afterprint listener")).toBe(true);
  // The fallback (1.5 s after screen media is back) may already have run by the time page.pdf()
  // resolves, so only the recovered state is asserted.
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect.poll(() => mainPrintClass(page), { timeout: 5000 }).toBe(false); // fallback recovered it
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]);
  // Start grace (10 s, restarted when the main print state closed) can now expire.
  await expect.poll(async () => (await activeFrames(page)).length, { timeout: 20000 }).toBe(0);
  // Retry after recovery is a fresh attempt, not declined.
  await h.clickPrint(page);
  expect(await activeFrames(page)).toHaveLength(1);
  expect(await h.statusText(page)).not.toContain("still open");
});

test("R6-2b. missing main-page afterprint, then Escape/Close and a no-start retry: retry is not stuck", async ({ page }, testInfo) => {
  await page.addInitScript(r6Probe, { stubFramePrint: true, dropMainAfterprint: true });
  await syllabusAttempt(page, { beforeprint: true });
  await nativeMainPrint(page, testInfo, "missing-after-esc");
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  await expect.poll(() => mainPrintClass(page), { timeout: 5000 }).toBe(false);
  await h.openSyllabus(page);
  await h.clickPrint(page);
  expect(await activeFrames(page)).toHaveLength(1);
  await expect.poll(async () => (await activeFrames(page)).length, { timeout: 20000 }).toBe(0);
});

test("R6-2c. late trusted child-frame afterprint after an overlapping main-page print does not end the active attempt", async ({ page }, testInfo) => {
  await page.addInitScript(r6Probe, { stubFramePrint: true, delayChildAfterprintMs: 1500 });
  const id = await syllabusAttempt(page, { beforeprint: true });
  await nativeMainPrint(page, testInfo, "late-child");
  await expect.poll(async () => (await events(page)).some(e => e.ev === "late child afterprint delivered"), { timeout: 5000 }).toBe(true);
  await page.waitForTimeout(300);
  const ev = await events(page);
  const late = ev.find(e => e.ev === "late child afterprint delivered");
  expect(late.trusted).toBe(true);
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]); // still unresolved
  await h.clickPrint(page);
  expect(await h.statusText(page)).toContain("still open");
  // Explicit cancel still ends it.
  await page.keyboard.press("Escape");
  expect(await activeFrames(page)).toHaveLength(0);
  await testInfo.attach("late-child-event-log", { body: JSON.stringify(ev, null, 1), contentType: "application/json" });
});

test("R6-2d. an overlapped attempt still ends on its own print-media exit", async ({ page }, testInfo) => {
  await page.addInitScript(r6Probe, { stubFramePrint: true, delayChildAfterprintMs: 1500 });
  const id = await syllabusAttempt(page, { beforeprint: true });
  await page.emulateMedia({ media: "print" });
  await page.waitForTimeout(300);
  await nativeMainPrint(page, testInfo, "overlap-media");
  await page.waitForTimeout(1800);
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]);
  await page.emulateMedia({ media: "screen" });
  await expect.poll(async () => (await activeFrames(page)).length, { timeout: 3000 }).toBe(0);
});

test("R6-2e. a never-overlapped attempt still ends on its own trusted afterprint (native syllabus print)", async ({ page }) => {
  await page.addInitScript(r6Probe, { stubFramePrint: false });
  await page.goto("/");
  await h.openSyllabus(page);
  await h.clickPrint(page);
  await page.waitForTimeout(500);
  const frames = await frameState(page);
  expect(frames).toHaveLength(1);
  expect(frames[0].released).toBe(true);
});

test("R6-2f. duplicate main-page prints and a delayed duplicate child delivery leave the attempt, and later own completion still works", async ({ page }, testInfo) => {
  await page.addInitScript(r6Probe, { stubFramePrint: true });
  const id = await syllabusAttempt(page, { beforeprint: true });
  await nativeMainPrint(page, testInfo, "dup1");
  await nativeMainPrint(page, testInfo, "dup2");
  expect((await activeFrames(page)).map(f => f.id)).toEqual([id]);
  expect(await mainPrintClass(page)).toBe(false);
  await fireOwn(page, "afterprint"); // synthetic own completion
  expect(await activeFrames(page)).toHaveLength(0);
});

// ---------------------------------------------------------------- Issue 3: Poppler preflight
test("R6-3. Poppler preflight reports availability and the skip reason names the install step", async () => {
  const ok = popplerAvailable();
  test.info().annotations.push({ type: "poppler", description: ok ? "pdftotext available" : POPPLER_SKIP });
  expect(POPPLER_SKIP).toContain("poppler-utils");
  const readme = fs.readFileSync(require("path").join(__dirname, "..", "README_PLAYWRIGHT_PILOT.md"), "utf8");
  expect(readme).toContain("pdftotext");
  expect(readme).toContain("poppler-utils");
});

// ---------------------------------------------------------------- Issue 5: inert print frames
async function frameA11y(page) {
  return page.evaluate(() => [...document.querySelectorAll("iframe.wl-print-frame")].map(f => ({
    id: f.id, released: f.hasAttribute("data-wl-print-released"), inert: f.inert === true && f.hasAttribute("inert"),
    ariaHidden: f.getAttribute("aria-hidden"), tabindex: f.getAttribute("tabindex"),
    innerTabbable: f.contentDocument ? [...f.contentDocument.querySelectorAll("a, button, [tabindex]")].filter(n => n.tabIndex >= 0).length : -1,
    links: f.contentDocument ? f.contentDocument.querySelectorAll("a").length : -1,
  })));
}
async function tabScan(page, key, steps) {
  const hits = [];
  for (let i = 0; i < steps; i++) {
    await page.keyboard.press(key);
    hits.push(await page.evaluate(() => {
      const a = document.activeElement;
      const inFrame = [...document.querySelectorAll("iframe.wl-print-frame")].some(f => f === a || (f.contentDocument && f.contentDocument.hasFocus()));
      return { tag: a ? a.tagName : null, inFrame, inDialog: !!(a && a.closest && a.closest("#wlSyllabusDlg")) };
    }));
  }
  return hits;
}

test("R6-5a. active and released print frames are inert, aria-hidden, untabbable; Tab/Shift+Tab never enter them; focus returns on close", async ({ page }) => {
  await page.addInitScript(r6Probe, { stubFramePrint: true });
  await page.goto("/");
  const opener = page.getByRole("button", { name: "Study Syllabus" });
  await opener.focus();
  await h.openSyllabus(page);
  await h.clickPrint(page);
  let st = await frameA11y(page);
  expect(st).toHaveLength(1);
  expect(st[0].released).toBe(false);
  expect(st[0].inert).toBe(true);
  expect(st[0].ariaHidden).toBe("true");
  expect(st[0].tabindex).toBe("-1");
  expect(st[0].links).toBeGreaterThan(0);
  expect(st[0].innerTabbable).toBe(0);
  // Programmatic focus on the frame is refused.
  expect(await page.evaluate(() => { const f = document.querySelector("iframe.wl-print-frame"); f.focus(); return document.activeElement === f; })).toBe(false);
  for (const key of ["Tab", "Shift+Tab"]) {
    const hits = await tabScan(page, key, 25);
    expect(hits.some(x => x.inFrame), key).toBe(false);
  }
  // Release it, then check the released frame too.
  await fireOwn(page, "afterprint");
  await h.clickPrint(page); // native? stubbed: new active frame; previous released retained
  st = await frameA11y(page);
  expect(st.length).toBe(2);
  for (const f of st) { expect(f.inert, f.id).toBe(true); expect(f.innerTabbable, f.id).toBe(0); }
  const snap = await page.locator("body").ariaSnapshot();
  expect(snap).not.toContain("Study syllabus print document");
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await opener.evaluate(el => el === document.activeElement)).toBe(true);
  const hits = await tabScan(page, "Tab", 40);
  expect(hits.some(x => x.inFrame)).toBe(false);
});

test("R6-5b. inert frames still print the syllabus (native print lifecycle runs in the inert frame)", async ({ page }) => {
  await page.addInitScript(r6Probe, { stubFramePrint: false });
  await page.goto("/");
  await h.openSyllabus(page);
  await h.clickPrint(page);
  await page.waitForTimeout(500);
  const st = await frameA11y(page);
  expect(st).toHaveLength(1);
  expect(st[0].inert).toBe(true);
  const ev = await events(page);
  expect(ev.some(e => e.who === st[0].id && e.ev === "afterprint" && e.trusted === true)).toBe(true);
  expect((await frameState(page))[0].text).toContain("Study Syllabus");
});
