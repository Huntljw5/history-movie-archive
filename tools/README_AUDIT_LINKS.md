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
`--offline` makes no network or DNS requests. It still runs the local URL
syntax checks (see below) and checks local posters and affiliate tags. The
manual-only GitHub Actions workflow can also run offline.

The default reports are deterministic for identical inputs and check results.
Use `--checked-at <text>` to explicitly include a timestamp or other check
label. Reports contain severity counts and individual findings. A
`KNOWN EXCEPTION [affiliate-placeholder]` is an unresolved owner decision,
not a valid tag. `--strict-affiliate` promotes each placeholder to FAIL.
Placeholder detection is case-insensitive (`YOURTAG-20`, `yourtag-20`, and
mixed case are all the placeholder).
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
- `dead_404_410`: 404/410, or a YouTube oEmbed 404/410 for a trailer.
- `unknown_or_blocked`: a YouTube oEmbed 400 (invalid request), 401, or 403
  (access or policy block) for a trailer. These responses do not prove the
  video is removed, so the trailer is reported as unverified, not dead.
- `blocked`: authorization, rate limiting, or a suspected bot wall.
- `transient`: server error, DNS failure, timeout, loop, or redirect limit.
- `malformed`: invalid URL, unsupported scheme, unsafe destination, or
  unexpected HTTP response.
- `skipped`: network check omitted in offline mode (syntax was checked and
  passed; the URL is not verified as live) or for an Amazon store URL.

URL syntax is validated locally in both offline and online modes, before any
network request: absolute HTTP(S) only, no credentials or whitespace, a host,
and a port from 1 to 65535. An explicit `:0` or empty port (`:`) is
`malformed`, not silently replaced by the default port. Trailer URLs must
also be YouTube URLs with a recognized video shape (`watch?v=`, `youtu.be/`,
`embed/`, `shorts/`, or `v/` with an 11-character video ID). A syntactically
invalid URL is `malformed`, which is distinct from `dead_404_410`.

Local checks also use `missing_poster`, `invalid_poster`,
`affiliate_placeholder`, `affiliate_retired`, and `affiliate_drift`.

Poster checks: every record gets one `poster_local` finding. A missing,
`null`, empty, or blank `poster_local` is `missing_poster` (FAIL) rather than
skipped. The path must be relative, stay inside `posters/` (including
`posters/extended/`), have an image extension (`.jpg`, `.jpeg`, `.png`,
`.webp`, `.gif`), and point to an existing file whose contents start with a
JPEG, PNG, GIF, or WebP signature. An existing non-poster file such as
`index.html`, a non-image extension, or a file that is not an image is
`invalid_poster` (FAIL). A missing file or a path that escapes the repository
or the poster directory is `missing_poster` (FAIL).

The *Eyes on the Prize* (extended archive) poster question is an unresolved
owner policy decision tracked separately by the catalog validators and review
notes. This auditor does not hardcode any film-specific poster exception; it
only reports whether the referenced poster file exists and is an image.

Blocked, transient, and malformed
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
(dead source/trailer, suspected hijack, missing/escaping/invalid poster,
retired tag, or strict placeholder); `2` means usage, input, or I/O error. Invalid JSON,
duplicate keys, and NaN/Infinity are rejected. No status is an approval of
the underlying historical content.

Report files are written atomically: each report is first written to a
temporary file in the output directory, flushed, and then moved into place
with `os.replace`. If writing fails, the previous report files are left
unchanged and no temporary files remain. The two reports are replaced one
after the other, so they are not committed as a single transaction; use a
dedicated output directory.
