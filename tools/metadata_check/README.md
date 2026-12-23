# Offline metadata check

From the repository root, run:

```sh
python3 tools/metadata_check/check.py
python3 -m unittest discover -s tools/metadata_check -p 'test_*.py' -v
```

The checker reads the raw HTML, sitemap, robots file and PNG header without
network access or modifications. It exits nonzero on errors. Pass a directory
as an argument to check a different site root. The tests create synthetic
fixtures in temporary directories.
