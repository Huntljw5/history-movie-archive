# Pilot #2: Read-only link-check classification harness

This is an isolated pilot branch, `dev/link-health-pilot-002`, cut from `main`.

- Scope: a reusable, read-only Python link-health CLI/module (`tools/link_health.py`) plus a mock-fixture `pytest` suite (`tests/test_link_health.py`).
- `main` and the live site (`index.html`, site assets) are not touched by this pilot.
- No real master CSV data is committed here; tests use temporary synthetic CSVs and poster files only.
- The harness never edits or replaces URLs in source files.
- No merges, deploys, or GitHub Actions changes as part of this pilot.

Install the test dependency and run the zero-network suite:

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Run the read-only CSV audit with configurable field-to-column mappings:

```sh
python tools/link_health.py --csv archive.csv --id-column film_id \
  --youtube-column trailer=trailer_url \
  --url-column accuracy=accuracy_source --url-column article=article_url \
  --asset-column poster=poster_path --base-dir . \
  --format json --output link-health.json
```

Use `--format csv` or `--format markdown` for alternate reports. Set
`--checked-at 2025-01-02T03:04:05Z` to reproduce an exact timestamp in reports. YouTube URLs
use YouTube's oEmbed JSON endpoint; Amazon URLs are skipped before any request.
Only the report destination is written; the input CSV is never changed.
Output aliases of the input are rejected. Only public HTTP(S) destinations are
contacted, with each redirect checked independently; Amazon store links are
skipped. A generic `ok` or `redirect` indicates an HTTP response, not that page
content was verified. Blocked, transient, and malformed responses are not
evidence that a link is dead.

Reports default to standard output. If using `--output`, choose a dedicated
report directory outside the audited asset tree; the CSV alias check does not
protect asset files.
