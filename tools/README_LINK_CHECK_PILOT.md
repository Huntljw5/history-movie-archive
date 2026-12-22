# Pilot #2: Read-only link-check classification harness

This is an isolated pilot branch, `dev/link-health-pilot-002`, cut from `main`.

- Scope: a reusable, read-only Python link-health CLI/module (`tools/link_health.py`) plus a mock-fixture `pytest` suite (`tests/test_link_health.py`).
- `main` and the live site (`index.html`, site assets) are not touched by this pilot.
- No real master CSV data is committed here; tests use temporary synthetic CSVs and poster files only.
- The harness never edits or replaces URLs in source files.
- No merges, deploys, or GitHub Actions changes as part of this pilot.

Run instructions will be added alongside the test suite.
