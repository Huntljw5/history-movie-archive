# ACCEPTANCE CRITERIA: WATCHLIST-SYLLABUS-EXPORTER-006

Companion to `COPILOT_SPEC_WATCHLIST_SYLLABUS.md`. Every criterion must pass, and the PR description must list the exact command and result for each. Draft PR against `dev/watchlist-syllabus-006` only. No merge, no deploy.

## 1. Scope and file ownership
1. `git diff --stat <base>...HEAD` (base = `82ebb41`, or the post-Round 1 SHA recorded at launch) shows changes **only** in: `assets/watchlist-tools-core.js`, `assets/watchlist-tools.js`, `assets/watchlist-tools.css`, `index.html`, `tests/playwright/watchlist-tools.spec.js`, `tests/watchlist_tools/**`, and optionally `docs/WATCHLIST_SYLLABUS_EXPORTER_006.md`.
2. The `index.html` diff contains only the marked `watchlist-tools` block immediately before `</body>` (3 asset tags plus the BEGIN/END comments), plus optionally the single `decodeURIComponent` try/catch change in `route()`. `git diff <base>...HEAD -- index.html` is pasted into the PR description.
3. Before/after SHA-256 hashes prove these are unchanged: `data.json`, `extended_archive.json`, `og-card.png`, `CNAME`, `.nojekyll`, `robots.txt`, `sitemap.xml`, `README.md`, `playwright.config.js`, `package.json`, `package-lock.json`, `requirements-dev.txt`, `tests/playwright/regression.spec.js`, `tests/*.py`, `tests/conftest.py`, `tools/**`, `research/**`, and every file in `posters/` (one combined hash of the sorted list is acceptable).
4. Nothing under `<head>` changes, and the GoatCounter scripts are unchanged.

