const { test: base, expect } = require("@playwright/test");

const appOrigin = "http://127.0.0.1:4173";
const views = [
  { id: "pairs", name: "Double Features" },
  { id: "collections", name: "Collections" },
  { id: "films", name: "All Films" },
  { id: "timeline", name: "Timeline" },
  { id: "books", name: "Reading List" },
  { id: "extended", name: "Extended Archive" }
];

const test = base.extend({
  isolateNetworkAndStorage: [
    async ({ page }, use) => {
      await page.route("**/*", route => {
        const requestOrigin = new URL(route.request().url()).origin;
        return requestOrigin === appOrigin ? route.continue() : route.abort();
      });
      await use();
    },
    { auto: true }
  ],
  browserErrors: [
    async ({ page }, use) => {
      const errors = { page: [], console: [] };
      page.on("pageerror", error => errors.page.push(error.message));
      page.on("console", message => {
        if (message.type() !== "error") return;
        const source = message.location().url;
        if (source.startsWith(appOrigin) || (!source && !message.text().startsWith("Failed to load resource:"))) {
          errors.console.push(message.text());
        }
      });
      await use(errors);
      expect(errors.page, "uncaught page errors").toEqual([]);
      expect(errors.console, "console JavaScript errors").toEqual([]);
    },
    { auto: true }
  ]
});

async function cardCount(page) {
  return page.locator("#view > *").count();
}

async function assertLocalImagesLoaded(page) {
  await expect.poll(
    () => page.evaluate(() => {
      const images = [...document.images].filter(image => {
        const src = image.getAttribute("src");
        return src && new URL(src, location.href).origin === location.origin;
      });
      images.forEach(image => { image.loading = "eager"; });
      return images
        .filter(image => !image.complete || image.naturalWidth === 0)
        .map(image => image.getAttribute("src"));
    }),
    { timeout: 30_000, message: "all same-origin images should load" }
  ).toEqual([]);
}

async function assertNoMobileOverflow(page) {
  const dimensions = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth
  }));
  expect(dimensions.scrollWidth).toBeLessThanOrEqual(dimensions.innerWidth);
}

async function expectView(page, id) {
  await expect(page.locator(`nav.tabs [data-view="${id}"]`)).toHaveAttribute("aria-selected", "true");
  const expected = {
    pairs: ["#view > article[id^='pair-']", 135],
    collections: ["#view > .coll", 15],
    films: ["#view > .filmcard", 270],
    timeline: ["#view .tl-item", 270],
    books: ["#view > .bookcard", 270],
    extended: ["#view > .eacard", 225]
  };
  await expect(page.locator(expected[id][0])).toHaveCount(expected[id][1]);
}

test("switches cleanly through all six named views", async ({ page }, testInfo) => {
  await page.goto("/");

  for (const view of views) {
    await page.locator(`nav.tabs [data-view="${view.id}"]`).click();
    await expectView(page, view.id);
    await assertLocalImagesLoaded(page);
    if (testInfo.project.name === "mobile") await assertNoMobileOverflow(page);
  }
});

test("supports direct extended hash navigation, reload, Back, and Forward", async ({ page }) => {
  await page.goto("/#view=extended");
  await expectView(page, "extended");
  await page.reload();
  await expectView(page, "extended");

  await page.goto("/#view=films");
  await expectView(page, "films");
  await page.goto("/#view=extended");
  await expectView(page, "extended");

  await page.goBack();
  await expectView(page, "films");
  await page.goForward();
  await expectView(page, "extended");

  await page.locator('nav.tabs [data-view="films"]').click();
  await expectView(page, "films");
  await page.locator('nav.tabs [data-view="collections"]').click();
  await expectView(page, "collections");
  await page.goBack();
  await expectView(page, "films");
  await page.goForward();
  await expectView(page, "collections");
});

