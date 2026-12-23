const { test: base, expect } = require("@playwright/test");

const origin = "http://127.0.0.1:4173";
const names = ["Purely Historical", "Traditional / Classic", "Moderate / Synthesis", "Progressive / Revisionist"];
const keys = ["historical", "traditional", "moderate", "progressive"];

const test = base.extend({
  guard: [async ({ page }, use) => {
    const errors = [];
    await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
      if (message.type() === "error" && (message.location().url.startsWith(origin) ||
          (!message.location().url && !message.text().startsWith("Failed to load resource:")))) errors.push(message.text());
    });
    await use();
    expect(errors).toEqual([]);
  }, { auto: true }]
});

async function selected(group, index) {
  const radios = group.getByRole("radio");
  await expect(radios).toHaveCount(4);
  for (let i = 0; i < 4; i++) {
    await expect(radios.nth(i)).toHaveAttribute("aria-checked", String(i === index));
    await expect(radios.nth(i)).toHaveAttribute("tabindex", i === index ? "0" : "-1");
  }
}

async function overflow(page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
}

test("bar visibility, lens selections, keyboard, announcements and compare persistence", async ({ page }, testInfo) => {
  await page.goto("/#view=pairs");
  const bar = page.locator("#dlBar");
  const group = bar.getByRole("radiogroup");
  const compare = bar.getByRole("button", { name: "Compare all 4 side-by-side" });
  const live = bar.locator('[aria-live="polite"]');
  await expect(bar).toBeVisible();
  for (let i = 0; i < names.length; i++) {
    await group.getByRole("radio", { name: names[i] }).click();
    await selected(group, i);
    await expect(page.locator("#view .dl-slot .dl-card").first()).toHaveAttribute("data-dl", keys[i]);
  }
  await expect(live).toHaveText("Lens: Progressive / Revisionist");
  const sequence = [["ArrowRight", 0], ["ArrowLeft", 3], ["ArrowDown", 0], ["ArrowUp", 3], ["Home", 0], ["End", 3]];
  for (const [key, index] of sequence) {
    await page.keyboard.press(key);
    await selected(group, index);
    await expect(group.getByRole("radio").nth(index)).toBeFocused();
  }
  await page.keyboard.press("Tab");
  await expect(compare).toBeFocused();
  if (testInfo.project.name === "mobile") await overflow(page);
  await compare.click();
  await expect(compare).toHaveAttribute("aria-pressed", "true");
  await expect(live).toHaveText("Compare all 4 lenses");
  for (const radio of await group.getByRole("radio").all()) await expect(radio).toBeDisabled();
  for (const slot of await page.locator("#view .dl-slot").all()) await expect(slot.locator(".dl-card")).toHaveCount(4);
  if (testInfo.project.name === "mobile") await overflow(page);
  await page.reload();
  await expect(compare).toHaveAttribute("aria-pressed", "true");
  await selected(group, 3);
  await compare.click();
  await expect(compare).toBeFocused();
  await expect(compare).toHaveAttribute("aria-pressed", "false");
  await expect(live).toHaveText("Lens: Progressive / Revisionist");
  for (const slot of await page.locator("#view .dl-slot").all()) await expect(slot.locator(".dl-card")).toHaveCount(1);
  await page.reload();
  await selected(group, 3);
  await expect(compare).toHaveAttribute("aria-pressed", "false");
  await page.getByRole("tab", { name: "Extended Archive" }).click();
  await expect(bar).toBeHidden();
});

test("dialog keyboard controls, focus, jump and deep-link fallback", async ({ page }, testInfo) => {
  await page.goto("/#view=pairs");
  const opener = page.locator('#pair-P09 [data-film]').first();
  await opener.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toHaveAccessibleName(/.+/);
  await expect.poll(() => dialog.evaluate(el => el.contains(document.activeElement))).toBe(true);
  const group = dialog.getByRole("radiogroup", { name: "Viewing lens" });
  const compare = dialog.getByRole("button", { name: "Compare all 4", exact: true });
  const live = dialog.locator('[aria-live="polite"]');
  const first = group.getByRole("radio", { name: names[0] });
  await first.focus();
  await page.keyboard.press("End");
  await selected(group, 3);
  await expect(group.getByRole("radio").nth(3)).toBeFocused();
  await expect(live).toHaveText("Lens: Progressive / Revisionist");
  const scrollBefore = await page.locator("#sheet").evaluate(el => el.scrollTop);
  await compare.focus();
  const scrollAtCompare = await page.locator("#sheet").evaluate(el => el.scrollTop);
  await page.keyboard.press("Enter");
  await expect(compare).toBeFocused();
  await expect(compare).toHaveAttribute("aria-pressed", "true");
  await expect(live).toHaveText("Compare all 4 lenses");
  expect(await page.locator("#sheet").evaluate(el => el.scrollTop)).toBe(scrollAtCompare);
  expect(scrollBefore).toBeGreaterThanOrEqual(0);
  await expect(dialog.locator(".dl-slot .dl-card")).toHaveCount(4);
  if (testInfo.project.name === "mobile") await overflow(page);
  await page.keyboard.press("Escape");
  await expect(dialog).not.toBeVisible();
  await expect(opener).toBeFocused();
  await opener.click();
  await dialog.getByRole("button", { name: /Jump to paired film/ }).click();
  await expect(dialog.locator("button[data-close]")).toBeFocused();
  await dialog.locator("button[data-close]").click();
  await expect(opener).toBeFocused();

  const id = await opener.getAttribute("data-film");
  await page.goto("/#film=" + id);
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator(`#view [data-film="${id}"]`).first()).toBeFocused();
});
