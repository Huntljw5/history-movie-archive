const { test: base, expect } = require("@playwright/test");
const fs = require("node:fs");
const origin = "http://127.0.0.1:4173";
const test = base.extend({
  isolation: [async ({ page }, use) => {
    const errors = [];
    await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
      if (message.type() === "error" && (message.location().url.startsWith(origin) || (!message.location().url && !message.text().startsWith("Failed to load resource:")))) errors.push(message.text());
    });
    await use();
    expect(errors).toEqual([]);
  }, { auto: true }]
});

async function seed(page, ids) {
  await page.addInitScript(values => localStorage.setItem("hwmg.saved", JSON.stringify(values)), ids);
}
async function stored(page) {
  return page.evaluate(() => JSON.parse(localStorage.getItem("hwmg.saved")));
}

test("toolbar, saving and sharing in catalog order", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/");
  await expect(page.getByRole("region", { name: "Saved list sharing and export" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Copy Share Link" })).toBeDisabled();
  await page.locator('[data-save="P01"]').first().click();
  await page.getByRole("button", { name: "Copy Share Link" }).click();
  await expect(page.locator("#wlTools [aria-live]")).toContainText("Link copied");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(origin + "/#saved=P01");
});

for (const choice of ["Merge", "Replace", "Cancel"]) {
  test(`shared list ${choice} preserves explicit choice and updates controls`, async ({ page }) => {
    await seed(page, ["P02"]);
    await page.goto("/#saved=hw:dunkirk:2017,P01,hw:troy:2004,hw:dunkirk:20");
    const dialog = page.locator("#wlImportDlg");
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText("1 paired films, 1 double features, 1 Extended Archive");
    await expect(dialog).toContainText("1 entries were not recognized");
    expect(await stored(page)).toEqual(["P02"]);
    await expect(dialog).toContainText("Replacing would remove 1");
    await dialog.getByRole("button", { name: choice, exact: false }).click();
    await expect(dialog).not.toBeVisible();
    expect(new URL(page.url()).hash).toBe("");
    const expected = choice === "Cancel" ? ["P02"] : choice === "Replace" ? ["hw:dunkirk:2017", "P01", "hw:troy:2004"] : ["P02", "hw:dunkirk:2017", "P01", "hw:troy:2004"];
    expect(await stored(page)).toEqual(expected);
    if (choice !== "Cancel") await expect(page.locator('[data-save="P01"]').first()).toContainText("Saved");
  });
}

test("hostile and malformed hashes never execute and Escape cancels", async ({ page }) => {
  let dialogs = 0;
  page.on("dialog", dialog => { dialogs++; dialog.dismiss(); });
  for (const payload of ["<img src=x onerror=alert(1)>", 'hw:dunkirk:2017"><script>alert(1)</script>', "%3Csvg%20onload%3Dalert(1)%3E", "javascript:alert(1)", "__proto__", "constructor", "%E0%A4%A", "%"]) {
    await page.goto("/#saved=" + payload);
    await expect(page.locator("#wlImportDlg")).toBeVisible();
    await expect(page.locator("#wlImportDlg img, #wlImportDlg svg, #wlImportDlg script")).toHaveCount(0);
    await page.keyboard.press("Escape");
    await expect(page.locator("#wlImportDlg")).not.toBeVisible();
  }
  expect(dialogs).toBe(0);
});

test("archive failure leaves known IDs importable and reports unchecked IDs", async ({ page }) => {
  await page.addInitScript(() => {
    const original = window.fetch;
    window.fetch = (url, options) => String(url).includes("extended_archive.json") ? Promise.reject(new Error("offline")) : original(url, options);
  });
  await page.goto("/#saved=P01,hw:troy:2004");
  const dialog = page.locator("#wlImportDlg");
  await expect(dialog).toContainText("1 entries could not be checked");
  await dialog.getByRole("button", { name: "Merge" }).click();
  expect(await stored(page)).toEqual(["P01"]);
});

test("copy fallback exposes selectable text when both clipboard methods fail", async ({ page }) => {
  await seed(page, ["P01"]);
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {value: undefined, configurable: true});
    document.execCommand = () => false;
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Copy Markdown" }).click();
  const fallback = page.getByRole("textbox", { name: "Text to copy manually" });
  await expect(fallback).toBeVisible();
  await expect(fallback).toHaveValue(/Double features/);
});

test("syllabus, print, exports, and responsive layout", async ({ page, context }, info) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await seed(page, ["P01", "hw:troy:2004"]);
  await page.goto("/");
  await page.getByRole("button", { name: "Study Syllabus" }).click();
  const dialog = page.locator("#wlSyllabusDlg");
  await expect(dialog).toContainText("Watch first");
  await expect(dialog).toContainText("Then watch");
  await expect(dialog).toContainText("Extended Archive · standalone");
  await expect(dialog).toContainText("Companion book not yet listed.");
  // PR #86: opening the syllabus must NOT activate the targeted-print state.
  await expect(page.locator("body")).not.toHaveClass(/wl-printing/);
  // Normal whole-page print while the syllabus is open (no syllabus Print click) keeps page content.
  await page.emulateMedia({ media: "print" });
  await expect(page.locator("#wlTools")).toBeVisible();
  await expect(page.locator("header")).toBeVisible();
  await page.emulateMedia({ media: "screen" });
  // Targeted print (PR #20 Round 4: printed from an isolated syllabus iframe document). The
  // iframe's print() is stubbed and records the print document at the moment it is called.
  await page.evaluate(() => {
    const desc = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, "contentWindow");
    Object.defineProperty(HTMLIFrameElement.prototype, "contentWindow", { configurable: true, get() {
      const w = desc.get.call(this);
      if (w && !w.__wlPatched) {
        w.__wlPatched = true;
        w.print = () => {
          const d = w.document;
          const shown = sel => document.querySelector(sel).checkVisibility();
          window.__syllabusPrint = {
            frame: !!(w.frameElement && w.frameElement.classList.contains("wl-print-frame")),
            wlPrinting: document.body.classList.contains("wl-printing"),
            tools: shown("#wlTools"),
            header: shown("header"),
            syllabus: d.body.innerText.includes("Study Syllabus"),
            actions: !!d.querySelector(".wl-actions, button"),
            linkColor: getComputedStyle(d.querySelector("a")).color,
            printMedia: w.matchMedia("print").matches
          };
          w.dispatchEvent(new Event("beforeprint"));
          w.dispatchEvent(new Event("afterprint"));
        };
      }
      return w; } });
  });
  await page.emulateMedia({ media: "print" });
  await dialog.getByRole("button", { name: "Print / Save as PDF" }).click();
  expect(await page.evaluate(() => window.__syllabusPrint)).toEqual({
    frame: true, wlPrinting: false, tools: true, header: true, syllabus: true, actions: false,
    linkColor: "rgb(0, 0, 0)", printMedia: true
  });
  await expect(page.locator("body")).not.toHaveClass(/wl-printing/);
  await page.emulateMedia({ media: "screen" });
  await expect(page.locator("body")).not.toHaveClass(/wl-printing/);
  await dialog.getByRole("button", { name: "Close" }).click();
  await page.getByRole("button", { name: "Copy Markdown" }).click();
  await expect(page.locator("#wlTools [aria-live]")).toContainText("Markdown copied");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("## Double features");
  const csvDownload = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download CSV" }).click();
  const csv = await csvDownload;
  expect(csv.suggestedFilename()).toMatch(/^history-war-saved-list-\d{4}-\d{2}-\d{2}\.csv$/);
  const bytes = fs.readFileSync(await csv.path());
  expect([...bytes.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
  expect(bytes.toString("utf8")).toContain('"saved_id","saved_kind","title"');
  expect(bytes.toString("utf8").trimEnd().split("\r\n")).toHaveLength(4);
  const mdDownload = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download Markdown" }).click();
  expect((await mdDownload).suggestedFilename()).toMatch(/\.md$/);
  if (info.project.name === "mobile") {
    for (const theme of ["light", "dark"]) {
      if (theme === "dark") await page.locator("#themeBtn").click();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(await page.evaluate(() => document.documentElement.clientWidth));
    }
  }
});
