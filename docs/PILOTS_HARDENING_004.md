# PILOTS-HARDENING-004 — Bounded hardening of Copilot Pilots #1–#3

- **Authorized by:** Jeffery (repo owner), Dec 22, 2026, 9:08 PM CT ("do both, just pass dot anything that needs her review first. then you check her work and then we move forward").
- **Source review:** Dot's independent review `COPILOT-PILOTS-1-3-EVIDENCE-001-REPLY` (bridge PR #40). Verdicts: Pilot #1 CONDITIONAL, Pilot #2 FAIL as shipped, Pilot #3 CONDITIONAL.
- **Base:** `dev/pilots-hardening-004`, cut from `main` at `b6241647f8c94d48b138f7d58b64a737faf4fc52` (495/495 posters, 231 trailers), plus the 17 combined pilot files from local integration `1131de1`.
- **Open the Copilot PR as a DRAFT against `dev/pilots-hardening-004`.** Never target or merge into `main`.

## Goal

Make the small, targeted corrections Dot listed. Keep the existing pilot code and tests; do not rebuild any pilot.

## Files in scope (QA/tooling only)

- Pilot #1: `research/validate_master.py`, `research/extended_archive/validate_extended_archive.py`, `tests/test_validate_master.py`, `tests/test_validate_extended_archive.py`, `tests/conftest.py`, new synthetic fixtures under `tests/`.
- Pilot #2: `tools/link_health.py`, `tests/test_link_health.py`.
- Pilot #3: `playwright.config.js`, `tests/playwright/regression.spec.js`.
- Docs: the pilot READMEs (`research/README_PILOT.md`, `tests/README.md`, `tests/README_PLAYWRIGHT_PILOT.md`, `tools/README_LINK_CHECK_PILOT.md`) and this file.
- `requirements-dev.txt` / `package.json` only if strictly needed (keep `pytest==9.2.0`, `Pillow==13.0.0`, `@playwright/test 1.66.1` pins unless there is a stated reason).

## Non-goals / hard limits

- **Zero changes** to live site files: `index.html`, any CSS/JS of the site, `data.json`, `extended_archive.json`, `posters/`, `og-card.png`, `sitemap.xml`, `robots.txt`, `CNAME`, `.nojekyll`, `README.md`.
- Do **not** commit any real catalog CSV, IMDb dump, or generated report containing real catalog data. Tests use synthetic fixtures only.
- Do not modify real data to make a validator pass.
- No merge, no deploy, no GitHub Actions workflow/automation, no recurring jobs.
- Do not add network calls in tests; all network behaviour is mocked.

## Acceptance criteria

### Pilot #1 — validators

1. **Input/output alias protection (High).** `validate_extended_archive.py --output` (and any output option in `validate_master.py`, if one exists or is added) must never overwrite any input file (baseline, enriched, master, pinned, or any other input). Before writing, compare resolved/canonical paths AND, when the target already exists, `os.path.samefile` (device + inode) so symlinks and hardlinks cannot bypass the check. On collision: do not write, print a clear error, exit non-zero. Prefer writing to a fresh temp file + atomic replace for allowed outputs. `--output ""` stays read-only. Add regression tests for exact path, symlink and hardlink collisions using synthetic inputs, asserting before/after bytes/hashes are unchanged and a non-zero exit.
2. **Current 33-column Extended Archive schema (High).** Today line ~75 requires enriched columns to be exactly baseline + `poster_url,poster_source`; the current 33-column archive is rejected with "unexpected columns: 33". Define explicit known schema versions: (a) the legacy baseline+poster schema (31 columns) and (b) the current 33-column schema, which is baseline + `poster_url,poster_source,trailer_url,trailer_channel`. The current header is exactly:
   `film_id,title,original_title,release_year,format,director,runtime_min,country,language,content_rating,imdb_rating,imdb_id,era,conflict,historical_event,year_depicted_start,year_depicted_end,perspective,intensity,accuracy_tier,what_it_gets_right,what_it_invents,accuracy_source,why_watch,book_title,book_author,book_year,book_isbn13,notes,poster_url,poster_source,trailer_url,trailer_channel`
   Both known versions must be accepted; any other/unknown extra or reordered column must still be reported as unexpected (do NOT disable arbitrary-column checks). Add synthetic fixtures for both accepted versions and for an unknown-column case. Do not commit any real CSV. If an existing legacy data issue (e.g. a research poster file/blank URL mismatch) is found, keep reporting it; do not change data.