test("filters standard views by era and search, then restores the full list", async ({ page }) => {
  await page.goto("/");
  await page.locator('nav.tabs [data-view="films"]').click();
  await expectView(page, "films");
  const fullCount = await cardCount(page);

  const eras = await page.locator("#fEra option").evaluateAll(options =>
    options.map(option => option.value).filter(Boolean)
  );
  expect(eras.length).toBeGreaterThan(0);
  await page.locator("#fEra").selectOption(eras[0]);
  const eraCount = await cardCount(page);
  expect(eraCount).toBeGreaterThan(0);
  expect(eraCount).toBeLessThan(fullCount);

  await page.locator("#clearBtn").click();
  expect(await cardCount(page)).toBe(fullCount);
  await expect(page.locator("#fEra")).toHaveValue("");

  const searchText = (await page.locator("#view h3").first().innerText()).trim();
  await page.locator("#q").fill(searchText);
  const searchCount = await cardCount(page);
  expect(searchCount).toBeGreaterThan(0);
  expect(searchCount).toBeLessThan(fullCount);

  await page.locator("#clearBtn").click();
  expect(await cardCount(page)).toBe(fullCount);
  await expect(page.locator("#q")).toHaveValue("");
});

test("filters Extended Archive by era and format, searches, sorts, and clears", async ({ page }) => {
  await page.goto("/#view=extended");
  await expectView(page, "extended");
  const fullCount = await cardCount(page);

  const eraPill = page.locator('#pillBar [data-ea-bucket]:not([data-ea-bucket=""])').first();
  await eraPill.click();
  const eraCount = await cardCount(page);
  expect(eraCount).toBeGreaterThan(0);
  expect(eraCount).toBeLessThan(fullCount);
  await page.locator("#clearBtn").click();
  expect(await cardCount(page)).toBe(fullCount);

  const originalOrder = await page.locator("#view > .eacard").evaluateAll(cards => cards.map(card => card.id));
  const sortValues = await page.locator("#eaSort option").evaluateAll(options =>
    options.map(option => option.value).filter(Boolean)
  );
  expect(sortValues).toContain("title");
  await page.locator("#eaSort").selectOption("title");
  const sortedTitles = (await page.locator("#view > .eacard h3").allTextContents())
    .map(title => title.replace(/\s+\(\d{4}\)$/, ""));
  expect(sortedTitles).toEqual([...sortedTitles].sort((a, b) => a.localeCompare(b)));
  expect(await page.locator("#view > .eacard").evaluateAll(cards => cards.map(card => card.id)))
    .not.toEqual(originalOrder);

  const formats = await page.locator("#eaFormat option").evaluateAll(options =>
    options.map(option => option.value).filter(Boolean)
  );
  expect(formats.length).toBeGreaterThan(0);
  await page.locator("#eaFormat").selectOption(formats[0]);
  const formatCount = await cardCount(page);
  expect(formatCount).toBeGreaterThan(0);
  expect(formatCount).toBeLessThan(fullCount);

  const title = (await page.locator("#view > .eacard h3").first().innerText()).trim();
  await page.locator("#q").fill(title);
  const searchCount = await cardCount(page);
  expect(searchCount).toBeGreaterThan(0);
  expect(searchCount).toBeLessThan(formatCount);

  await page.locator("#clearBtn").click();
  expect(await cardCount(page)).toBe(fullCount);
  await expect(page.locator("#eaFormat")).toHaveValue("");
  await expect(page.locator("#q")).toHaveValue("");
});

test("saves, unsaves, and retains saved state after a reload", async ({ page }) => {
  await page.goto("/");
  await page.locator('nav.tabs [data-view="films"]').click();
  await expectView(page, "films");

  const saveButton = page.locator("#view [data-save]").first();
  const filmId = await saveButton.getAttribute("data-save");
  await saveButton.click();
  await expect(page.locator(`#view [data-save="${filmId}"]`).first()).toContainText("Saved");
  await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem("hwmg.saved"))))
    .toContain(filmId);

  await page.reload();
  await expect(page.locator(`#view [data-save="${filmId}"]`).first()).toContainText("Saved");
  await page.locator(`#view [data-save="${filmId}"]`).first().click();
  await expect(page.locator(`#view [data-save="${filmId}"]`).first()).toHaveText("☆ Save");
  await expect(page.locator(`#view [data-save="${filmId}"]`).first()).not.toHaveClass(/(^|\s)on(\s|$)/);
  await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem("hwmg.saved"))))
    .not.toContain(filmId);
  await page.reload();
  await expect(page.locator(`#view [data-save="${filmId}"]`).first()).toHaveText("☆ Save");
  await expect(page.locator(`#view [data-save="${filmId}"]`).first()).not.toHaveClass(/(^|\s)on(\s|$)/);
});
