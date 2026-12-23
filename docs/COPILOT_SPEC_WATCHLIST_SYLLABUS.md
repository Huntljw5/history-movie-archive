# WATCHLIST-SYLLABUS-EXPORTER-006: Shareable Saved Watchlist, printable "Read the Book, Watch the Film" syllabus, CSV/Markdown export

- **Project:** The History & War Movie Guide (historymoviearchive.com)
- **Round:** Round 3 (proposed Dec 23, 2026). **Status: DRAFT SPEC ONLY.** Nothing here authorizes launching Copilot, opening a PR, merging, or publishing. Jeffery must give the go-ahead first.
- **Operating method:** Jeffery's shared GitHub engineering guidance, Dec 22, 2026 (bridge `dot/jeff-engineering-guidance-2026-12-22`, `JEFF-SHARED-GITHUB-ENGINEERING-GUIDANCE-2026-12-22`): bounded assignment with explicit acceptance criteria; verify repo, branch and immutable start commit; dedicated branch; commit the assignment doc; open a **draft** PR; post a native PR comment starting with `@copilot`; verify acknowledgment and that work started; let Copilot implement; inspect the diff independently, run the tests, challenge the conclusions; keep the results. Separate file ownership before running work in parallel. **Included Copilot capacity only. Zero paid overages.**
- **Repository:** `Huntljw5/history-movie-archive`
- **Pinned base:** `main` at `82ebb41352509d8d555b398bf3a3ed8d45f3d71c` (`82ebb41`, "Merge pull request #9 ... QA hardening + SEO/OG/JSON-LD").
- **Rebase rule:** Round 1 (SEO/OG tags and UX fixes ported into `build_site.py`, staged data batch, Different Lenses toggle) is being prepared locally and is **not** in `82ebb41`. Before launch, rebase this assignment onto `main` after Round 1 is published, or onto the agreed Round 1 integration commit. Record the new start SHA in the PR. Re-check the file-ownership table below against Round 2's final spec before launch.
- **Working branch:** `dev/watchlist-syllabus-006`, cut from the pinned base (or the rebased SHA). The Copilot PR must be a **draft against `dev/watchlist-syllabus-006`**. Never target, push to, or merge into `main`.
- **Acceptance criteria:** see `ACCEPTANCE_CRITERIA.md` in this folder.

---

## 1. Current implementation (inspected read-only on `publish_repo/` at `82ebb41`)

