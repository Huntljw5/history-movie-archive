// Keyboard-only smoke test (Dot PR #60): no mouse or tap anywhere in this file.
const { test, expect } = require("@playwright/test");

const origin = "http://127.0.0.1:4173";

async function tabTo(page, predicate, arg, limit = 400) {
  for (let i = 0; i < limit; i++) {
    await page.keyboard.press("Tab");
    if (await page.evaluate(predicate, arg)) return;
  }
  throw new Error("control not reachable with Tab");
}

test("open, change lens, compare, jump, close and deep link using only the keyboard", async ({ page }) => {
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  const fresh = async hash => { await page.goto("about:blank"); await page.goto("/" + hash); };
  await fresh("#view=pairs");
  await tabTo(page, () => !!document.activeElement.closest("#view") && !!document.activeElement.dataset.film);
  const openerId = await page.evaluate(() => document.activeElement.dataset.film);
  await page.keyboard.press("Enter");
  const dialog = page.locator("#dlg");
  await expect(dialog).toBeVisible();
  const inside = () => dialog.evaluate(el => el.contains(document.activeElement));
  await expect.poll(inside).toBe(true);
  // A native modal dialog may hand focus to the browser chrome (reported as <body>) at its edges,
  // but it must never reach a page control behind the dialog.
  for (const key of ["Tab", "Shift+Tab", "Shift+Tab", "Shift+Tab", "Tab", "Tab"]) {
    await page.keyboard.press(key);
    expect(await dialog.evaluate(el => document.activeElement === document.body || el.contains(document.activeElement))).toBe(true);
  }
  await page.keyboard.press("Escape");
  await expect(dialog).not.toBeVisible();
  await expect(page.locator('#view [data-film="' + openerId + '"]').first()).toBeFocused();

  await fresh("#view=pairs");
  await tabTo(page, () => !!document.activeElement.closest("#pair-P09") && !!document.activeElement.dataset.film);
  await page.keyboard.press("Enter");
  await tabTo(page, () => !!document.activeElement.matches("#dlg .dl-mini .dl-pill[data-dl-lens]"));
  await page.keyboard.press("End");
  await expect(dialog.locator('.dl-mini [data-dl-lens="progressive"]')).toBeFocused();
  await page.keyboard.press("Home");
  await page.keyboard.press("ArrowRight");
  await expect(dialog.locator('.dl-mini [data-dl-lens="traditional"]')).toHaveAttribute("aria-checked", "true");
  await tabTo(page, () => !!document.activeElement.matches("#dlg [data-dl-compare]"));
  for (const state of ["true", "false", "true", "false"]) {
    await page.keyboard.press("Enter");
    await expect(dialog.locator("[data-dl-compare]")).toHaveAttribute("aria-pressed", state);
  }
  await tabTo(page, () => /Jump to paired film/.test(document.activeElement.textContent) && !!document.activeElement.closest("#dlg"));
  await page.keyboard.press("Enter");
  await expect(dialog.locator("button[data-close]")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(dialog).not.toBeVisible();
  expect(await page.evaluate(() => document.activeElement !== document.body && document.activeElement.getClientRects().length > 0)).toBe(true);

  // Deep link to a film, then an opener that the current filter has removed.
  await fresh("#film=hw:platoon:1986");
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator('#view [data-film="hw:platoon:1986"]').first()).toBeFocused();
  await page.locator("#q").fill("zzzz-no-match");
  await page.evaluate(() => openFilm("hw:platoon:1986"));
  await page.keyboard.press("Escape");
  await expect(page.locator('nav.tabs button[aria-selected="true"]')).toBeFocused();
  expect(errors).toEqual([]);
});