## 2. Existing behavior is preserved
5. The existing Playwright suite still passes unchanged: `npx playwright test tests/playwright/regression.spec.js` gives **10/10** (desktop 1280x800 + mobile 390x844).
6. The existing pytest suites still pass: `python -m pytest -q` from the repo root. Report the count (it was 148 pytest + 33 subtests + the metadata check at the PR #9 closeout).
7. The existing hash routes `#film=<id>`, `#pair=<Pxx>` and `#view=<view>` behave as before, including reload and Back/Forward. Saving/unsaving and reload persistence of `hwmg.saved` are unchanged.
8. With no `#saved=` hash, the import prompt is not shown and `localStorage` is not written on page load.

## 3. Shareable Saved list
9. **Copy Share Link** copies `<origin><path>#saved=<ids>` with IDs in catalog order, deduplicated, and limited to allowlisted IDs. It works when the Saved list mixes paired films, pair IDs (`Pxx`) and Extended Archive IDs.
10. Opening a `#saved=` link shows the import prompt with correct counts by kind. **Merge** adds the shared valid IDs to the current list. **Replace** sets the list to exactly the shared valid IDs, after stating how many current items would be removed. **Cancel** or Esc changes nothing.
11. Nothing is written to `localStorage["hwmg.saved"]` until Merge or Replace is chosen. After import, visible Save buttons show the new state without a page reload. After any choice, the `#saved=` fragment is removed with `history.replaceState`.
12. Unknown, truncated (`hw:dunkirk:20`), malformed or invalid IDs are skipped and counted. They are never guessed, prefix-matched or auto-corrected. Duplicates collapse. Empty tokens are ignored.
13. When a shared list includes Extended Archive IDs, `extended_archive.json` is loaded before validation. If that fetch fails, the paired/pair IDs are still importable, and the unchecked `hw:` IDs are reported as unchecked, never imported.
14. Payloads over 16,000 fragment characters are rejected as a whole with a friendly message. Tokens beyond the 1,000-token cap are ignored and counted. Generated links longer than 2,000 characters show a truncation warning.
15. Stale or unknown IDs already in the user's Saved list are left out of generated links, the syllabus and exports, and the skipped count is shown.

## 4. Security
16. **XSS:** none of these payloads execute script, create elements, or appear as HTML, whether in the prompt, syllabus or exports: `#saved=<img src=x onerror=alert(1)>`, `#saved=hw:dunkirk:2017"><script>alert(1)</script>`, `#saved=%3Csvg%20onload%3Dalert(1)%3E`, `#saved=javascript:alert(1)`, `#saved=__proto__`, `#saved=constructor`, `#saved=%E0%A4%A` (malformed escape), `#saved=%`. No `pageerror`, no dialog from `alert`, and no injected nodes. Playwright must assert this.
17. A malformed percent-escape in any hash does not break the page. If the optional `route()` hardening was skipped, the PR must say so and show what happens.
18. URL-derived text is never assigned to `innerHTML`. Catalog text is escaped. The reviewer checks this by reading `assets/watchlist-tools.js`.
19. No requests go to any origin other than the page's own. The Playwright fixture that aborts cross-origin requests must stay in force. No new third-party script, CDN, font or dependency is added (`package.json` and lockfile unchanged).
20. The retired Amazon tag appears nowhere in the diff. Every Amazon link the feature renders ends with `?tag=YOURTAG-20`.

## 5. Study Syllabus and exports
21. **Study Syllabus** opens `#wlSyllabusDlg` with: double-feature groups (saved pair ID, or both films saved) showing film A "Watch first" and film B "Then watch"; singly saved paired films with "Pairs with: <counterpart> (<year>)"; and Extended Archive titles marked standalone with "Companion book not yet listed."
22. Each entry shows title, year, format, era, depicted period (BCE shown as "480 BCE", blank shown as "Undated"), historical event, accuracy tier, "What it gets right", "What it invents or changes", and `disputed_note` when present, all verbatim from the catalog. The companion book shows title, author, year, relation, ISBN-13 and the `?tag=YOURTAG-20` link when allowed.
23. Print: with the syllabus open, `page.emulateMedia({media: "print"})` shows only the syllabus content. The masthead, tabs, filters, toolbar, cards, footer and action buttons are hidden, and text is black on white. With the syllabus closed, print rendering of the normal views is unchanged from the base (compare screenshots).
24. **Download CSV** downloads `history-war-saved-list-YYYY-MM-DD.csv` with the 23 columns in the specified order, RFC 4180 quoting, CRLF endings and a UTF-8 BOM. A saved pair ID yields two rows. Playwright captures the download and checks the header and row count.
25. **CSV formula neutralization:** any field whose first character, or first non-whitespace character, is `=`, `+`, `-`, `@`, TAB, CR, LF or a full-width equivalent is prefixed with `'`. `depicted_period` for BCE titles is exported as display text ("480 BCE"), never as `-480`.
26. **Copy Markdown** puts the grouped Markdown list on the clipboard (tested with clipboard permissions granted), and the fallbacks work when the Clipboard API is unavailable. **Download Markdown** downloads the `.md` file. Markdown-significant characters in catalog text are escaped, including the quotes in *Betrayals: Fort William Henry and the "Massacre"* and commas in book titles.
27. With an empty Saved list, the toolbar buttons are disabled or explain that nothing is saved, and no empty or misleading file is produced without warning.

## 6. Accessibility and mobile for the new UI
28. The toolbar is a labelled region. All new controls are native `<button>` elements with visible text, reachable and operable by keyboard, with a visible focus indicator.
29. The import prompt and syllabus dialog have an accessible name (`aria-labelledby` or `aria-label`). Focus moves in when they open, stays inside while open (native `<dialog>.showModal()` is acceptable), Esc closes them, and focus returns to the invoking control. Status messages ("Link copied", "3 titles merged", skipped counts) are announced through an `aria-live="polite"` region.
30. At 390x844 there is no horizontal overflow. Measure against `document.documentElement.clientWidth` (390), not only `window.innerWidth`, because of known issue W1. The toolbar wraps cleanly, and the prompt and dialog fit the screen. Check light and dark themes.

## 7. Automated tests (required)
31. **pytest unit tests** in `tests/watchlist_tools/test_watchlist_core.py` run the pure functions in `assets/watchlist-tools-core.js` through Node (`node tests/watchlist_tools/run_core.js`), using synthetic fixtures plus read-only ID lists taken from the committed `data.json` / `extended_archive.json`. Cover at least:
    - parsing valid `#saved=` payloads with paired, pair and Extended Archive IDs;
    - whitespace, duplicates, empty tokens, trailing commas;
    - unknown and truncated IDs; invalid characters; percent-encoded tokens; malformed escapes;
    - prototype-key tokens (`__proto__`, `constructor`, `toString`); XSS payloads;
    - the length and token caps; non-`#saved=` hashes returning "not a share link";
    - share-link building: order, dedupe, stale-ID exclusion;
    - the syllabus model: pair grouping, counterpart labeling, Extended Archive "no book", BCE and undated formatting;
    - CSV: header order, quoting of commas/quotes/newlines, BOM, CRLF, and neutralization for each dangerous prefix, including leading whitespace before the prefix and full-width forms;
    - the Amazon-link rule (placeholder tag accepted, retired tag and other tags rejected);
    - Markdown escaping.
    Tests must not write to any repo file. The suite must exit non-zero on failure.
32. **Playwright** `tests/playwright/watchlist-tools.spec.js` runs in both existing projects (desktop + mobile) and covers: the toolbar appears; saving items then Copy Share Link; opening a shared link, then Merge, Replace and Cancel, each checked against `localStorage["hwmg.saved"]`; mixed paired + Extended Archive imports; unknown/truncated IDs skipped with a count; the XSS payloads in criterion 16; syllabus preview content and grouping; print emulation; CSV download (name, header, neutralization); Markdown copy/download; existing routes unaffected; no horizontal overflow at 390 px; no page or console errors.
33. The PR description lists: the base SHA; `git diff --stat`; the hash manifest; results for the existing Playwright 10/10 and full pytest; results for the new pytest and new Playwright tests; desktop and mobile screenshots of the toolbar, import prompt and syllabus preview, plus a print-emulation screenshot; and any deviations from this spec with reasons.

## 8. Definition of done
- All criteria above pass on the draft PR branch, verified independently by someone other than Copilot.
- No merge, deploy, `publish.sh` run or `main` push. Jeffery decides on merge and publish.
- Before any later publish, the owner ports the feature into `build_site.py`/`site/` and fixes `publish.sh` so it does not delete repo-only folders (`tests/`, `tools/`, `docs/`, `assets/`). See spec §1a.
