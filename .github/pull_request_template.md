## Acceptance evidence

- [ ] PR is draft-only; base and head SHAs are recorded and immutable:
  - Base SHA:
  - Head SHA:
- [ ] Changed files are within the explicitly approved allowlist:
- [ ] Protected-file SHA-256 manifest (confirm protected files are unchanged):
- [ ] Exact checks run and results (`PASS`/`FAIL`) with any deviations:
- [ ] External `build_site.py` source port location and hash:
- [ ] Reproducible double-build hashes and complete inventory:
- [ ] Unmet gates and owner decisions:
- [ ] Privacy and security review, including secret handling:
- [ ] Keyboard accessibility checks:
- [ ] Print checks (normal page vs targeted print and state scoping):
- [ ] Rollback plan and confirmation no publish/deploy occurred:
- [ ] Worker terminal state:
- [ ] CI checks vs local-only checks and their exact scope:

## Scope and generated artifacts

- [ ] No live site, catalog, poster, affiliate-link, or editorial content changed.
- [ ] No generated output was hand-edited without porting the change into the
  external generator.
- [ ] Tests were not rewritten to mask a regression; no additional worker or PR
  was launched.
