const { test, expect } = require("@playwright/test");
const fs = require("node:fs");

const appOrigin = "http://127.0.0.1:4173";
const archive = require("../../extended_archive.json");

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => {
    const origin = new URL(route.request().url()).origin;
    return origin === appOrigin ? route.continue() : route.abort();
  });
});

test("saves each catalog type and independent books, including shared ISBNs", async ({ page }) => {
  await page.goto("/");
  const ids = await page.evaluate(() => {
    const sharedISBN = new Map();
    for (const film of DATA.films) {
      if (!film.book_isbn13) continue;
      if (sharedISBN.has(film.book_isbn13)) return {
        film: film.film_id,
        book: DATA.films.find(item => item.film_id !== film.film_id && item.book_isbn13 === film.book_isbn13).film_id,
        isbn: film.book_isbn13,
        pair: DATA.pairs[0].pair_id
      };
      sharedISBN.set(film.book_isbn13, film.film_id);
    }
    throw new Error("No shared companion-book ISBN found");
  });

  await page.locator('nav.tabs [data-view="films"]').click();
  await page.locator(`[data-save="${ids.film}"]`).first().click();
  await page.locator('nav.tabs [data-view="pairs"]').click();
  await page.locator(`[data-save="${ids.pair}"]`).click();
  await page.locator('nav.tabs [data-view="extended"]').click();
  await expect(page.locator("#view > .eacard")).toHaveCount(225);
  const archiveId = archive.titles[0].film_id;
  await page.locator(`[data-save="${archiveId}"]`).click();
  await page.locator('nav.tabs [data-view="books"]').click();
  await page.locator(`[data-book-save="${ids.film}"]`).first().click();
  await page.locator(`[data-book-save="${ids.book}"]`).first().click();

  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("hwmg.saved"))))
    .toEqual(expect.arrayContaining([ids.film, ids.pair, archiveId]));
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("hwmg.savedBooks"))))
    .toEqual(expect.arrayContaining([ids.film, ids.book]));
  expect(await page.evaluate(id => saved.has(id), ids.film)).toBe(true);
  expect(await page.evaluate(id => saved.has(id), ids.book)).toBe(false);

  await page.locator("#watchlistOpen").click();
  await expect(page.getByRole("dialog", {name: "Watchlist & Reading List"})).toBeVisible();
  await expect(page.locator(".watchlist-group").filter({has: page.getByRole("heading", {name: "Saved pairs"})}))
    .toContainText(ids.pair);
  await expect(page.locator(".watchlist-group").filter({has: page.getByRole("heading", {name: "Saved Extended Archive titles"})}))
    .toContainText(archive.titles[0].title);
  await expect(page.locator(".watchlist-group").filter({has: page.getByRole("heading", {name: "Saved companion books"})}))
    .toContainText(ids.isbn);
  await expect(page.locator("#watchlistCount")).toHaveText("5");
});

test("removes from every group and immediately syncs the Saved filter", async ({ page }) => {
  const pairedFilm = "hw:dunkirk:2017";
  const pairId = "P01";
  const archiveId = archive.titles[0].film_id;
  const bookFilm = "hw:oppenheimer:2023";
  await page.addInitScript(({ pairedFilm, pairId, archiveId, bookFilm }) => {
    localStorage.setItem("hwmg.saved", JSON.stringify([pairedFilm, pairId, archiveId]));
    localStorage.setItem("hwmg.savedBooks", JSON.stringify([bookFilm]));
  }, {pairedFilm, pairId, archiveId, bookFilm});
  await page.goto("/");
  await page.locator('nav.tabs [data-view="films"]').click();
  await page.locator("#fSaved").check();
  await expect(page.locator(`#view [data-save="${pairedFilm}"]`)).toBeVisible();
  await page.locator("#watchlistOpen").click();
  for (const [type, id] of [["saved", pairedFilm], ["saved", pairId], ["saved", archiveId], ["book", bookFilm]]) {
    await page.locator(`[data-watchlist-remove="${type}"][data-item-id="${id}"]`).click();
  }
  await expect(page.locator("#watchlistCount")).toHaveText("0");
  await expect(page.locator("#view [data-save]")).toHaveCount(0);
  await expect(page.locator("#fSaved")).toBeChecked();
  await expect(page.locator("#view .empty")).toContainText("No films match");
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("hwmg.saved")))).toEqual([]);
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("hwmg.savedBooks")))).toEqual([]);
});

