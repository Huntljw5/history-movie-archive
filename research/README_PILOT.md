# Pilot #1 — validator regression tests (development only)

This branch (`dev/validator-pilot-001`) holds copies of the two research validator scripts so a
synthetic-fixture `pytest` regression suite can be added without touching `main` or the live site.

- `research/validate_master.py` — mechanical validator for the paired master dataset (films / pairs / collections).
- `research/extended_archive/validate_extended_archive.py` — validator for the Extended Archive batch, including the cross-catalog overlap check against the master.

No real master CSVs are committed here. Tests must use synthetic CSV fixtures only.
Do not modify `index.html`, site assets, `data.json`, `extended_archive.json`, or `main`.
