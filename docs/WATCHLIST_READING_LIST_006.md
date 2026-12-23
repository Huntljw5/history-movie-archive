# WATCHLIST-READING-LIST-006 — Watchlist & Reading List drawer with Markdown / CSV / print export (Build D)

- **Authorized by:** Jeffery (repo owner), Dec 23, 2026, 12:41 AM CT ("Do it"), approving the parallel Wave 2 launch of Genealogy B2 and History & War Build D after Dot's review.
- **Review basis:** Dot's Wave 2 design review `WAVE2-COPILOT-QUEUE-SPEC-001-REPLY` (bridge PR #54), section "D — watchlist/reading list export".
- **Base:** branch `dev/watchlist-reading-list-006`, cut from the current `main` at `4309ace24e07fa38ea1ca0a8c2acc3472f377644` ("Publish Round 1 + Round 4 ..."). Note: `main` moved from `82ebb41` to `4309ace` at 12:43 AM CT on Dec 23 when the Round 1 + Round 4 publish landed (Different Lenses UI, Extended Archive companion books, UX fixes). `82ebb41` is its parent. Build on `4309ace` so the feature works with the current page.
- **Open the Copilot PR as a DRAFT against `dev/watchlist-reading-list-006`.** Never target, push to, or merge into `main`. Nothing is published.

## Current state on `main` `4309ace` (inspected read-only before launch)

- `index.html` is a single self-contained page. `<head>` runs from line 3 to line 278 and contains, in order: charset/viewport/icon, `<title>`, meta description, canonical, Open Graph and Twitter tags, the JSON-LD `<script type="application/ld+json">` (lines 21–29), the inline `<style>` (lines 30–264), and the GoatCounter analytics scripts (lines 265–277).
- The bytes from the start of `index.html` up to (not including) `<style>` on line 30 are the SEO/OG/JSON-LD block. Their SHA-256 on `4309ace` is `4a98ad083bfb6f35527ccd8ddb366358a5e8c9297a4ed2e02453ab6a269d133a` (2,256 bytes). They are identical to `82ebb41`.
- The app script is the inline `<script>` in `<body>` starting at line 354. It holds the inline `const DATA = {...}` catalog (line 355) and all UI logic.
- Saved state: `const LS` (lines 360–363) wraps `localStorage` with try/catch. `const saved = new Set(LS.get("hwmg.saved", []))` (line 364) and `const watched = new Set(LS.get("hwmg.watched", []))` (line 365). `hwmg.saved` holds film IDs (`hw:...`), pair IDs (`P01`...) and Extended Archive film IDs, because paired films, pair cards and Extended Archive cards all use `data-save`. The "Saved" filter is `#fSaved`. The save toggle handler is at line 1169; the watched toggle is at line 1170.
- Extended Archive titles load late from `extended_archive.json` via `fetch` (`eaState` = `idle | loading | ready | error`, around lines 643–657).
- Companion books: every paired film has `book_title`, `book_author`, `book_year`, `book_isbn13`; 20 Extended Archive titles now have companion books. Some books are shared by two films (for example one ISBN, `9780143125785`, is attached to two films), which is why books must be keyed by the attached film ID, not ISBN.
- All catalog IDs (270 paired films + 135 pairs + 225 Extended Archive titles = 630) are unique across groups, but resolve IDs against the actual catalog groups rather than relying on prefixes alone.
- Baseline on `4309ace`: **164 pytest + 33 subtests** pass (the earlier 148 count was on `82ebb41`; `4309ace` added tests in `tests/test_validate_extended_archive.py`), **10/10 Playwright** pass (desktop + 390px mobile), and `python3 tools/metadata_check/check.py` reports PASS.

## Goal

Add a client-side **Watchlist & Reading List** drawer that shows the visitor's saved films/pairs/archive titles and saved companion books, with **Markdown**, **CSV** and **print** export plus clipboard copy. Everything stays in the browser.

## File boundary (resolved before dispatch, per Dot)

Owned files — only these may change or be added:
1. `index.html` — **only inside `<body>`**. You may add drawer/button markup, and you may add new feature CSS in a **new** `<style>` element and new feature JS in a **new** `<script>` element placed inside `<body>` (for example just before `</body>`), or append feature code to the existing body app script. Prefer additive changes to existing save/refresh logic only where needed to keep the drawer, cards and Saved filter in sync.
2. A new Playwright spec `tests/playwright/watchlist_reading_list.spec.js`.
3. This assignment doc (already committed; do not edit it).

**The entire existing `<head>` (lines 3–278 on `4309ace`, from `<head>` through `</head>`) must remain byte-for-byte unchanged**, including all SEO/OG/JSON-LD tags before `<style>`, the inline `<style>`, and the GoatCounter scripts. Do not add a `<link>` or `<script src>` anywhere. Do not create separate CSS/JS files.

Do **not** touch: the inline `const DATA` bytes, `data.json`, `extended_archive.json`, `posters/`, `og-card.png`, `sitemap.xml`, `robots.txt`, `CNAME`, `.nojekyll`, `README.md`, `research/`, `tests/playwright/regression.spec.js`, any existing pytest file, `tools/`, `playwright.config.js`, `package.json`, `package-lock.json`, `requirements-dev.txt`, `.gitignore`. No dependencies, no backend, no GitHub Actions workflows, no affiliate-link changes.

## Storage rules