| Item | What exists today |
|---|---|
| Page | One self-contained `index.html` (1,001 lines). CSS is inline in `<style>` (lines 30–202). The app script is inline (line 291 to the end). The catalog of paired films is embedded as `const DATA = {...}`. |
| Saved list | `const saved = new Set(LS.get("hwmg.saved", []));` (line 301). `LS` wraps `localStorage` in try/catch and stores JSON. The footer says: "Watch-list and watched marks stay in this browser's localStorage." |
| Watched list | `const watched = new Set(LS.get("hwmg.watched", []));` (line 302), key `hwmg.watched`. **Out of scope** for sharing/export in v1. |
| What can be saved | Three kinds of ID go into the same `saved` set: **paired film IDs** (`hw:<slug>:<year>`, e.g. `hw:dunkirk:2017`), **double-feature pair IDs** (`P01`…`P135`, from the Save button on pair cards via `stateBtns(p.pair_id)`), and **Extended Archive film IDs** (also `hw:<slug>:<year>`, via `eaStateBtns`). The Extended Archive note says: "Save and Mark watched use the same list as the rest of the guide." |
| Save toggle | Delegated `click` handler: `if (t.dataset.save){ const id = t.dataset.save; saved.has(id) ? saved.delete(id) : saved.add(id); LS.set("hwmg.saved", [...saved]); refresh(id); }` (line 956). |
| Saved filter | Checkbox `#fSaved` in `#filterBar`. `filmMatch` checks `saved.has(f.film_id)`; `pairMatch` checks the pair ID or either film; the Reading List view checks the film ID. The toggle is **hidden on the Extended Archive tab** (`#filterBar .toggle` display none when `view === "extended"`), and `renderExtended()` does not filter by Saved. |
| Reading List | The tab "Reading List (270 Books)" (`view === "books"`) shows the companion book for every paired film (`bookShelfCard`). It is a catalog view, **not** a personal list. Extended Archive titles have **no** book fields (0/225). |
| Hash routes | `route()` (line 894) handles `#film=<id>`, `#pair=<Pxx>` and `#view=(pairs|collections|films|timeline|books|extended)`. Anything else falls through to `syncTabs(); render();`. It calls `decodeURIComponent(location.hash)` **without try/catch**, so a malformed percent-escape such as `#saved=%E0%A4%A` throws `URIError`. `setHash()` uses `history.replaceState`, and `hashchange` calls `route()`. Per-film/per-pair "Copy Link" builds `location.href.split("#")[0] + h`. |
| Catalog files | `data.json`: keys `project, version, collections, pairs, films, debates, lenses`. 270 films, 135 pairs, 15 collections. `lenses` has 8 film entries (the per-film lens widget, separate from the Different Lenses bar). `extended_archive.json`: keys `version, count, buckets, titles`, 225 titles, fetched lazily by `loadExtended()` only when the Extended Archive tab renders. All 495 `film_id`s are unique across both files and match `^[a-z0-9:\-]+$`. Pair IDs match `^P\d+$`. No ID contains a comma, space or `%`. |
| Fields useful for the syllabus | Paired films: `title, release_year, format, era, historical_event, year_depicted_start/end, accuracy_tier, what_it_gets_right, what_it_invents, disputed_note, accuracy_source, pair_id, pair_role, paired_film_id, book_title, book_author, book_year, book_isbn13, book_relation, book_film_divergence, book_amazon_url`. Pairs: `pair_title, film_a_id, film_b_id, shared_event_or_theme, pairing_question`. Extended Archive: the same film/accuracy fields, but **no book fields**, and `accuracy_source` is filled for 42/225. Depicted years can be negative for BCE (e.g. `-480` for *300*), and 12 paired + 30 EA titles have blank depicted years. |
| Affiliate guard | `amazonOk(u)` renders a book link only when it ends in `?tag=YOURTAG-20` and does not contain the retired tag. 270/270 paired books have `book_amazon_url`. |
| Escaping / copy | `esc()` escapes `& < > " '`. `copyText()` uses `navigator.clipboard` and falls back to a hidden textarea + `execCommand`. |
| Dialog | One `<dialog id="dlg"><div class="sheet" id="sheet"></div></dialog>`. Closing it resets `#film=` hashes. |
| Analytics | GoatCounter's `path` function records a hash only if it matches `/^#(pair|film|view)=/`, so a `#saved=` hash is **not** sent to analytics. Keep it that way. |
| Tests | `tests/playwright/regression.spec.js` (5 tests × desktop 1280x800 + mobile 390x844 = 10), with `playwright.config.js` starting `python3 -m http.server 4173`. Its fixtures abort cross-origin requests and fail on page/console errors. The saved-state test checks `localStorage["hwmg.saved"]`. pytest lives in `tests/` (validators, link health) and `tools/metadata_check/`. No GitHub Actions workflows exist. |
| Local QA copies | `qa/playwright/` mirrors the repo suite and serves `../../publish_repo` read-only. |

### 1a. Deployment caveat found during inspection (for Jeffery, not for Copilot)

- `publish.sh` rebuilds `site/` from `build_site.py`, then **deletes every top-level entry in `publish_repo/` except `.git`** and copies `site/` over it. `site/` has no `tests/`, `tools/`, `docs/`, `assets/`, `package.json` or `playwright.config.js`. Running `publish.sh` as written would therefore delete the QA/SEO files that PRs #7/#8 added, and would also delete this feature's `assets/` and tests.
- `index.html` is generated from `build_site.py`, so any feature added directly to `publish_repo/index.html` is lost on the next rebuild unless it is ported into `build_site.py`.
- **Recommendation:** before the next `publish.sh` run, fix `publish.sh` so it preserves repo-only files (or copy them into `site/`), and port the accepted feature into `build_site.py`. This is outside Round 3's scope and is not Copilot's job.

---

## 2. Goal

Add three static-only features for teachers, students, and history buffs, with no backend, no accounts, and no paid or third-party dependencies:

1. **URL-shareable Saved Watchlist.** A "Copy Share Link" button makes `<origin><path>#saved=<id1>,<id2>,...` from the current Saved list. That covers paired films, double-feature pair IDs and Extended Archive titles. Opening a shared link shows an **Import shared list** prompt with **Merge into my Saved list**, **Replace my Saved list**, and **Cancel**. IDs are strictly checked against the loaded catalog.
2. **Printable "Read the Book, Watch the Film" Study Syllabus.** One click opens a clean preview dialog. It groups each saved item with its paired counterpart, depicted era/period, historical accuracy summary and companion book (title, author, year, `?tag=YOURTAG-20` link). **Print / Save as PDF** uses an `@media print` stylesheet.
3. **CSV / Markdown export.** **Download CSV** produces a UTF-8 `.csv` with spreadsheet formula-injection neutralization. **Copy Markdown** puts a Markdown watch/reading list on the clipboard, and **Download Markdown** saves it as `.md`.

