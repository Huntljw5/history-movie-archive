# Synthetic validator tests

From the repository root, install the development dependencies and run:

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Tests generate fake CSVs in temporary directories; no master data, IMDb dumps,
or posters are needed. Both validators accept `--help` for input paths. The
master validator skips the IMDb cross-check when both dumps are absent, and its
expected counts can be overridden. For the extended validator, pass
`--poster-dir ""` to skip poster checks and `--output ""` to avoid writing JSON.
Defaults retain the original paths and expected dataset sizes.
