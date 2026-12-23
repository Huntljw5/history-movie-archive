// Release safeguards requested in Dot's PR #60 review (syllabus/share tools, storage, focus, source roles).
const { test: base, expect } = require("@playwright/test");

const origin = "http://127.0.0.1:4173";
const test = base.extend({
  guard: [async ({ page }, use) => {
    const errors = [];
    await page.context().route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
      if (message.type() === "error" && (message.location().url.startsWith(origin) ||
          (!message.location().url && !message.text().startsWith("Failed to load resource:")))) errors.push(message.text());
    });
    await use();
    expect(errors).toEqual([]);
  }, { auto: true }]
});

const seed = (page, value) => page.addInitScript(v => { if (!sessionStorage.getItem("seeded")) { localStorage.setItem("hwmg.saved", v); sessionStorage.setItem("seeded", "1"); } }, JSON.stringify(value));
const stored = page => page.evaluate(() => JSON.parse(localStorage.getItem("hwmg.saved")));
const status = page => page.locator("#wlTools .wl-status");
const noClipboard = page => page.addInitScript(() => {
  Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
  document.execCommand = () => false;
});

test("share link is origin and path only, and says what it discloses", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await seed(page, ["P01"]);
  await page.goto("/?private=example&utm=x");
  await page.getByRole("button", { name: "Copy Share Link" }).click();
  await expect(status(page)).toContainText("Link copied.");
  await expect(status(page)).toContainText("can see the titles");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(origin + "/#saved=P01");
});

test("analytics path never includes the shared list", async ({ page }) => {
  await page.goto("/#saved=P01,P02");
  await expect(page.locator("#wlImportDlg")).toBeVisible();
  const path = await page.evaluate(() => window.goatcounter.path(location.pathname));
  expect(path).toBe("/");
});

test("a list over the 16,000 character cap is not turned into a link", async ({ page }) => {
  await page.goto("/");
  await page.evaluate(() => {
    for (let i = 0; i < 600; i++) {
      const id = "hw:synthetic-long-title-used-only-by-this-test-" + i + ":1900";
      DATA.films.push({ film_id: id });
      saved.add(id);
    }
  });
  await page.locator('[data-save="P01"]').first().click();
  await page.getByRole("button", { name: "Copy Share Link" }).click();
  await expect(status(page)).toContainText("too long to share");
});

test("navigating away invalidates a pending import confirmation", async ({ page }) => {
  await seed(page, ["P03"]);
  await page.goto("/#saved=P01");
  const dialog = page.locator("#wlImportDlg");
  await expect(dialog).toBeVisible();
  await page.evaluate(() => { location.hash = "#saved=P02"; });
  await expect(dialog).toContainText("1 double features");
  await page.evaluate(() => { location.hash = "#view=films"; });
  await expect(dialog).not.toBeVisible();
  expect(await stored(page)).toEqual(["P03"]);
  await page.evaluate(() => { location.hash = "#saved=P01"; });
  await expect(dialog).toBeVisible();
  await page.evaluate(() => history.replaceState(null, "", "#view=pairs"));
  await dialog.getByRole("button", { name: "Replace my Saved list" }).click();
  await expect(status(page)).toContainText("Nothing changed");
  expect(await stored(page)).toEqual(["P03"]);
});

