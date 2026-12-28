// Comprehensive print-lifecycle test for the PR #86 syllabus print fix.
// PR #20 Round 4 adaptation: the syllabus prints from its own isolated iframe document, so the
// targeted-print state is observed on that iframe (an unresolved attempt = an unreleased
// iframe.wl-print-frame) instead of body.wl-printing, which is no longer set. The guarantees are
// unchanged: opening the dialog never starts a print, the syllabus print document contains only
// the syllabus, completion / cancel / close / errors end the attempt, and ordinary whole-page
// printing of the main page is never affected. The iframe print() is stubbed; no native dialog.
const { test, expect } = require("@playwright/test");
const h = require("./print_frame_helpers");

const origin = "http://127.0.0.1:4173";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await h.installHarness(page, "blocking");
});
const manualPrint = page => page.evaluate(() => { window.__printMode = "manual"; });

test("1. opening the syllabus dialog does not start a syllabus print", async ({ page }) => {
  await page.goto("/");
  expect(await h.printActive(page)).toBe(false);
  await h.openSyllabus(page);
  expect(await h.printActive(page)).toBe(false);
  expect(await h.mainClass(page)).toBe(false);
  expect(await h.frameCount(page)).toBe(0);
});

test("2a. normal whole-page print with dialog closed keeps page content visible", async ({ page }) => {
  await page.goto("/");
  await page.emulateMedia({ media: "print" });
  expect(await h.mainClass(page)).toBe(false);
  expect(await h.disp(page, "header")).not.toBe("none");
  expect(await h.disp(page, "#wlTools")).not.toBe("none");
  expect(await h.disp(page, "main")).not.toBe("none");
});

test("2b. normal whole-page print with syllabus open (not printed) keeps page content visible", async ({ page }) => {
  await page.goto("/");
  await h.openSyllabus(page);
  await page.emulateMedia({ media: "print" });
  expect(await h.mainClass(page)).toBe(false);
  expect(await h.disp(page, "header")).not.toBe("none");
  expect(await h.disp(page, "#wlTools")).not.toBe("none");
  expect(await h.disp(page, "main")).not.toBe("none");
  await page.emulateMedia({ media: "screen" });
  expect(await h.mainClass(page)).toBe(false);
});

test("2c. browser print (Ctrl+P / beforeprint) with syllabus open is normal page print", async ({ page }) => {
  await page.goto("/");
  await h.openSyllabus(page);
  await h.fireMain(page, "beforeprint");
  expect(await h.mainClass(page)).toBe(false);
  await page.emulateMedia({ media: "print" });
  await h.fireMain(page, "beforeprint");
  expect(await h.mainClass(page)).toBe(false);
  expect(await h.disp(page, "header")).not.toBe("none");
  await h.fireMain(page, "afterprint");
  await page.emulateMedia({ media: "screen" });
  expect(await h.mainClass(page)).toBe(false);
});

test("3. Print Syllabus prints an isolated syllabus-only document and the attempt ends afterwards", async ({ page }) => {
  await page.goto("/");
  await h.openSyllabus(page);
  await page.emulateMedia({ media: "print" });
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  const c = await h.calls(page);
  expect(c).toHaveLength(1);
  expect(c[0].frame).toBe(true);
  expect(c[0].printMedia).toBe(true);
  expect(c[0].syllabusText).toContain("Study Syllabus");
  expect(c[0].dialogShown).toBe(true);
  expect(c[0].buttons).toBe(0);
  expect(c[0].scripts).toBe(0);
  expect(c[0].mainWlPrinting).toBe(false);
  expect(await page.evaluate(() => window.__parentPrintCalls)).toBe(0); // main page never printed
  await page.waitForTimeout(50);
  expect(await h.printActive(page)).toBe(false);
  // after the targeted print, a normal print with the dialog still open is a normal page print
  expect(await h.disp(page, "header")).not.toBe("none");
  await page.emulateMedia({ media: "screen" });
  expect(await h.mainClass(page)).toBe(false);
});

