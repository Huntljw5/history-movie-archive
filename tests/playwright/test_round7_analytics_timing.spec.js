// PR #20 Round 7 analytics timing checks (Copilot r5092083547; Jeff approved one small fix on
// Dec 29, 2026). GoatCounter's count.js is async and counts as soon as it runs and <body> exists.
// When it was injected from <head>, it could run before the embedded DATA catalog (declared later
// in <body>) was initialized, so valid #film= / #pair= routes failed the catalog check and the
// initial visit was recorded as the bare pathname.
//
// These tests serve the committed copy of count.js (fixtures/goatcounter-count.js) and intercept
// the count endpoint, so no live analytics traffic or writes occur. count.js does not count
// 127.0.0.1 unless allow_local is set; the tests enable it before count.js runs, so the AUTOMATIC
// initial count is observed (no manual goatcounter.count() call).
//
// early: a parser-blocking script (/slow-block.js, delayed 1.5 s) is inserted before the DATA
//        script, and count.js is served immediately, so count.js loads and runs after <body>
//        exists but before DATA is initialized.
// late:  count.js is delayed 2.5 s, so it runs after the load event.
const { test, expect } = require("@playwright/test");
const fs = require("fs");
const path = require("path");
const origin = "http://127.0.0.1:4173";
test.describe.configure({ timeout: 150000 });
const countJs = fs.readFileSync(path.join(__dirname, "fixtures", "goatcounter-count.js"), "utf8");

async function run(browser, { url, mode }) {
  const context = await browser.newContext();
  const hits = [];
  const countJsRequests = [];
  await context.addInitScript(() => {
    let gc = window.goatcounter;
    Object.defineProperty(window, "goatcounter", {
      configurable: true,
      get() { return gc; },
      set(v) { gc = v; if (v && typeof v === "object") v.allow_local = true; },
    });
    if (gc && typeof gc === "object") gc.allow_local = true;
  });
  await context.route("**/*", async route => {
    const req = route.request();
    const u = new URL(req.url());
    if (u.hostname === "gc.zgo.at") {
      countJsRequests.push(req.url());
      if (mode === "late") await new Promise(r => setTimeout(r, 2500));
      return route.fulfill({ status: 200, contentType: "application/javascript", body: countJs });
    }
    if (u.hostname === "historymoviearchive.goatcounter.com") {
      hits.push(req.url());
      return route.fulfill({ status: 200, contentType: "image/gif", body: "" });
    }
    if (u.origin !== origin) return route.abort();
    if (u.pathname === "/slow-block.js") {
      await new Promise(r => setTimeout(r, 1500));
      return route.fulfill({ status: 200, contentType: "application/javascript", body: "" });
    }
    if (mode === "early" && req.resourceType() === "document" && (u.pathname === "/" || u.pathname === "/index.html")) {
      const res = await route.fetch();
      const html = await res.text();
      const marker = "<dialog id=\"dlg\"";
      if (!html.includes(marker)) throw new Error("DATA insertion marker not found");
      return route.fulfill({ response: res, body: html.replace(marker, "<script src=\"/slow-block.js\"><\/script>\n" + marker) });
    }
    return route.continue();
  });
  const page = await context.newPage();
  await page.goto(origin + url);
  await page.waitForLoadState("load");
  await page.waitForTimeout(mode === "late" ? 4000 : 1500);
  const state = await page.evaluate(() => ({
    scripts: document.querySelectorAll('script[src*="count.js"], script[data-goatcounter]').length,
    search: location.search, hash: location.hash,
    dataReady: typeof DATA !== "undefined" && !!DATA,
  }));
  // Hash navigation after load must not add a second automatic count.
  await page.evaluate(() => { location.hash = "#view=books"; });
  await page.waitForTimeout(500);
  await context.close();
  const parsed = hits.map(x => { const q = new URL(x).searchParams; return { p: q.get("p"), r: q.get("r"), q: q.get("q") }; });
  return { hits: parsed, countJsRequests, state };
}

const routes = [
  ["film", "/#film=hw:dunkirk:2017", "/#film=hw:dunkirk:2017"],
  ["pair", "/#pair=P01", "/#pair=P01"],
  ["pair P107", "/#pair=P107", "/#pair=P107"],
];
for (const mode of ["early", "late"]) {
  for (const [name, url, want] of routes) {
    test("R7-2 " + mode + " " + name + ": automatic initial count records " + want + " exactly once", async ({ browser }) => {
      const res = await run(browser, { url, mode });
      expect(res.state.dataReady).toBe(true);
      expect(res.countJsRequests).toHaveLength(1);
      expect(res.hits, JSON.stringify(res.hits)).toHaveLength(1);
      expect(res.hits[0].p).toBe(want);
    });
  }
  test("R7-2 " + mode + " unknown routes still fall back safely to the bare pathname, exactly once", async ({ browser }) => {
    for (const url of ["/#pair=P00", "/#pair=P136", "/#film=hw:not-a-film:1900", "/#film=hw:dunkirk:2017&x=PRIVATEMARKER", "/#saved=PRIVATEMARKER", "/#view=unknown"]) {
      const res = await run(browser, { url, mode });
      expect(res.hits, url + " " + JSON.stringify(res.hits)).toHaveLength(1);
      expect(res.hits[0].p, url).toBe("/");
      expect(JSON.stringify(res.hits[0]), url).not.toContain("PRIVATEMARKER");
    }
  });
  test("R7-2 " + mode + " view routes keep their path; noncanonical query still suppresses analytics entirely", async ({ browser }) => {
    const v = await run(browser, { url: "/#view=books", mode });
    expect(v.hits).toHaveLength(1);
    expect(v.hits[0].p).toBe("/#view=books");
    const q = await run(browser, { url: "/?view=films", mode });
    expect(q.hits).toHaveLength(1);
    expect(q.hits[0].p).toBe("/?view=films");
    for (const url of ["/?utm_source=PRIVATEMARKER#pair=P01", "/?private=PRIVATEMARKER#film=hw:dunkirk:2017"]) {
      const res = await run(browser, { url, mode });
      expect(res.countJsRequests, url).toHaveLength(0);
      expect(res.state.scripts, url).toBe(0);
      expect(res.hits, url).toHaveLength(0);
      expect(res.state.search, url).toBe(new URL(url, origin).search); // URL never rewritten
    }
  });
}
