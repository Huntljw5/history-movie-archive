const { test, expect } = require("@playwright/test");

const origin = "http://127.0.0.1:4173";
const sentinel = "PRIVATE-SENTINEL-79";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    return url.origin === origin ? route.continue() : route.abort();
  });
  await page.addInitScript(() => localStorage.setItem("hwmg.saved", JSON.stringify(["P01"])));
});

for (const theme of ["light", "dark"]) {
  test(`syllabus dialog and backdrop are opaque in ${theme} theme`, async ({ page }) => {
    await page.goto("/");
    if (theme === "dark") await page.locator("#themeBtn").click();
    await page.getByRole("button", { name: "Study Syllabus" }).click();
    const dialog = page.locator("#wlSyllabusDlg");
    await expect(dialog).toBeVisible();
    const style = await dialog.evaluate(element => ({
      opacity: getComputedStyle(element).opacity,
      background: getComputedStyle(element).backgroundColor,
      backdrop: getComputedStyle(element, "::backdrop").backgroundColor,
    }));
    expect(style.opacity).toBe("1");
    expect(style.background).not.toBe("rgba(0, 0, 0, 0)");
    expect(style.backdrop).not.toBe("rgba(0, 0, 0, 0)");
  });
}

test("normal page print remains visible, targeted print isolates syllabus", async ({ page }) => {
  await page.goto("/");
  await page.emulateMedia({ media: "print" });
  await expect(page.locator("#wlTools")).toBeVisible();
  await expect(page.locator("header")).toBeVisible();
  await page.emulateMedia({ media: "screen" });
  await page.getByRole("button", { name: "Study Syllabus" }).click();
  await page.emulateMedia({ media: "print" });
  await expect(page.locator("#wlTools")).toBeHidden();
  await expect(page.locator("header")).toBeHidden();
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
  await expect(page.locator("#wlSyllabusDlg .wl-actions")).toBeHidden();
  await page.emulateMedia({ media: "screen" });
  await page.locator("#wlSyllabusDlg").getByRole("button", { name: "Close" }).click();
  await expect(page.locator("body")).not.toHaveClass(/wl-printing/);
});

test("keyboard focus returns to syllabus opener after Escape", async ({ page }) => {
  await page.goto("/");
  const opener = page.getByRole("button", { name: "Study Syllabus" });
  await opener.focus();
  await expect(opener).toBeFocused();
  const focusStyle = await opener.evaluate(element => ({
    visible: element.matches(":focus-visible"),
    style: getComputedStyle(element).outlineStyle,
    width: parseFloat(getComputedStyle(element).outlineWidth),
  }));
  expect(focusStyle.visible).toBe(true);
  expect(focusStyle.style).not.toBe("none");
  expect(focusStyle.width).toBeGreaterThan(0);
  await page.keyboard.press("Enter");
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
  await expect(page.locator("#wlSyllabusDlg button").first()).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(opener).toBeFocused();
  await expect(page.locator("body")).not.toHaveClass(/wl-printing/);
});

test("cancelled saved-list import preserves stored synthetic selection", async ({ page }) => {
  await page.goto("/#saved=P02");
  await expect(page.locator("#wlImportDlg")).toBeVisible();
  await page.locator("#wlImportDlg").getByRole("button", { name: /Cancel/ }).click();
  await expect(page.locator("#wlImportDlg")).toBeHidden();
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("hwmg.saved")))).toEqual(["P01"]);
  await expect(page.locator("body")).not.toHaveClass(/wl-printing/);
});

test("print state is inactive while syllabus is open outside printing", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Study Syllabus" }).click();
  await expect(page.locator("#wlSyllabusDlg")).toBeVisible();
  test.fail(true, "Pre-existing release blocker: opening syllabus activates print state before printing.");
  await expect(page.locator("body")).not.toHaveClass(/wl-printing/);
});

test("print state clears if opening the syllabus dialog throws", async ({ page }) => {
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
  test.fail(true, "Pre-existing release blocker: showModal error leaves print state active.");
  await expect(page.locator("body")).not.toHaveClass(/wl-printing/);
});

for (const [name, url] of [
  ["view fragment", "/#view=" + sentinel],
  ["polluted film fragment", "/#film=hw:synthetic:2046&saved=" + sentinel],
  ["view query", "/?view=" + sentinel],
]) {
  test(`analytics request must not contain synthetic private data: ${name}`, async ({ page }) => {
    const requests = [];
    await page.route("https://historymoviearchive.goatcounter.com/count**", route => {
      requests.push(route.request().url());
      return route.fulfill({ status: 204 });
    });
    await page.goto(url);
    await page.evaluate(() => {
      const count = document.querySelector("[data-goatcounter]").dataset.goatcounter;
      const path = window.goatcounter.path(location.pathname + location.search);
      return fetch(count + "?p=" + encodeURIComponent(path), { mode: "no-cors" });
    });
    expect(requests).toHaveLength(1);
    test.fail(true, "Pre-existing release blocker: analytics path propagates private data.");
    expect(decodeURIComponent(requests[0])).not.toContain(sentinel);
  });
}