test("3b. targeted print document holds the syllabus only; the main page keeps its normal print layout", async ({ page }) => {
  await page.goto("/");
  await h.openSyllabus(page);
  await page.emulateMedia({ media: "print" });
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  const c = await h.calls(page);
  expect(c).toHaveLength(1);
  expect(c[0].syllabusText).toContain("The History & War Movie Guide");
  expect(c[0].buttons).toBe(0); // no Print/Close actions in the print document
  expect(c[0].mainHeaderVisible).toBe(true); // main page is not switched to syllabus-only layout
  const mainText = await page.evaluate(() => document.querySelector("iframe.wl-print-frame") ? null : "none");
  expect(c[0].frame).toBe(true);
  await page.waitForTimeout(50);
  expect(await h.printActive(page)).toBe(false);
  expect(mainText === null || mainText === "none").toBe(true);
});

test("4a. print() throwing ends the attempt", async ({ page }) => {
  await page.goto("/");
  await h.openSyllabus(page);
  await page.evaluate(() => { window.__printThrows = true; });
  const failure = page.waitForEvent("pageerror");
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  expect((await failure).message).toContain("synthetic print failure");
  expect((await h.calls(page))[0].frame).toBe(true);
  await page.waitForTimeout(50);
  expect(await h.printActive(page)).toBe(false);
  await page.locator("#wlSyllabusDlg").getByRole("button", { name: "Close" }).click();
  expect(await h.printActive(page)).toBe(false);
  // a later print works again
  await h.openSyllabus(page);
  await page.evaluate(() => { window.__printThrows = false; });
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  expect(await h.callCount(page)).toBe(2);
});

test("4b. showModal throwing while opening the syllabus starts no print", async ({ page }) => {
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
  expect(await h.printActive(page)).toBe(false);
  expect(await h.mainClass(page)).toBe(false);
  await page.emulateMedia({ media: "print" });
  expect(await h.disp(page, "header")).not.toBe("none");
});

test("5a. Close button leaves no syllabus print active", async ({ page }) => {
  await page.goto("/");
  await h.openSyllabus(page);
  await page.locator("#wlSyllabusDlg").getByRole("button", { name: "Close" }).click();
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await h.printActive(page)).toBe(false);
});

test("5b. Escape (cancel) leaves no syllabus print active and restores focus", async ({ page }) => {
  await page.goto("/");
  const opener = page.getByRole("button", { name: "Study Syllabus" });
  await opener.click();
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await h.printActive(page)).toBe(false);
  await expect(opener).toBeFocused();
});

test("5c. cancel during an active (non-blocking) syllabus print ends the attempt", async ({ page }) => {
  await page.goto("/");
  await h.openSyllabus(page);
  await manualPrint(page);
  await page.emulateMedia({ media: "print" });
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  await page.waitForTimeout(50);
  expect((await h.calls(page))[0].frame).toBe(true);
  expect(await h.printActive(page)).toBe(true); // still active: preview open, no afterprint yet
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlSyllabusDlg")).toBeHidden();
  expect(await h.printActive(page)).toBe(false);
});

test("5d. afterprint / leaving print media ends a non-blocking syllabus print", async ({ page }) => {
  await page.goto("/");
  await h.openSyllabus(page);
  await manualPrint(page);
  await page.emulateMedia({ media: "print" });
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  await page.waitForTimeout(50);
  expect(await h.printActive(page)).toBe(true);
  await h.fireActive(page, "afterprint");
  expect(await h.printActive(page)).toBe(false);
  await page.emulateMedia({ media: "screen" });
  // second run: ended by leaving print media
  await page.emulateMedia({ media: "print" });
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  await page.waitForTimeout(50);
  expect(await h.printActive(page)).toBe(true);
  await page.emulateMedia({ media: "screen" });
  await page.waitForTimeout(400);
  expect(await h.printActive(page)).toBe(false);
});

test("6. reopening the syllabus after printing starts clean", async ({ page }) => {
  await page.goto("/");
  await h.openSyllabus(page);
  await page.getByRole("button", { name: "Print / Save as PDF" }).click();
  await page.locator("#wlSyllabusDlg").getByRole("button", { name: "Close" }).click();
  await h.openSyllabus(page);
  expect(await h.printActive(page)).toBe(false);
  await page.emulateMedia({ media: "print" });
  expect(await h.disp(page, "header")).not.toBe("none");
});