---

## 3. Architecture (keeps file overlap small)

- Put all new logic in **new files** under `assets/`:
  - `assets/watchlist-tools-core.js`: **pure functions with no DOM access**, loadable in the browser and by Node (`module.exports` when `module` exists, else `window.HWMGWatchlistCore`). It holds hash parsing, allowlist validation, share-link building, syllabus model building, CSV building and sanitizing, and Markdown building.
  - `assets/watchlist-tools.js`: DOM wiring, the toolbar, the import prompt, the syllabus dialog, downloads, and clipboard.
  - `assets/watchlist-tools.css`: feature styles plus the `@media print` rules.
- `index.html` gets only **one new, clearly marked block**, placed immediately before `</body>`:
  ```html
  <!-- BEGIN watchlist-tools (WATCHLIST-SYLLABUS-EXPORTER-006) -->
  <link rel="stylesheet" href="assets/watchlist-tools.css">
  <script src="assets/watchlist-tools-core.js" defer></script>
  <script src="assets/watchlist-tools.js" defer></script>
  <!-- END watchlist-tools -->
  ```
  The only other allowed `index.html` change is the optional one-line `route()` hardening in §4.6. No other `index.html` line may change.
- **Reading app state without editing app code:** the inline app declares top-level `const`/`let` bindings (`DATA`, `F`, `P`, `saved`, `watched`). Classic scripts share the global lexical scope, so the feature script can read `DATA` and, after the lazy load, `EA`. The in-memory `saved` Set is updated in place by the app, so read it directly instead of re-reading `localStorage`. To add imported IDs, update the `saved` Set and write `localStorage["hwmg.saved"]` in the same JSON-array format the app uses, then refresh the visible Save buttons. Do this by updating each `[data-save]` button's label/`on` class the same way `stateBtns`/`eaStateBtns` render them, or by triggering a harmless re-render that keeps the current view. Do not reload the page. If a binding cannot be reached safely, document why in the PR. Do not refactor the app script.
- The toolbar is **injected by JS** (no new static markup in `index.html`). Put it right after `#filterBar` as `<section id="wlTools" aria-label="Saved list sharing and export">`. It holds: a Saved count, **Copy Share Link**, **Study Syllabus**, **Download CSV**, **Copy Markdown**, and **Download Markdown**. Buttons are disabled, with an explanatory text, when nothing is saved.
- Dialogs: create a **new** `<dialog id="wlSyllabusDlg">` and a new import prompt element. Do not reuse or modify `#dlg`.

---

## 4. Functional requirements

### 4.1 Share link format
- Format: `#saved=` followed by comma-separated IDs, e.g. `https://historymoviearchive.com/#saved=hw:dunkirk:2017,P01,hw:troy:2004`. Colons are allowed unencoded in fragments. Build the link as `location.href.split("#")[0] + "#saved=" + ids.join(",")`.
- Order: stable catalog order (paired films in `data.json` order, then pairs in `pairs` order, then Extended Archive in `extended_archive.json` order). Duplicates are removed.
- Only IDs that pass the allowlist are written into the link. If the in-memory Saved set contains stale or unknown IDs (for example from an older catalog), leave them out of the link and say how many were left out.
- Size: all 630 savable IDs make a fragment of about 12,000 characters. Accept up to **16,000** characters of fragment. Above that, reject the whole shared payload with a friendly message. Warn in the UI when a generated link is longer than 2,000 characters, because some chat apps truncate long links.
- Do not use query strings (`?saved=`). They would add analytics variants and caching noise, and fragments are never sent to the server.

### 4.2 Parsing and allowlist validation (strict)
- Detect a share link only when the hash starts with `#saved=` (case-sensitive). Read the **raw** `location.hash`; do not call `decodeURIComponent` on the whole hash. Percent-decode each token separately inside try/catch, and treat a token that fails to decode as invalid.
- Split on `,`. Trim ASCII whitespace around tokens. Drop empty tokens and count them.
- A token is **valid** only if it exactly matches an ID in the allowlist:
  - paired film IDs from `DATA.films[].film_id`;
  - pair IDs from `DATA.pairs[].pair_id`;
  - Extended Archive IDs from `EA.titles[].film_id`.
