// PR #20 Round 4 test helpers: the syllabus now prints from its own isolated iframe document
// (id wlSyllabusPrintFrame). These helpers route the iframe's print() to a test stub, drive the
// iframe's own beforeprint/afterprint/print-media lifecycle, and observe whether a syllabus
// print attempt is unresolved. Main-page window events are ordinary whole-page prints.
const { expect } = require("@playwright/test");

// mode: "blocking" fires beforeprint+afterprint inside the iframe print() (lifecycle spec default);
//       "manual" fires nothing (lifecycle driven by the test).
// record: "detail" stores an object per call, "count" is not used (calls are always objects).
function harnessScript(mode) {
  localStorage.setItem("hwmg.saved", JSON.stringify(["P01"]));
  window.__printCalls = [];
  window.__parentPrintCalls = 0;
  window.__printMode = mode;
  window.print = function () { window.__parentPrintCalls += 1; }; // main-page print: never used by the syllabus
  const desc = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, "contentWindow");
  Object.defineProperty(HTMLIFrameElement.prototype, "contentWindow", {
    configurable: true,
    get() {
      const w = desc.get.call(this);
      if (w && !w.__wlPatched) {
        w.__wlPatched = true;
        w.print = function () {
          const doc = this.document;
          const vis = sel => { const el = document.querySelector(sel); return el ? el.checkVisibility() : null; };
          window.__printCalls.push({
            frame: !!(this.frameElement && this.frameElement.classList.contains("wl-print-frame")),
            syllabusText: doc && doc.body ? doc.body.innerText : "",
            buttons: doc ? doc.querySelectorAll("button, .wl-actions").length : -1,
            scripts: doc ? doc.querySelectorAll("script").length : -1,
            dialogShown: doc && doc.querySelector("dialog") ? getComputedStyle(doc.querySelector("dialog")).display !== "none" : false,
            linkColor: doc && doc.querySelector("a") ? getComputedStyle(doc.querySelector("a")).color : null,
            mainWlPrinting: document.body.classList.contains("wl-printing"),
            mainHeaderVisible: vis("header"),
            printMedia: this.matchMedia("print").matches,
          });
          if (window.__printThrows) throw new Error("synthetic print failure");
          if (window.__printMode === "blocking") {
            this.dispatchEvent(new Event("beforeprint"));
            this.dispatchEvent(new Event("afterprint"));
          }
        };
      }
      return w;
    }
  });
}

async function installHarness(page, mode) {
  await page.addInitScript(harnessScript, mode);
}

const frames = page => page.evaluate(() => [...document.querySelectorAll("iframe.wl-print-frame")].map(f => ({ released: f.hasAttribute("data-wl-print-released") })));
// A syllabus print attempt is unresolved while its own (unreleased) print iframe exists.
const printActive = page => page.evaluate(() => [...document.querySelectorAll("iframe.wl-print-frame")].some(f => !f.hasAttribute("data-wl-print-released")));
const activeFrameCount = page => page.evaluate(() => [...document.querySelectorAll("iframe.wl-print-frame")].filter(f => !f.hasAttribute("data-wl-print-released")).length);
const frameCount = page => page.evaluate(() => document.querySelectorAll("iframe.wl-print-frame").length);
const mainClass = page => page.evaluate(() => document.body.classList.contains("wl-printing"));
const calls = page => page.evaluate(() => window.__printCalls);
const callCount = page => page.evaluate(() => window.__printCalls.length);

// Fire a lifecycle event on the active attempt's iframe window and remember that iframe, so a
// later stale completion can be delivered to the same (then released) iframe.
async function fireActive(page, ev) {
  await page.evaluate(e => {
    const f = [...document.querySelectorAll("iframe.wl-print-frame")].find(x => !x.hasAttribute("data-wl-print-released"));
    if (!f) throw new Error("no active syllabus print iframe for " + e);
    window.__lastFrame = f;
    f.contentWindow.dispatchEvent(new Event(e));
  }, ev);
}
async function rememberActive(page, key) {
  await page.evaluate(k => {
    const f = [...document.querySelectorAll("iframe.wl-print-frame")].find(x => !x.hasAttribute("data-wl-print-released"));
    if (!f) throw new Error("no active syllabus print iframe to remember");
    (window.__frames = window.__frames || {})[k] = f;
  }, key);
}
// Deliver an event to an earlier attempt's iframe (released, or still in the DOM during grace).
async function fireRemembered(page, key, ev) {
  return page.evaluate(([k, e]) => {
    const f = (window.__frames || {})[k];
    if (!f) throw new Error("no remembered frame " + k);
    const connected = f.isConnected;
    try { f.contentWindow.dispatchEvent(new Event(e)); } catch (err) { return { connected, error: String(err) }; }
    return { connected };
  }, [key, ev]);
}
// Main-page lifecycle events: ordinary whole-page print.
const fireMain = (page, ev) => page.evaluate(e => window.dispatchEvent(new Event(e)), ev);

const disp = (page, sel) => page.locator(sel).evaluate(el => getComputedStyle(el).display);
async function openSyllabus(page) {
  await page.getByRole("button", { name: "Study Syllabus" }).click();
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
  await expect(page.locator("#wlSyllabusDlg h2")).toBeVisible();
}
const clickPrint = page => page.evaluate(() => [...document.querySelectorAll("#wlSyllabusDlg button")].find(b => b.textContent.includes("Print")).click());
const clickDialogButton = (page, label) => page.evaluate(l => [...document.querySelectorAll("#wlSyllabusDlg button")].find(b => b.textContent.trim() === l).click(), label);
const statusText = page => page.evaluate(() => (document.querySelector("#wlSyllabusDlg .wl-print-status") || {}).textContent || "");

// Ordinary whole-page print of the main page shows the page, never the syllabus-only layout,
// and never the isolated print iframe.
async function wholePagePrintUnaffected(page) {
  const prev = await page.evaluate(() => matchMedia("print").matches);
  await page.emulateMedia({ media: "print" });
  expect(await mainClass(page)).toBe(false);
  expect(await disp(page, "header")).not.toBe("none");
  expect(await disp(page, "main")).not.toBe("none");
  const shownFrames = await page.evaluate(() => [...document.querySelectorAll("iframe.wl-print-frame")].filter(f => getComputedStyle(f).display !== "none").length);
  expect(shownFrames).toBe(0);
  if (!prev) await page.emulateMedia({ media: "screen" });
}

module.exports = {
  installHarness, frames, printActive, activeFrameCount, frameCount, mainClass, calls, callCount,
  fireActive, rememberActive, fireRemembered, fireMain, disp, openSyllabus, clickPrint, clickDialogButton,
  statusText, wholePagePrintUnaffected,
};
