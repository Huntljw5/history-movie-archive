// Comprehensive print-lifecycle test for the PR #86 wl-printing fix (local site/ only).
// Stubs window.print() so no native print dialog opens; records body class and print-media
// visibility of page chrome / syllabus at the instant print() is invoked.
const { test, expect } = require("@playwright/test");

const origin = "http://127.0.0.1:4173";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await page.addInitScript(() => {
    localStorage.setItem("hwmg.saved", JSON.stringify(["P01"]));
    window.__printCalls = [];
    window.print = function () {
      const vis = sel => { const el = document.querySelector(sel); return el ? el.checkVisibility() : null; }; // ancestor-aware (display:none on a parent counts)
      window.__printCalls.push({
        wlPrinting: document.body.classList.contains("wl-printing"),
        toolsVisible: vis("#wlTools"),
        headerVisible: vis("header"),
        syllabusVisible: vis("#wlSyllabusDlg"),
        actionsDisplay: getComputedStyle(document.querySelector("#wlSyllabusDlg .wl-actions") || document.body).display,
        printMedia: window.matchMedia("print").matches,
      });
      if (window.__printThrows) throw new Error("synthetic print failure");
      window.dispatchEvent(new Event("beforeprint"));
      window.dispatchEvent(new Event("afterprint"));
    };
  });
});

const hasClass = page => page.evaluate(() => document.body.classList.contains("wl-printing"));
const disp = (page, sel) => page.locator(sel).evaluate(el => getComputedStyle(el).display);
async function openSyllabus(page) {
  await page.getByRole("button", { name: "Study Syllabus" }).click();
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
}

test("1. opening the syllabus dialog does not add wl-printing", async ({ page }) => {
  await page.goto("/");
  expect(await hasClass(page)).toBe(false);
  await openSyllabus(page);
  expect(await hasClass(page)).toBe(false);
});

test("2a. normal whole-page print with dialog closed keeps page content visible", async ({ page }) => {
  await page.goto("/");
  await page.emulateMedia({ media: "print" });
  expect(await hasClass(page)).toBe(false);
  expect(await disp(page, "header")).not.toBe("none");
  expect(await disp(page, "#wlTools")).not.toBe("none");
  expect(await disp(page, "main")).not.toBe("none");
});

test("2b. normal whole-page print with syllabus open (not printed) keeps page content visible", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await page.emulateMedia({ media: "print" });
  expect(await hasClass(page)).toBe(false);
  expect(await disp(page, "header")).not.toBe("none");
  expect(await disp(page, "#wlTools")).not.toBe("none");
  expect(await disp(page, "main")).not.toBe("none");
  await page.emulateMedia({ media: "screen" });
  expect(await hasClass(page)).toBe(false);
});

test("2c. browser print (Ctrl+P / beforeprint) with syllabus open is normal page print", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await page.evaluate(() => window.dispatchEvent(new Event("beforeprint")));
  expect(await hasClass(page)).toBe(false);
  await page.emulateMedia({ media: "print" });
  await page.evaluate(() => window.dispatchEvent(new Event("beforeprint")));
  expect(await hasClass(page)).toBe(false);
  expect(await disp(page, "header")).not.toBe("none");
  await page.evaluate(() => window.dispatchEvent(new Event("afterprint")));
  await page.emulateMedia({ media: "screen" });
  expect(await hasClass(page)).toBe(false);
});

test("3. Print Syllabus applies wl-printing during window.print() and removes it afterwards", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await page.emulateMedia({ media: "print" });
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  const calls = await page.evaluate(() => window.__printCalls);
  expect(calls).toHaveLength(1);
  expect(calls[0].printMedia).toBe(true);
  expect(calls[0].wlPrinting).toBe(true);
  expect(calls[0].toolsVisible).toBe(false);
  expect(calls[0].headerVisible).toBe(false);
  expect(calls[0].syllabusVisible).toBe(true);
  expect(calls[0].actionsDisplay).toBe("none");
  await page.waitForTimeout(50);
  expect(await hasClass(page)).toBe(false);
  // after the targeted print, a normal print with the dialog still open is a normal page print
  expect(await disp(page, "header")).not.toBe("none");
  await page.emulateMedia({ media: "screen" });
  expect(await hasClass(page)).toBe(false);
});

