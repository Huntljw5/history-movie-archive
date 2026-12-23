# WATCHLIST-SYLLABUS-EXPORTER-006: Shareable Saved Watchlist, printable "Read the Book, Watch the Film" Study Syllabus, CSV/Markdown export (Round 3)

- **Authorized by:** Jeffery (repo owner), Dec 23, 2026: "Launch Round 3 Copilot PR (Shareable Watchlist & Syllabus Exporter)".
- **Operating method:** Jeffery's Dec 22, 2026 Copilot guidance: bounded assignment with explicit acceptance criteria; dedicated branch; committed assignment doc; draft PR; verify Copilot started; independent review afterwards. Included Copilot capacity only, zero paid overages.
- **Base:** branch `dev/watchlist-syllabus-006`, cut from live `main` at `4309ace24e07fa38ea1ca0a8c2acc3472f377644` (`4309ace`, "Publish Round 1 + Round 4 ..."). This is the post-Round 1 rebase required by the spec's rebase rule. `82ebb41` (the spec's original pinned base) is its grandparent.
- **Open the Copilot PR as a DRAFT against `dev/watchlist-syllabus-006`.** Never target, push to, or merge into `main`. Nothing is published or deployed.

## Read these files in full
1. `docs/COPILOT_SPEC_WATCHLIST_SYLLABUS.md`: goal, architecture, functional requirements (§4.1–§4.6), file ownership (§5), guardrails (§6).
2. `docs/ACCEPTANCE_CRITERIA.md`: the 33 acceptance criteria plus definition of done. Every criterion must pass, and the PR description must list the exact command and result for each.

Where those two files say base `82ebb41`, read the base as `4309ace` / `dev/watchlist-syllabus-006`. Line numbers in spec §1 were taken on `82ebb41`; Round 1 changed `index.html`, so re-locate code by its content, not by line number.

## Current state on `4309ace` (inspected read-only before launch)
- `index.html` is 1,214 lines and self-contained. `<head>` is lines 3–278: SEO/OG/Twitter/JSON-LD metadata before `<style>` (line 30), the inline `<style>` (lines 30–264), and the GoatCounter scripts. Nothing in `<head>` may change.
- Round 1 added a Different Lenses toggle (4 Civil War pairs) to the page, so the inline app script and lens markup now exist. Do not edit them.
- `#filterBar` is on line 311, the existing native `<dialog id="dlg">` on line 352, and `const saved = new Set(LS.get("hwmg.saved", []))` on line 364. `route()` calls `decodeURIComponent(location.hash || "")` on line 1105; this is the only line eligible for the optional §4.6 try/catch hardening. `</body>` is on line 1213.
- `amazonOk(u)` (line 513) accepts only links ending in `?tag=YOURTAG-20` and rejects the retired tag.
- Catalog: 270 paired films + 135 pairs in `data.json`, 225 Extended Archive titles in `extended_archive.json` (20 of them now have companion books from Round 4). Render an Extended Archive companion book when its fields are present; otherwise show "Companion book not yet listed." as criterion 21 says.
- Baseline on `4309ace`: 164 pytest + 33 subtests pass, the existing Playwright suite passes 10/10 (desktop + 390px mobile), and `python3 tools/metadata_check/check.py` passes. The *Eyes on the Prize* poster-source row is a known catalog exception from earlier closeouts; do not "fix" catalog data.

## File ownership (strict; Round 2 runs in parallel on `index.html`)
You may add or change ONLY:
- `assets/watchlist-tools-core.js` (new; pure functions, no DOM)
- `assets/watchlist-tools.js` (new; DOM wiring)
- `assets/watchlist-tools.css` (new; feature styles + `@media print`)
- `index.html`: ONLY the marked block immediately before `</body>`:
  ```html
  <!-- BEGIN watchlist-tools (WATCHLIST-SYLLABUS-EXPORTER-006) -->
  <link rel="stylesheet" href="assets/watchlist-tools.css">
  <script src="assets/watchlist-tools-core.js" defer></script>
  <script src="assets/watchlist-tools.js" defer></script>
  <!-- END watchlist-tools -->
  ```
  plus optionally the single `decodeURIComponent` try/catch change in `route()` (§4.6). No other `index.html` line may change.
- `tests/playwright/watchlist-tools.spec.js` (new)
- `tests/watchlist_tools/**` (new: `test_watchlist_core.py`, `run_core.js`, `fixtures/*`, `README.md`)
- `docs/WATCHLIST_SYLLABUS_EXPORTER_006_NOTES.md` (new, optional implementation notes). Do not edit this assignment doc, the spec, or the acceptance criteria.

Do NOT touch: `data.json`, `extended_archive.json`, `posters/`, `og-card.png`, `CNAME`, `.nojekyll`, `README.md`, `robots.txt`, `sitemap.xml`, anything in `<head>`, the GoatCounter scripts, the inline app `<script>` (apart from the optional §4.6 line), lens (`.dl-*`) or ARIA code, existing tests (`tests/playwright/regression.spec.js`, `tests/*.py`, `tests/conftest.py`), `tools/**`, `research/**`, `docs/PILOTS_HARDENING_004.md`, `docs/SEO_OG_METADATA_005.md`, `playwright.config.js`, `package.json`, `package-lock.json`, `requirements-dev.txt`, `.gitignore`. Do not create `tests/playwright/lenses_a11y.spec.js` or any `lenses*`/`accessibility*` test; those belong to Round 2. Hook onto stable existing selectors (`[data-save]`, `#filterBar`, `#view`) and keep working if ARIA attributes are added to existing controls.

## Guardrails
- Static only, same-origin files only. No backend, accounts, CDNs, fonts, analytics changes, or new npm/pip dependencies.
- Never write `localStorage` without an explicit user action. Do not rename or migrate `hwmg.saved`; leave `hwmg.watched` alone.
- URL-derived text is never assigned to `innerHTML`; catalog text is escaped.
- Book links keep `?tag=YOURTAG-20`; the retired Amazon tag must appear nowhere in the diff.
- No GitHub Actions workflows, deployments, merges, pushes to `main`, or repository-settings changes. Keep the PR a draft. Do not commit `__pycache__`, `.pyc`, `node_modules`, or test output.

## Verification commands (run from the repo root; report exact results)
- `git diff --stat dev/watchlist-syllabus-006...HEAD` and `git diff dev/watchlist-syllabus-006...HEAD -- index.html`
- `PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p no:cacheprovider` (existing + new `tests/watchlist_tools/`)
- `npx playwright test tests/playwright/regression.spec.js` (expect 10/10)
- `npx playwright test tests/playwright/watchlist-tools.spec.js` (desktop + mobile projects)
- `python3 tools/metadata_check/check.py`
- Before/after SHA-256 for every file listed in acceptance criterion 3.

## PR description must include
Base SHA `4309ace`; `git diff --stat`; the `index.html` diff; the hash manifest; each of the 33 criteria with pass/fail, command and result; existing Playwright 10/10 and full pytest results; new pytest and Playwright results; desktop and mobile screenshots of the toolbar, import prompt and syllabus preview, plus a print-emulation screenshot; whether the optional §4.6 hardening was done; and any deviations from the spec with reasons.
