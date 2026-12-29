// PR #20 Round 6 referrer privacy tests (Copilot review on c8e4091; Dot bridge #177 issue 3):
// the GoatCounter referrer sanitizer (window.goatcounter.referrer) had no regression coverage.
// These tests observe the ACTUAL analytics request GoatCounter's count.js builds, not only the
// sanitizer's return value. count.js is served from a committed copy
// (fixtures/goatcounter-count.js, GoatCounter ISC license, fetched from https://gc.zgo.at/count.js)
// and the count endpoint is intercepted, so no live analytics traffic or writes occur.
//
// Intended sanitizer behaviour: same-origin referrers keep origin + pathname only; cross-origin
// referrers keep the origin only; query strings, fragments and credentials are never reported;
// non-HTTP(S) and unparsable referrers are reported as empty. Boundary: a marker placed in a
// SAME-ORIGIN pathname is intentionally retained (documented, not universal redaction).
const { test, expect } = require("@playwright/test");
const fs = require("fs");
const path = require("path");
const origin = "http://127.0.0.1:4173";
const countJs = fs.readFileSync(path.join(__dirname, "fixtures", "goatcounter-count.js"), "utf8");

async function analyticsHits(browser, { referer, url = "/", overrideReferrer } = {}) {
  const context = await browser.newContext();
  const hits = [];
  const external = [];
  await context.route("**/*", async route => {
    const u = new URL(route.request().url());
    if (u.origin === origin) return route.continue();
    external.push(route.request().url());
    if (u.hostname === "gc.zgo.at") return route.fulfill({ status: 200, contentType: "application/javascript", body: countJs });
    if (u.hostname === "historymoviearchive.goatcounter.com") {
      hits.push(route.request().url());
      return route.fulfill({ status: 200, contentType: "image/gif", body: "" });
    }
    return route.abort();
  });
  const page = await context.newPage();
  await page.goto(origin + url, referer ? { referer } : {});
  await page.waitForLoadState("load");
  await expect.poll(() => page.evaluate(() => typeof window.goatcounter.count === "function"), { timeout: 5000 }).toBe(true);
  if (overrideReferrer !== undefined) {
    await page.evaluate(r => { Object.defineProperty(document, "referrer", { configurable: true, get: () => r }); }, overrideReferrer);
  }
  const seen = await page.evaluate(() => document.referrer);
  // count.js does not count localhost unless allow_local is set; enable it for this synthetic count.
  await page.evaluate(() => { window.goatcounter.allow_local = true; window.goatcounter.count(); });
  await expect.poll(() => hits.length, { timeout: 5000 }).toBeGreaterThan(0);
  await page.waitForTimeout(200);
  await context.close();
  const parsed = hits.map(h => { const q = new URL(h).searchParams; return { p: q.get("p"), r: q.get("r"), q: q.get("q"), raw: h }; });
  return { seen, hits: parsed, external };
}

const PRIVATE = ["PRIVATEMARKER", "private=", "utm_source", "token="];
function expectNoPrivate(hit) {
  for (const m of PRIVATE) {
    expect(hit.r || "", "r contains " + m).not.toContain(m);
    expect(hit.q || "", "q contains " + m).not.toContain(m);
  }
}

test("R6-4a. same-origin referrer with private query and fragment: request r keeps origin + pathname only", async ({ browser }) => {
  const res = await analyticsHits(browser, { referer: origin + "/index.html?private=PRIVATEMARKER&utm_source=PRIVATEMARKER#saved=PRIVATEMARKER" });
  expect(res.seen).toContain("PRIVATEMARKER"); // the browser really supplied the private referrer
  expect(res.hits).toHaveLength(1);
  expect(res.hits[0].r).toBe(origin + "/index.html");
  expectNoPrivate(res.hits[0]);
});