test("repeated copy failures keep one manual field and return focus", async ({ page }) => {
  await seed(page, ["P01"]);
  await noClipboard(page);
  await page.goto("/");
  const copyMd = page.getByRole("button", { name: "Copy Markdown" });
  await copyMd.click();
  await copyMd.click();
  await page.getByRole("button", { name: "Copy Share Link" }).click();
  await expect(page.locator("#wlTools textarea")).toHaveCount(1);
  await expect(page.locator("#wlTools textarea")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.locator("#wlTools textarea")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Copy Share Link" })).toBeFocused();
});

test("closing the syllabus returns focus, and book links carry the placeholder tag", async ({ page }) => {
  await seed(page, ["P01"]);
  await page.goto("/");
  const withBook = await page.evaluate(async () => (await (await fetch("extended_archive.json")).json()).titles.find(t => t.book_amazon_url));
  await page.evaluate(v => localStorage.setItem("hwmg.saved", JSON.stringify(v)), ["P01", withBook.film_id]);
  await page.reload();
  const open = page.getByRole("button", { name: "Study Syllabus" });
  await open.focus();
  await page.keyboard.press("Enter");
  const dialog = page.locator("#wlSyllabusDlg");
  await expect(dialog).toContainText(withBook.book_title);
  const links = await dialog.locator("a").evaluateAll(all => all.map(a => a.href));
  expect(links).toContain(withBook.book_amazon_url);
  expect(links.every(h => h.endsWith("?tag=YOURTAG-20"))).toBe(true);
  await expect(dialog).toContainText("As an Amazon Associate");
  await page.keyboard.press("Escape");
  await expect(open).toBeFocused();
});

test("Replace is disabled while the Extended Archive is missing, and recovers without a reload", async ({ page }) => {
  await seed(page, ["hw:troy:2004", "P02"]);
  await page.addInitScript(() => {
    const original = window.fetch;
    window.__failArchive = true;
    window.fetch = (url, options) => window.__failArchive && String(url).includes("extended_archive.json") ? Promise.reject(new Error("offline")) : original(url, options);
  });
  await page.goto("/#saved=P01");
  const dialog = page.locator("#wlImportDlg");
  await expect(dialog.getByRole("button", { name: "Replace my Saved list" })).toBeDisabled();
  await expect(dialog).toContainText("Replace is turned off");
  await dialog.getByRole("button", { name: "Merge" }).click();
  expect(await stored(page)).toEqual(["hw:troy:2004", "P02", "P01"]);
  await page.evaluate(() => { window.__failArchive = false; location.hash = "#saved=P01"; });
  await expect(dialog.getByRole("button", { name: "Replace my Saved list" })).toBeEnabled();
});

test("blocked storage is reported instead of claiming the import was saved", async ({ page }) => {
  await seed(page, ["P03"]);
  await page.goto("/#saved=P01");
  await page.evaluate(() => { Storage.prototype.setItem = () => { throw new DOMException("full", "QuotaExceededError"); }; });
  await page.locator("#wlImportDlg").getByRole("button", { name: "Merge" }).click();
  await expect(status(page)).toContainText("for this visit only");
  await expect(page.locator("#wlTools")).toContainText("not saved");
  expect(await stored(page)).toEqual(["P03"]);
});

for (const bad of ['{"a":1}', "5", '"P01"', "not json"]) {
  test("malformed saved state " + bad + " loads safely and is not rewritten", async ({ page }) => {
    await page.addInitScript(v => localStorage.setItem("hwmg.saved", v), bad);
    await page.goto("/");
    await expect(page.locator("#wlTools")).toContainText("Saved: 0");
    expect(await page.evaluate(() => localStorage.getItem("hwmg.saved"))).toBe(bad);
  });
}

test("saves made in another tab are picked up", async ({ page, context }) => {
  await page.goto("/");
  const other = await context.newPage();
  await other.goto("/");
  await other.locator('[data-save="P01"]').first().click();
  await expect(page.locator("#wlTools")).toContainText("Saved: 1");
  await expect(page.locator('[data-save="P01"]').first()).toContainText("Saved");
});

test("source roles are visible next to non-ordinary links", async ({ page }) => {
  await page.goto("/#view=extended");
  const cardFor = async name => {
    await page.locator("#q").fill(name);
    return page.locator("#view article.eacard").filter({ has: page.locator("h3", { hasText: name }) }).first();
  };
  await expect(await cardFor("Captain Phillips")).toContainText("based on Richard Phillips's memoir");
  await expect(await cardFor("Lagaan")).toContainText("Watch 2026 re-release trailer");
  await expect(await cardFor("Centurion")).toContainText("Guardian Reel History, critic's essay");
  await expect(await cardFor("From the Earth to the Moon")).toContainText("NASA background");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  for (const [id, label] of [["hw:frantz:2016", "Archived copy, 29 Jun 2026"], ["hw:9th-company:2005", "Archived studio synopsis and runtime, not battle history"]]) {
    await page.goto("about:blank");
    await page.goto("/#film=" + id);
    await expect(page.locator("#dlg .sources")).toContainText(label);
  }
  await page.goto("about:blank");
  await page.goto("/#film=hw:platoon:1986");
  await page.locator('#dlg [data-lens-key="progressive"], #dlg .dl-pill[data-dl-lens="progressive"]').first().click();
  await expect(page.locator("#dlg")).toContainText("Archived copy: People interview, April 1987");
});

test("Save inside the film dialog keeps keyboard focus on that button", async ({ page }) => {
  await page.goto("/#film=hw:platoon:1986");
  const save = page.locator('#dlg [data-save="hw:platoon:1986"]').first();
  await save.focus();
  await page.keyboard.press("Enter");
  await expect(save).toBeFocused();
});