- **Reuse the existing `hwmg.saved` key** and the existing Saved filter/behavior for films, pairs and archive titles. Do not rename, migrate or rewrite its format (a JSON array of ID strings).
- **Leave `hwmg.watched` untouched** (never read-modify-write it).
- Store saved companion books under a **separate `hwmg.savedBooks` key**, as a JSON array of **attached film IDs** (not ISBNs). A book-only save is independent of whether its film is saved. Two films sharing the same ISBN/book are distinct entries.
- **Never mutate storage during initialization or export.** Do not silently scrub stale or unknown IDs from storage; show them as unavailable instead.
- Guard against invalid JSON **and** valid JSON of the wrong shape (object, string, number, `null`, arrays containing non-string IDs), duplicate IDs, and stale/unknown IDs.
- Handle denied `localStorage` (throws on access) and quota errors gracefully: the page keeps working, and the drawer shows that saving is unavailable in this browser.
- Handle the unavailable or late-loading Extended Archive: if saved IDs cannot yet be resolved because `extended_archive.json` is still loading or failed, show a loading/unavailable state instead of implying the list or archive is empty.
- Removing an item from the drawer immediately syncs the drawer, the card buttons and the current Saved filter, and persists across reload.

## Drawer and export rules

- Provide an accessible entry point (a button with a count) that opens the drawer/dialog with a proper label (`role="dialog"` / `aria-modal` or native `<dialog>` with an accessible name), a focus trap, focus return to the opener on close, Escape to close, and full keyboard operation.
- Group the list (for example: saved pairs, saved paired films, saved Extended Archive titles, saved companion books) with **deterministic ordering** and a defined ID tiebreaker. Document the ordering.
- Show counts per group and in total.
- Each saved item has a Remove action; companion books get a save/remove control where books are shown (film modal and/or cards), without breaking existing layout.
- **Safe output:** use `textContent`/DOM APIs or context-appropriate escaping. HTML text escaping alone is not proof of attribute/URL safety. Escape Markdown delimiters and link syntax so catalog titles cannot break the Markdown format.
- **CSV:** RFC 4180 (CRLF line endings, quote fields containing quotes/commas/newlines, double embedded quotes). **Neutralize spreadsheet formula prefixes** `=`, `+`, `-`, `@`, including when they appear after leading spaces or control characters, and including leading tab, CR or LF.
- Downloads use a local `Blob` and revoke the object URL afterwards. Clipboard copy uses the Clipboard API with a fallback when it is denied or unavailable. The print view prints only the saved list with counts, with no controls or other page content (print CSS).
- Exports are read-only and **100% local**: zero analytics events, zero external CDNs, zero new network calls. Do not add export data to GoatCounter or any URL.
- Layout must work on desktop and at **390px** mobile width with no horizontal overflow.

## Acceptance criteria

1. `index.html` `<head>` is byte-for-byte unchanged versus `dev/watchlist-reading-list-006` (compare with `git diff` and SHA-256 of the head slice), and the pre-`<style>` SEO/OG/JSON-LD block still hashes to `4a98ad083bfb6f35527ccd8ddb366358a5e8c9297a4ed2e02453ab6a269d133a`.
2. Before/after SHA-256 hashes show `data.json`, `extended_archive.json`, `posters/`, `og-card.png`, `sitemap.xml`, `robots.txt`, `CNAME`, `.nojekyll`, `README.md` and the inline `const DATA` line unchanged. Record the manifest in the PR description.
3. New Playwright tests in `tests/playwright/watchlist_reading_list.spec.js`, run on **both desktop and 390px mobile** projects, cover:
   - save/unsave films (paired, pair and Extended Archive) and companion books, including book-only saves and two films sharing the same ISBN;
   - remove from each group, with drawer, card and current Saved filter staying in sync;
   - reload persistence for `hwmg.saved` and `hwmg.savedBooks`, and `hwmg.watched` unchanged;
   - preloaded valid storage, malformed JSON, wrong-shaped values, non-string IDs, duplicates and unknown/stale IDs (not scrubbed);
   - denied `localStorage`;
   - delayed or failed `extended_archive.json` showing loading/unavailable rather than empty;
   - Markdown export, downloaded CSV parsing/escaping including formula-prefix neutralization (`=`, `+`, `-`, `@`, after leading spaces/control chars, tab/CR/LF), the actual clipboard payload and clipboard-denial fallback, and the print-list DOM plus print CSS;
   - keyboard operation, dialog labeling, focus trap/return and Escape;
   - no storage mutation on initialization or export;
   - no horizontal overflow, no console/page errors, no new cross-origin requests and no export analytics.
4. All existing tests still pass: **164 pytest + 33 subtests**, the existing **10 Playwright** tests, and `python3 tools/metadata_check/check.py`. Keep the existing catalog exception from the prior closeout (the *Eyes on the Prize* poster row in the Extended Archive CSV validation context); do not falsely report a whole-catalog PASS if that exception still applies.
5. `git diff --stat dev/watchlist-reading-list-006...HEAD` shows changes only in `index.html` (body only) and the new Playwright spec. No `__pycache__` / `.pyc` committed.

## Definition of done

- All acceptance criteria pass, with exact commands and results listed in the PR description, the storage schema, grouping/ordering rules, export formats and the hash manifest.
- Draft PR against `dev/watchlist-reading-list-006`; no merge, no deploy.