test("3b. targeted print hides every non-syllabus body child while active", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await page.emulateMedia({ media: "print" });
  // capture visibility of all body children inside print by making the stub record them
  await page.evaluate(() => {
    const orig = window.print;
    window.print = function () {
      window.__children = [...document.body.children].map(el => [el.id || el.tagName, getComputedStyle(el).display]);
      window.__cls = document.body.classList.contains("wl-printing");
      orig();
    };
  });
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  const r = await page.evaluate(() => ({ children: window.__children, cls: window.__cls }));
  expect(r.cls).toBe(true);
  for (const [name, d] of r.children) {
    if (name === "wlSyllabusDlg") expect(d, name).not.toBe("none");
    else expect(d, name).toBe("none");
  }
  await page.waitForTimeout(50);
  expect(await hasClass(page)).toBe(false);
});

test("4a. window.print() throwing leaves wl-printing off", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await page.evaluate(() => { window.__printThrows = true; });
  const failure = page.waitForEvent("pageerror");
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  expect((await failure).message).toContain("synthetic print failure");
  expect(await page.evaluate(() => window.__printCalls[0].wlPrinting)).toBe(true);
  await page.waitForTimeout(50);
  expect(await hasClass(page)).toBe(false);
  await page.locator("#wlSyllabusDlg").getByRole("button", { name: "Close" }).click();
  expect(await hasClass(page)).toBe(false);
});

test("4b. showModal throwing while opening the syllabus leaves wl-printing off", async ({ page }) => {
  await page.addInitScript(() => {
    const original = HTMLDialogElement.prototype.showModal;
    HTMLDialogElement.prototype.showModal = function () {
      if (this.id === "wlSyllabusDlg") throw new Error("synthetic dialog failure");
      return original.call(this);
    };
  });
  await page.goto("/");
  const failure = page.waitForEvent("pageerror");
  await page.getByRole("button", { name: "Study Syllabus" }).click();
  expect((await failure).message).toContain("synthetic dialog failure");
  await page.waitForTimeout(50);
  expect(await hasClass(page)).toBe(false);
  await page.emulateMedia({ media: "print" });
  expect(await disp(page, "header")).not.toBe("none");
});

test("5a. Close button leaves wl-printing off", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await page.locator("#wlSyllabusDlg").getByRole("button", { name: "Close" }).click();
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await hasClass(page)).toBe(false);
});

test("5b. Escape (cancel) leaves wl-printing off and restores focus", async ({ page }) => {
  await page.goto("/");
  const opener = page.getByRole("button", { name: "Study Syllabus" });
  await opener.click();
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await hasClass(page)).toBe(false);
  await expect(opener).toBeFocused();
});

test("5c. cancel during an active (non-blocking) syllabus print clears wl-printing", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  // simulate a browser whose print() returns while the preview is still open in print media
  await page.evaluate(() => {
    window.print = function () { window.__printCalls.push({ wlPrinting: document.body.classList.contains("wl-printing") }); };
  });
  await page.emulateMedia({ media: "print" });
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  await page.waitForTimeout(50);
  expect(await page.evaluate(() => window.__printCalls[0].wlPrinting)).toBe(true);
  expect(await hasClass(page)).toBe(true); // still active: preview open, no afterprint yet
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await hasClass(page)).toBe(false);
});

test("5d. afterprint / leaving print media clears a non-blocking syllabus print", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await page.evaluate(() => { window.print = function () { window.__printCalls.push({ wlPrinting: document.body.classList.contains("wl-printing") }); }; });
  await page.emulateMedia({ media: "print" });
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  await page.waitForTimeout(50);
  expect(await hasClass(page)).toBe(true);
  await page.evaluate(() => window.dispatchEvent(new Event("afterprint")));
  expect(await hasClass(page)).toBe(false);
  await page.emulateMedia({ media: "screen" });
  // second run: cleared by leaving print media
  await page.emulateMedia({ media: "print" });
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  await page.waitForTimeout(50);
  expect(await hasClass(page)).toBe(true);
  await page.emulateMedia({ media: "screen" });
  await page.waitForTimeout(50);
  expect(await hasClass(page)).toBe(false);
});

test("6. reopening the syllabus after printing starts clean", async ({ page }) => {
  await page.goto("/");
  await openSyllabus(page);
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  await page.locator("#wlSyllabusDlg").getByRole("button", { name: "Close" }).click();
  await openSyllabus(page);
  expect(await hasClass(page)).toBe(false);
  await page.emulateMedia({ media: "print" });
  expect(await disp(page, "header")).not.toBe("none");
});