- Also require the token to match `^(hw:[a-z0-9:\-]{1,80}|P\d{1,4})$` before lookup. Keep the allowlist in a `Set` or `Object.create(null)` map so tokens such as `__proto__`, `constructor` or `toString` can never resolve.
- Cap the token count at **1,000**. Ignore tokens past the cap and report them.
- Classify results as `valid` (deduplicated, in catalog order), `unknown` (well-formed but not in the catalog, including **truncated** IDs such as `hw:dunkirk:20`), `invalid` (bad characters, failed decode, HTML/script payloads), and `overflow`. **Never auto-correct, prefix-match or fuzzy-match** a truncated or unknown ID.
- If the payload contains any Extended Archive ID, or any unknown `hw:` ID that might be an Extended Archive title, load `extended_archive.json` first with the same fetch the app uses (`extended_archive.json`, same-origin). If that load fails, still import the paired/pair IDs, and report the unresolved `hw:` IDs as "could not be checked because the Extended Archive did not load". Never treat them as valid.
- **XSS:** never insert any token from the URL into `innerHTML`. Show counts ("2 entries were not recognized and were skipped") rather than echoing raw unknown tokens. If an unknown token must be shown, use `textContent`. Escape every catalog string with the existing `esc()` rules or `textContent`.

### 4.3 Import prompt behavior
- When the page opens with `#saved=...`, or the hash changes to it, show a prompt: "Someone shared a Saved list with N titles (X paired films, Y double features, Z Extended Archive titles)." Show the skipped counts. Offer **Merge into my Saved list** (union with the current list), **Replace my Saved list** (the current list becomes exactly the shared valid IDs), and **Cancel** (no change).
- Before Replace, the prompt must say how many currently saved items would be removed. Nothing is written to `localStorage` until the user picks Merge or Replace.
- If there are no valid IDs, show the message with no Merge/Replace action, only Close.
- After any choice, remove the `#saved=` fragment with `history.replaceState` (keep the current view) so a reload does not prompt again.
- The prompt must work on desktop and mobile, be keyboard operable (Tab/Shift+Tab, Enter/Space, Esc = Cancel), move focus into the prompt when it opens, and return focus afterwards.

### 4.4 Printable Study Syllabus
- **Study Syllabus** opens the preview dialog `#wlSyllabusDlg` with the syllabus rendered on screen. It has **Print / Save as PDF** (calls `window.print()`) and **Close**.
- Grouping, in this order:
  1. **Double features.** For each saved pair ID, or each pair where **both** films are saved: a section headed by the pair ID and `pair_title`, with `pairing_question`. Under it, film A ("Watch first") and film B ("Then watch").
  2. **Paired films saved singly.** The saved film, plus its counterpart shown as "Pairs with: <counterpart title> (<year>)" and marked as not saved, so the reader sees the other angle.
  3. **Extended Archive titles.** Marked "Extended Archive · standalone".
- Each film entry shows:
  - title, release year, format;
  - **Depicted:** `era` plus the depicted span, formatted like the site (`fmtYear`: negative → "480 BCE", ranges with "–", blank → "Undated");
  - `historical_event`;
  - **Historical accuracy:** `accuracy_tier`, "What it gets right", "What it invents or changes", and "Where historians disagree" (`disputed_note`) when present. Copy the text verbatim from the catalog and never paraphrase or add claims;
  - **Read the book:** `book_title`, `book_author`, `book_year`, `book_relation`, ISBN-13. Show the Amazon link only if it passes the same rule as `amazonOk` (ends with `?tag=YOURTAG-20`, and does not contain the retired tag). Print the full URL as visible text too, so it survives printing.
  - Extended Archive entries: "Companion book not yet listed." Never invent a book.
- Header: "Read the Book, Watch the Film: Study Syllabus", "The History & War Movie Guide · historymoviearchive.com", the item count, and the affiliate disclosure text already used in the footer when Amazon links are shown.
- Empty Saved list: the syllabus button is disabled, or the preview shows "Your Saved list is empty."
- `@media print`: hide the header/mast, tabs, hero, filters, toolbar, footer, cards, dialogs other than the syllabus, and the syllabus action buttons. Print the syllabus in black on white with readable serif body text, avoid breaking an entry across pages (`break-inside: avoid`), show link URLs, and do not print posters. Printing from a normal view without the syllabus open must look the same as before this change (scope print rules to `body.wl-printing`, which JS sets only while the syllabus is open or printing).
- Keep the tone non-partisan. Use the catalog's own labels, and add no editorial commentary.