test("persists both save keys after reload without changing watched state", async ({ page }) => {
  await page.goto("/");
  const id = await page.evaluate(() => DATA.films[0].film_id);
  const bookId = await page.evaluate(() => DATA.films.find(film => film.book_title).film_id);
  await page.evaluate(() => localStorage.setItem("hwmg.watched", '["keep-this-value"]'));
  await page.locator('nav.tabs [data-view="films"]').click();
  await page.locator(`[data-save="${id}"]`).first().click();
  await page.locator('nav.tabs [data-view="books"]').click();
  await page.locator(`[data-book-save="${bookId}"]`).first().click();
  const watchedBefore = await page.evaluate(() => localStorage.getItem("hwmg.watched"));
  await page.reload();
  await expect(page.locator('nav.tabs [data-view="films"]')).toBeVisible();
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("hwmg.saved")))).toContain(id);
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("hwmg.savedBooks")))).toContain(bookId);
  expect(await page.evaluate(() => localStorage.getItem("hwmg.watched"))).toBe(watchedBefore);
});

test("preserves malformed, wrong-shaped, duplicate, non-string, and stale storage on initialization", async ({ page }) => {
  const cases = [
    {saved: "{", books: "null"},
    {saved: '"not-an-array"', books: '{"id":"value"}'},
    {saved: "17", books: "false"},
    {saved: '["keep", 7, null, "keep", "stale-id"]', books: '["book-id", {}, "book-id"]'}
  ];
  await page.goto("/");
  for (const values of cases) {
    const beforeReload = await page.evaluate(values => {
      localStorage.setItem("hwmg.saved", values.saved);
      localStorage.setItem("hwmg.savedBooks", values.books);
      return Object.keys(localStorage).sort().map(key => [key, localStorage.getItem(key)]);
    }, values);
    await page.reload();
    await page.locator("#watchlistOpen").click();
    await expect(page.locator("#watchlistDialog")).toBeVisible();
    expect(await page.evaluate(() => Object.keys(localStorage).sort().map(key => [key, localStorage.getItem(key)]))).toEqual(beforeReload);
    expect(await page.evaluate(() => localStorage.getItem("hwmg.saved"))).toBe(values.saved);
    expect(await page.evaluate(() => localStorage.getItem("hwmg.savedBooks"))).toBe(values.books);
    if (values.saved.includes("stale-id")) {
      await expect(page.locator("#watchlistDialog")).toContainText("stale-id");
    }
    await page.locator("[data-watchlist-close]").click();
  }
});

test("denied localStorage keeps the page usable and explains saving is unavailable", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(window, "localStorage", {configurable: true, get() { throw new Error("denied"); }});
  });
  await page.goto("/");
  await page.locator("#watchlistOpen").click();
  await expect(page.locator("#watchlistStatus")).toContainText("Saving is unavailable");
  await page.locator("[data-watchlist-close]").click();
  await page.locator('nav.tabs [data-view="films"]').click();
  await page.locator("#view [data-save]").first().click();
  await page.locator("#watchlistOpen").click();
  await expect(page.locator("#watchlistDialog")).toBeVisible();
});

test("quota failures keep in-memory saves usable and report unavailable persistence", async ({ page }) => {
  await page.addInitScript(() => {
    const originalSet = Storage.prototype.setItem;
    Storage.prototype.setItem = function(key, value) {
      if (key === "hwmg.saved" || key === "hwmg.savedBooks") throw new DOMException("quota", "QuotaExceededError");
      return originalSet.call(this, key, value);
    };
  });
  await page.goto("/");
  await page.locator('nav.tabs [data-view="films"]').click();
  const button = page.locator("#view [data-save]").first();
  const id = await button.getAttribute("data-save");
  await button.click();
  await page.locator("#watchlistOpen").click();
  await expect(page.locator("#watchlistStatus")).toContainText("Saving is unavailable");
  await expect(page.locator("#watchlistDialog")).toContainText(id);
});