test("R6-4b. cross-origin referrer with private query and fragment: request r keeps the origin only", async ({ browser }) => {
  const res = await analyticsHits(browser, { referer: "https://referrer.example/some/path?private=PRIVATEMARKER#token=PRIVATEMARKER" });
  expect(res.seen).toContain("PRIVATEMARKER");
  expect(res.hits[0].r).toBe("https://referrer.example");
  expectNoPrivate(res.hits[0]);
  expect(res.hits[0].r).not.toContain("/some/path");
});

test("R6-4c. referrer credentials are never reported (same-origin and cross-origin)", async ({ browser }) => {
  for (const ref of ["http://user:PRIVATEMARKER@127.0.0.1:4173/index.html?private=PRIVATEMARKER", "https://user:PRIVATEMARKER@referrer.example/p?x=PRIVATEMARKER"]) {
    const res = await analyticsHits(browser, { overrideReferrer: ref });
    expect(res.hits[0].raw).not.toContain("PRIVATEMARKER");
    expect(res.hits[0].r || "").not.toContain("@");
  }
});

test("R6-4d. malformed and non-HTTP referrers are reported as empty (no fallback to the raw referrer)", async ({ browser }) => {
  for (const ref of ["http://[malformed?private=PRIVATEMARKER", "::::PRIVATEMARKER", "javascript:PRIVATEMARKER", "data:text/html,PRIVATEMARKER", "file:///home/PRIVATEMARKER", "android-app://com.example/PRIVATEMARKER", "about:blank"]) {
    const res = await analyticsHits(browser, { overrideReferrer: ref });
    expect(res.hits[0].r, ref).toBe(null); // empty r is omitted from the request
    expect(res.hits[0].raw, ref).not.toContain("PRIVATEMARKER");
  }
});

test("R6-4e. boundary: a marker in a same-origin PATHNAME is retained by design; in a cross-origin pathname it is dropped", async ({ browser }) => {
  const same = await analyticsHits(browser, { overrideReferrer: origin + "/PRIVATEMARKER/page" });
  expect(same.hits[0].r).toBe(origin + "/PRIVATEMARKER/page");
  const cross = await analyticsHits(browser, { overrideReferrer: "https://referrer.example/PRIVATEMARKER/page" });
  expect(cross.hits[0].r).toBe("https://referrer.example");
});

test("R6-4f. request p and q carry no private query or shared-list values; noncanonical query loads no count.js", async ({ browser }) => {
  const canon = await analyticsHits(browser, { url: "/?view=films#saved=PRIVATEMARKER", referer: origin + "/?private=PRIVATEMARKER" });
  expect(canon.hits[0].p || "").not.toContain("PRIVATEMARKER");
  expect(canon.hits[0].q || "").not.toContain("PRIVATEMARKER");
  expect(canon.hits[0].r).toBe(origin + "/");

  const context = await browser.newContext();
  const external = [];
  await context.route("**/*", route => {
    const u = new URL(route.request().url());
    if (u.origin === origin) return route.continue();
    external.push(route.request().url());
    return route.abort();
  });
  const page = await context.newPage();
  await page.goto(origin + "/?private=PRIVATEMARKER", { referer: origin + "/?private=PRIVATEMARKER" });
  await page.waitForLoadState("load");
  await page.waitForTimeout(500);
  expect(external).toEqual([]);
  await context.close();
});

test("R6-4g. sanitizer return values for the same cases (direct unit checks)", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await page.goto("/");
  const f = r => page.evaluate(x => window.goatcounter.referrer(x), r);
  expect(await f(origin + "/a?private=PRIVATEMARKER#PRIVATEMARKER")).toBe(origin + "/a");
  expect(await f("https://referrer.example/a?private=PRIVATEMARKER#PRIVATEMARKER")).toBe("https://referrer.example");
  expect(await f("https://user:PRIVATEMARKER@referrer.example/a")).toBe("https://referrer.example");
  expect(await f("not a url PRIVATEMARKER")).toBe("");
  expect(await f("javascript:PRIVATEMARKER")).toBe("");
  expect(await f("")).toBe("");
  expect(await f(null)).toBe("");
});