### 4.5 CSV and Markdown export
- **CSV columns (fixed order):** `saved_id, saved_kind, title, release_year, format, pair_id, pair_title, paired_with_title, paired_with_saved, era, depicted_period, historical_event, accuracy_tier, what_it_gets_right, what_it_invents, disputed_note, book_title, book_author, book_year, book_relation, book_isbn13, book_amazon_url, site_link`.
  - `saved_kind` is one of `paired_film`, `double_feature`, `extended_archive`.
  - A saved pair ID produces **two rows**, one per film, with `saved_id` = the pair ID.
  - `site_link` = `https://historymoviearchive.com/#film=<film_id>` for paired films. Leave it blank for Extended Archive titles, which have no film route.
- **CSV format:** RFC 4180. Quote every field, double any internal quotes, use CRLF line endings, and start the file with a UTF-8 BOM so Excel reads accents correctly. Filename: `history-war-saved-list-YYYY-MM-DD.csv`. Download through a `Blob` + `URL.createObjectURL`, and revoke the URL afterwards.
- **Formula-injection neutralization:** for every field, if the first character, or the first non-whitespace character, is one of `=`, `+`, `-`, `@`, TAB (`\t`), CR (`\r`), LF (`\n`), or the full-width variants `＝ ＋ － ＠`, prefix the value with a single apostrophe (`'`) **before** RFC 4180 quoting.
  - Note: depicted years for BCE titles are stored as negative numbers (`-480`). Always export `depicted_period` in the display form ("480 BCE", "480–479 BCE"), never the raw negative value. The sanitizer still runs on every field as a backstop.