test("shows loading and unavailable archive IDs instead of treating them as an empty list", async ({ page }) => {
  const archiveId = archive.titles[0].film_id;
  await page.addInitScript(archiveId => {
    localStorage.setItem("hwmg.saved", JSON.stringify([archiveId]));
  }, archiveId);
  let releaseArchive;
  await page.route("**/extended_archive.json", async route => {
    await new Promise(resolve => { releaseArchive = resolve; });
    await route.continue();
  });
  await page.goto("/");
  await page.locator("#watchlistOpen").click();
  await expect(page.locator("#watchlistDialog")).toContainText("Archive titles are loading");
  await expect(page.locator("#watchlistDialog")).toContainText(archiveId);
  releaseArchive();
  await expect(page.locator("#watchlistDialog")).toContainText(archive.titles[0].title);

  await page.reload();
  await page.route("**/extended_archive.json", route => route.abort());
  await page.locator("#watchlistOpen").click();
  await expect(page.locator("#watchlistStatus")).toContainText("Extended Archive is unavailable");
  await expect(page.locator("#watchlistDialog")).toContainText(archiveId);
});

test("exports escaped Markdown and RFC 4180 CSV with formula-prefix neutralization", async ({ page }) => {
  const formulaTitles = ["=SUM(1,1)", "  +danger", "\t-danger", "\r@danger", "\n=bad", 'A, "quoted"\r\n[line](target)*_ <tag>'];
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {configurable: true, value: {
      writeText: async text => { window.__clipboardPayload = text; }
    }});
  });
  await page.goto("/");
  await page.evaluate(formulaTitles => {
    for (let index = 0; index < formulaTitles.length; index++) {
      DATA.films[index].title = formulaTitles[index];
      saved.add(DATA.films[index].film_id);
    }
  }, formulaTitles);
  await page.evaluate(() => {
    window.__createdUrls = [];
    window.__revokedUrls = [];
    const createObjectURL = URL.createObjectURL.bind(URL);
    const revokeObjectURL = URL.revokeObjectURL.bind(URL);
    URL.createObjectURL = blob => {
      const url = createObjectURL(blob);
      window.__createdUrls.push(url);
      return url;
    };
    URL.revokeObjectURL = url => {
      window.__revokedUrls.push(url);
      revokeObjectURL(url);
    };
  });
  const before = await page.evaluate(() => Object.keys(localStorage).sort().map(key => [key, localStorage.getItem(key)]));
  await page.locator("#watchlistOpen").click();
  await page.locator('[data-watchlist-export="markdown"]').click();
  await expect.poll(() => page.evaluate(() => window.__clipboardPayload)).toContain("\\[");
  await expect.poll(() => page.evaluate(() => window.__clipboardPayload)).toContain("\\<tag\\>");
  await expect.poll(() => page.evaluate(() => window.__clipboardPayload)).toContain("\\[line\\]");
  expect(await page.evaluate(() => Object.keys(localStorage).sort().map(key => [key, localStorage.getItem(key)]))).toEqual(before);

  const markdownDownloadPromise = page.waitForEvent("download");
  await page.locator('[data-watchlist-download="markdown"]').click();
  const markdownDownload = await markdownDownloadPromise;
  const markdownFile = fs.readFileSync(await markdownDownload.path(), "utf8");
  expect(markdownFile).toContain("\\[line\\]\\(target\\)\\*\\_ \\<tag\\>");

  const downloadPromise = page.waitForEvent("download");
  await page.locator('[data-watchlist-download="csv"]').click();
  const download = await downloadPromise;
  const csv = fs.readFileSync(await download.path(), "utf8");
  expect(csv).toContain("\r\n");
  const rows = parseCSV(csv);
  expect(rows[0]).toEqual(["Group", "Title", "Author or details", "ID"]);
  for (const title of formulaTitles.slice(0, 5)) {
    expect(rows.some(row => row[1] === "'" + title)).toBe(true);
  }
  expect(rows.some(row => row[1] === formulaTitles[5])).toBe(true);
  await expect.poll(() => page.evaluate(() => window.__revokedUrls.length)).toBe(2);
  expect(await page.evaluate(() => window.__createdUrls)).toEqual(await page.evaluate(() => window.__revokedUrls));
  expect(await page.evaluate(() => Object.keys(localStorage).sort().map(key => [key, localStorage.getItem(key)]))).toEqual(before);
});

