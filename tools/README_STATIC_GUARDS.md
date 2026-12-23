# Static artifact guards

Run from the repository root:

```sh
python3 tools/check_static_guards.py --root .
```

CI uses `--require-node` to execute the `window.goatcounter.path` function in Node
with a short timeout, a minimal environment, and an empty read-only working
directory. Node's `vm` module is not a security boundary; the harness is limited
to this small routing function and is not used to execute the page as a whole.
Without Node, local runs print `UNVERIFIED (static-only)`; this is not equivalent
to the Node-backed check and fails when `--require-node` is set.

`tools/static_inventory.txt` lists required published root files and scripts.
Every local asset referenced by the page and every `poster_local` path in the
catalogs is also checked against the filesystem. This catches missing baseline
files rather than allowing a reduced inventory to pass.

CSS custom-property and print checks use static regular-expression heuristics.
They are not a full CSS parser and do not prove browser rendering or CSS
validity. Print behavior still needs browser tests for normal-page printing
versus targeted printing and to verify that print state is active only in the
intended view. The present browser suite does not cover those print-state cases.

Shipping mode reports `YOURTAG-20` as an unresolved owner decision and never
calls it a valid affiliate tag. `--strict-affiliate` makes it fail after the
owner resolves that decision. `--fixture` is only for synthetic test data.
ISBN-10/13 arithmetic validates checksum syntax, not the existence of a retail
listing. The Eyes on the Prize poster is reported as a known exception for
owner review and is never repaired by this checker.