- **Markdown:** a heading, then the same groups as the syllabus. Each film is a bullet with title (year), depicted period, accuracy tier, a short accuracy summary (the catalog's "What it gets right" sentence), and the companion book as *Title* by Author (year), with the `?tag=YOURTAG-20` link when allowed. Escape Markdown-significant characters in catalog text (`\`, `[`, `]`, `*`, `_`, `<`, `>`, backticks, and `|`) and collapse newlines inside a bullet. **Copy Markdown** uses the existing clipboard approach with a fallback. If both clipboard methods fail, show the Markdown in a read-only `<textarea>` so the user can copy it by hand. **Download Markdown** saves `history-war-saved-list-YYYY-MM-DD.md`.
- Include stale/unknown saved IDs in neither export. Report the skipped count.

### 4.6 Hash-route compatibility
- Existing routes (`#film=`, `#pair=`, `#view=`) must behave exactly as before.
- The feature listens to `hashchange` and the initial load for `#saved=`. It must not call `route()` or change `view` by itself.
- Optional hardening, allowed as the **only** in-place edit to an existing `index.html` line: wrap the `decodeURIComponent(location.hash || "")` call in `route()` in try/catch, falling back to the raw hash. This stops a malformed shared link from throwing. If Round 1 or Round 2 changes that line, skip this edit and report it.

---

## 5. File ownership (strict, non-overlapping)

### 5.1 This assignment (Round 3) may change only:
| Path | Allowed change |
|---|---|
| `assets/watchlist-tools-core.js` | **new** |
| `assets/watchlist-tools.js` | **new** |
| `assets/watchlist-tools.css` | **new** |
| `index.html` | **only** the marked `watchlist-tools` block before `</body>`, plus optionally the single `decodeURIComponent` try/catch line in `route()` (§4.6) |
| `tests/playwright/watchlist-tools.spec.js` | **new** |
| `tests/watchlist_tools/test_watchlist_core.py` | **new** (pytest driving the core JS through Node) |
| `tests/watchlist_tools/run_core.js` | **new** (small Node harness: reads JSON cases on stdin, writes JSON results) |
| `tests/watchlist_tools/fixtures/*` | **new** synthetic fixtures |
| `tests/watchlist_tools/README.md` | **new** short run instructions |
| `docs/WATCHLIST_SYLLABUS_EXPORTER_006.md` | **new** optional implementation notes |

### 5.2 This assignment must NOT touch:
- `data.json`, `extended_archive.json`, `posters/`, `og-card.png`, `CNAME`, `.nojekyll`, `README.md`, `robots.txt`, `sitemap.xml`.
- The `<head>` of `index.html` (metadata/OG/JSON-LD from Build A), the GoatCounter scripts, and the inline app `<script>`, apart from the optional §4.6 line.
- Existing tests and tools: `tests/playwright/regression.spec.js`, `tests/*.py`, `tests/conftest.py`, `tools/**`, `research/**`, `playwright.config.js`, `package.json`, `package-lock.json`, `requirements-dev.txt`.
- Anything outside the repository: `build_site.py`, `publish.sh`, `data/`, `site/`, `qa/`.

### 5.3 Expected overlap with the other rounds, and how to avoid it
| Work | Likely files | Conflict with Round 3 | Rule |
|---|---|---|---|
| Round 1 (local build) | `build_site.py`, `data/`, generated `site/`, then published `index.html`, `data.json`, `extended_archive.json` | Round 1 changes `index.html` (SEO sync, Different Lenses Civil War toggle, 3 UX fixes) and catalog data | Land Round 1 first. Rebase Round 3 onto the post-Round 1 `main` and re-pin the SHA. Round 3 reads catalog IDs at runtime, so data fills need no code change. |
| Round 2 (Different Lenses expansion + Copilot accessibility/Playwright) | `data/hw_lenses.json` / lens data → `data.json` `lenses`; lens CSS/JS in `index.html` (`.dl-*`, lens bar, Compare mode); ARIA/keyboard/focus changes across existing controls; probably **new** a11y tests such as `tests/playwright/accessibility*.spec.js` or `lenses*.spec.js` | Both touch `index.html`. Round 2 may change Save-button markup or ARIA attributes, dialog behavior, or focus styles | Round 2 **owns** all existing `index.html` markup, the inline `<style>`, the inline app script, lens code and existing controls' ARIA. Round 3 touches `index.html` only in its marked end-of-body block (plus the optional §4.6 line). Round 3 must not edit lens or ARIA code. It hooks onto stable existing selectors (`[data-save]`, `#filterBar`, `#view`) and must keep working if ARIA attributes are added. Round 2 should not create files under `assets/` or `tests/watchlist_tools/`, and should not name tests `watchlist-tools*`. Round 3's new dialogs and toolbar must meet the accessibility bar in `ACCEPTANCE_CRITERIA.md` §6 themselves, so Round 2 does not need to retrofit them. Merge Round 2 before or after Round 3, then rebase the other. The only expected conflict is textual proximity near `</body>`. |
| After merge | `build_site.py` (outside the repo) | A rebuild would drop the feature | The project owner ports the accepted `assets/` files and the marked block into `build_site.py`/`site/`, and fixes the `publish.sh` wipe (§1a), before any publish. Not Copilot's job. |

---

## 6. Engineering guardrails
- Static only: HTML/CSS/JS that runs in the browser, with same-origin files only. No backend, no accounts, no network calls other than the existing same-origin `extended_archive.json` fetch.
- Zero external CDNs, fonts, libraries, analytics changes or new npm/pip dependencies. Use the existing `@playwright/test` 1.66.1, pytest, and Node (v24 on the box) standard library only.
- Do not add the retired Amazon tag anywhere. Book links keep `?tag=YOURTAG-20`. Only render links that pass the `amazonOk` rule.
- Do not change catalog data, counts, or wording outside the new feature UI. New UI text must be neutral and factual.
- Never write to `localStorage` without an explicit user action (Save click, Merge, Replace).
- Included Copilot capacity only. Zero paid overages, paid trials or plan changes. Record the included balance before and after if visible. Stop and report instead of retrying in unbounded loops.
- No GitHub Actions workflows, deployments, merges, pushes to `main`, or changes to repository settings.

## 7. Launch procedure (only after Jeffery approves)
1. Confirm Round 1's publish state. Choose the base SHA (`82ebb41` or the post-Round 1 `main`) and record it.
2. Compare §5 with Round 2's final spec and resolve any overlap before launch.
3. Create `dev/watchlist-syllabus-006` from that SHA, and commit this spec plus `ACCEPTANCE_CRITERIA.md` under `docs/`.
4. Open a **draft** PR from the Copilot branch into `dev/watchlist-syllabus-006`.
5. Post a PR conversation comment beginning with `@copilot` that points to the committed spec and acceptance criteria, restates the file ownership and guardrails, and asks for test commands and results in the PR description.
6. Verify that Copilot acknowledged and started work.
7. Independently review the diff (`git diff --stat <base>...HEAD`), run every command in the acceptance criteria, and challenge the results.
8. Hand the evidence to Jeffery (and optionally Dot) for a merge decision. Nothing is published without Jeffery's OK.