test("clipboard denial falls back, print contains only saved-list DOM, and keyboard controls the dialog", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {configurable: true, value: {writeText: async () => { throw new Error("denied"); }}});
    HTMLTextAreaElement.prototype.select = function(){ window.__fallbackPayload = this.value; };
    document.execCommand = () => true;
    window.print = () => { window.__printCalled = true; };
  });
  await page.goto("/");
  const title = await page.evaluate(() => DATA.films[0].title);
  await page.evaluate(() => saved.add(DATA.films[0].film_id));
  await page.locator("#watchlistOpen").focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", {name: "Watchlist & Reading List"});
  await expect(dialog).toBeVisible();
  await expect(dialog.locator("[data-watchlist-close]")).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(dialog.locator("[data-watchlist-remove]").last()).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(dialog.locator("[data-watchlist-close]")).toBeFocused();

  await dialog.locator('[data-watchlist-export="markdown"]').click();
  await expect.poll(() => page.evaluate(() => window.__fallbackPayload)).toContain(title);
  await expect(page.locator("#watchlistStatus")).toContainText("fallback");
  await dialog.locator("[data-watchlist-print]").click();
  expect(await page.evaluate(() => window.__printCalled)).toBe(true);
  await expect(page.locator("#printWatchlist")).toContainText(title);
  await page.emulateMedia({media: "print"});
  await expect.poll(() => page.locator("#printWatchlist").evaluate(node => getComputedStyle(node).display)).toBe("block");
  const hidden = await page.locator("body > *:not(#printWatchlist)").evaluateAll(nodes =>
    nodes.every(node => getComputedStyle(node).display === "none")
  );
  expect(hidden).toBe(true);
  await page.emulateMedia({media: "screen"});
  await page.keyboard.press("Escape");
  await expect(dialog).not.toBeVisible();
  await expect(page.locator("#watchlistOpen")).toBeFocused();
});

test("exports make no new requests, emit no page errors, and fit the viewport", async ({ page }) => {
  const requests = [];
  const errors = [];
  page.on("request", request => requests.push(request.url()));
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => {
    if (message.type() === "error" && !message.text().startsWith("Failed to load resource:")) errors.push(message.text());
  });
  await page.goto("/");
  await page.waitForTimeout(100);
  await page.locator("#watchlistOpen").click();
  const before = requests.length;
  await page.locator('[data-watchlist-download="markdown"]').click();
  await page.locator('[data-watchlist-download="csv"]').click();
  await page.locator('[data-watchlist-export="markdown"]').click();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(requests.slice(before)).toEqual([]);
  expect(errors).toEqual([]);
});

function parseCSV(text) {
  const rows = [];
  let row = [], field = "", quoted = false;
  for (let index = 0; index < text.length; index++) {
    const char = text[index];
    if (quoted) {
      if (char === '"' && text[index + 1] === '"') { field += '"'; index++; }
      else if (char === '"') quoted = false;
      else field += char;
    } else if (char === '"' && field === "") quoted = true;
    else if (char === ",") { row.push(field); field = ""; }
    else if (char === "\r" && text[index + 1] === "\n") { row.push(field); rows.push(row); row = []; field = ""; index++; }
    else field += char;
  }
  if (field || row.length) { row.push(field); rows.push(row); }
  return rows;
}
