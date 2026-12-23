# Read-only link health audit

Run from the repository root with Python 3.9 or newer:

```sh
python3 tools/audit_links.py --offline --output-dir /tmp/audit-links
python3 tools/audit_links.py --output-dir /tmp/audit-links
```

`--output-dir` is required. The auditor reads `data.json` and
`extended_archive.json` and writes only `audit-links.md` and `audit-links.json`
in that directory; it never edits catalog content, posters, or links. Output
files must not be symlinks, hardlinks, or aliases of input files; the output
directory cannot be inside `posters/`. The directory may be created if absent.
`--offline` makes no network or DNS requests and checks only local posters and
affiliate tags. The manual-only GitHub Actions workflow can also run offline.

The default reports are deterministic for identical inputs and check results.
Use `--checked-at <text>` to explicitly include a timestamp or other check
label. Reports contain severity counts and individual findings. A
`KNOWN EXCEPTION [affiliate-placeholder]` is an unresolved owner decision,
not a valid tag. `--strict-affiliate` promotes each placeholder to FAIL.
Unknown, missing, or duplicated tags are drift warnings; the retired
`happyhousew0c-20` tag is always FAIL, even in a duplicate parameter.
Amazon URLs are checked offline and never fetched. Recognized Amazon domains,
their subdomains, and Amazon short-link domains are an explicit allowlist;
non-Amazon or unrecognized hosts are warnings. Short links are not expanded,
so only tag parameters directly present in their URLs can be checked.

Network classifications:

- `ok`: successful response.
- `redirect_same_domain`: redirect within the expected registrable domain.
- `redirect_cross_domain`: a redirect leaves that domain, or the response
  suggests a parked or sale domain; this needs human review.
- `dead_404_410`: 404/410, or a YouTube oEmbed 400/401/403/404 indicating
  an unavailable, private, or removed trailer.
- `blocked`: authorization, rate limiting, or a suspected bot wall.
- `transient`: server error, DNS failure, timeout, loop, or redirect limit.
- `malformed`: invalid URL, unsupported scheme, unsafe destination, or
  unexpected HTTP response.
- `skipped`: network check omitted in offline mode or for an Amazon store URL.

Local checks also use `missing_poster`, `affiliate_placeholder`,
`affiliate_retired`, and `affiliate_drift`. Blocked, transient, and malformed
results are not proof that a link is dead. An HTTP response is **not content
verification**; review findings and possible parked domains manually.

Only HTTP(S) is allowed, without URL credentials. Each destination is resolved
and every resolved IP must be public, including IPv4-mapped IPv6. Requests
connect to a validated address rather than resolving again, use TLS hostname
verification, have a timeout and response-size cap, and do not use proxy
settings. Redirects are followed manually with a five-hop limit and repeat
the URL and IP checks. On systems with libpsl, its public suffix list determines
registrable domains; without it the auditor conservatively compares exact
hosts after removing `www.`, so other same-domain subdomains may be flagged.

Exit status: `0` means no FAIL findings; `1` means one or more FAIL findings
(dead source/trailer, suspected hijack, missing/escaping poster, retired tag,
or strict placeholder); `2` means usage, input, or I/O error. Invalid JSON,
duplicate keys, and NaN/Infinity are rejected. No status is an approval of
the underlying historical content.