3. **Complete pair bidirectionality (Medium).** `validate_master.py` (~lines 183–210) checks each film's partner reciprocates and that pair rows reference existing A/B with matching roles/runtime, but does not check that films A and B each reference that pair row's `pair_id` and each other, nor that a film/pair member is used only once. Add: for each pair row, `film_a.pair_id == film_b.pair_id == pair.pair_id`, `film_a.paired_film_id == film_b_id` and `film_b.paired_film_id == film_a_id`; flag any film appearing in more than one pair row; flag duplicate `pair_id`. Add synthetic regression tests including a two-pair dataset with equal runtimes where pair rows point at swapped Bs (cross-wire) that currently passes, and a distinct-count test.
4. **Targeted fixtures (from review item 4).** Add: a valid CSV with escaped quotes and an embedded multiline field that must pass; isolated cases where only the expected film total, only the pair total, or only the collection total is wrong. Check which fields the schema actually permits to be blank before changing duplicate/ISBN behaviour (duplicate detection currently treats repeated blank IDs as duplicates; ISBN validation rejects blanks) — document the decision in the PR description rather than relaxing required IDs. Keep the warning when IMDb dumps are absent; do not describe that as full IMDb verification. Where practical, assert deterministic stdout for invalid cases and unchanged input hashes before/after runs.
5. **Preserve** the byte-equivalent legacy comparison where it is correct. Do not commit `__pycache__`/`.pyc` or caches.

### Pilot #2 — link health CLI

1. **Input overwrite (High).** `tools/link_health.py --output` must never truncate/overwrite the input CSV. Before any network access or opening the output, compare resolved paths and `os.path.samefile` for existing targets (symlink and hardlink aliases). On collision: clear error, non-zero exit, input unchanged. Prefer atomic output writes. Add CLI-level regression tests (existing tests call `audit_csv` directly) for exact, symlink and hardlink collisions with mocked requests and before/after bytes.
2. **http(s)-only, public-destination guard (High).** Only `http://` and `https://` URLs may be fetched. Reject other schemes (`file:`, `ftp:`, `data:`, etc.), URLs with userinfo, and destinations that resolve to loopback, RFC1918 private, link-local, unique-local, multicast, unspecified, reserved, or cloud metadata addresses (e.g. 169.254.169.254). Re-apply the same guard, and the Amazon skip rule, at **every redirect hop** (not only the starting URL); bound redirect count and detect redirect loops. Malformed/unsupported URLs must produce a safe per-row classification (e.g. `invalid_url`/`blocked_destination`) instead of aborting the whole audit; URL parsing must be inside error handling. Keep Amazon skip precise (store/shortlink domains) without excluding unrelated source documents. Add unit tests with fully mocked redirects/private hosts; tests must never contact real blocked destinations.
3. **YouTube oEmbed strictness (Medium).** A JSON object that is empty, an error object, missing required metadata (`title`, `author_name`) or not `type: "video"` must NOT be classified OK; distinguish provider errors from a valid video response. A bare 3xx that is not followed to a successful final response is not "resolved". Add tests for malformed JSON, non-video type, empty dict, error object, blocked headers, redirect chain/loop/final failure, and Amazon skip encountered via redirect. Do not mark 403/429/TLS/transient errors or generic 200 challenge/login pages as dead, nor as confirmed content.
4. **Local assets.** Require genuinely relative local asset paths, reject malformed/loop paths cleanly, and test symlink escape using a fixture where the outside file actually exists.
5. **Preserve** deterministic fixed timestamps, record fields, mock injection, exact content bytes and the genuine 404/410 distinction. No retry loops or access-block bypass.

### Pilot #3 — Playwright

1. **Pinned server.** Set `reuseExistingServer: false` so tests always start the pinned local server (`python3 -m http.server 4173 --bind 127.0.0.1` from the repo root) and never reuse an unrelated listener.
2. **Stronger assertions.** `expectView` currently only checks that some cards exist; add view-specific expected elements/identifiers or counts so a stale/wrong list is detected. Add a history path that clicks the in-app tabs (not only `page.goto`) and checks Back/Forward. After unsave, assert the exact unsaved control state (not a substring "Save", which also matches "Saved"), then reload and verify it is still unsaved. If practical, add isolated fixture tests for failure conditions (missing/corrupt image, horizontal overflow). Keep the local-origin request restriction.
3. **Current main.** All 10 existing cases (desktop 1280×800 and mobile 390×844, six views) plus new assertions must pass against this branch's site, which is `main` `b624164` (495/495 posters, 231 trailers), with zero JS/page errors and zero 390px horizontal overflow.
4. Record a simple full before/after SHA-256 manifest of the site files (`index.html`, `data.json`, `extended_archive.json`) in the PR description or test log to prove the suite did not modify the site.

## Definition of done

- Both pytest suites plus all new regressions pass; Playwright passes on desktop and mobile.
- `git diff --stat dev/pilots-hardening-004...HEAD` shows changes only in the in-scope files listed above.
- PR description lists each acceptance criterion with pass/fail and the commands run.
- Draft PR against `dev/pilots-hardening-004`; no merge.
