# Read-only link health audit

Run from the repository root with Python 3.9 or newer:

```sh
python3 tools/audit_links.py --output-dir /tmp/audit-links
python3 tools/audit_links.py --offline --output-dir /tmp/audit-links
python3 tools/audit_links.py --live --output-dir /tmp/audit-links
```

`--output-dir` is required. The auditor reads `data.json` and
`extended_archive.json` and writes only `audit-links.md` and `audit-links.json`
in that directory; it never edits catalog content, posters, or links. Output
files must not be symlinks, hardlinks, or aliases of input files; the output
directory cannot be inside `posters/`. The directory may be created if absent.
**Offline is the default.** With no mode flag, or with `--offline` (kept for
compatibility), the auditor makes no network or DNS requests. It still runs
the local URL syntax checks (see below) and checks local posters and
affiliate tags. Network checks run only when `--live` (or its alias
`--online`) is given explicitly; `--live` and `--offline` cannot be combined.
The manual-only GitHub Actions workflow is also offline by default, because
it never passes `--live` unless its `offline` input is explicitly set to
`false`. Until the owner approves live
checks and sets rate limits and a total time budget, keep audits offline.

The default reports are deterministic for identical inputs and check results.
Use `--checked-at <text>` to explicitly include a timestamp or other check
label. Reports contain severity counts and individual findings. A
`KNOWN EXCEPTION [affiliate-placeholder]` is an unresolved owner decision,
not a valid tag. `--strict-affiliate` promotes each placeholder to FAIL.
Placeholder detection is case-insensitive (`YOURTAG-20`, `yourtag-20`, and
mixed case are all the placeholder).
Unknown, missing, or duplicated tags are drift warnings; the retired
`happyhousew0c-20` tag is always FAIL, even in a duplicate parameter, on a
non-Amazon host, or in a URL that fails syntax validation (the decoded,
case-insensitive tag is checked before the URL syntax).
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
  A trailer oEmbed HTTP 200 response is `ok` only when its body is valid
  oEmbed JSON describing a video (`type` of `video` with a non-empty `title`
  or `html`); any other success payload (empty, `{}`, an error object, or an
  HTML page) is `unknown_or_blocked`.
- `blocked`: authorization, rate limiting, or a suspected bot wall.
  A suspected bot wall is a challenge phrase (for example "verify you are
  human" or "checking your browser"), a Cloudflare challenge marker, a
  captcha prompt, or `captcha` in the page `<title>`. An ordinary page that
  merely embeds a reCAPTCHA widget or script is not treated as blocked.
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
the URL and IP checks. Each validated address is tried in turn if a connection
fails, keeping the original hostname for TLS and `Host`. Response bodies are
read only for successful (2xx) responses; redirect and error statuses are
classified from the status and headers, so a stalled body cannot hide a
404/410 or a redirect. A redirect to a different registrable domain is
reported as `redirect_cross_domain` before the target is resolved, even if
that target's DNS lookup would fail; the target is never contacted. The
destination of every redirect, including one past the five-hop limit, is
checked against the expected domain before the hop limit is applied. IP
address literals are compared exactly, before any public-suffix lookup, so a
redirect between two different IP addresses is cross-domain. Within
one audit, each URL and trailer-check mode is requested once and the result
is reused for every field that cites it. On systems with libpsl, its public suffix list determines
registrable domains; without it the auditor conservatively compares exact
hosts after removing `www.`, so other same-domain subdomains may be flagged.

Exit status: `0` means no FAIL findings; `1` means one or more FAIL findings
(dead source/trailer, suspected hijack, missing/escaping/invalid poster,
retired tag, or strict placeholder); `2` means usage, input, or I/O error. Invalid JSON,
duplicate keys, and NaN/Infinity are rejected. No status is an approval of
the underlying historical content.

Report files are written as a pair through a pinned directory descriptor.
The output directory is opened component by component with
`O_DIRECTORY | O_NOFOLLOW`, so a symlinked output directory or parent is
refused. The path is walked as given, without collapsing `..` first, so a
symlinked component followed by `..` (for example
`posters/link/../reports`) is still refused instead of being erased. After
the walk, the directory actually reached is checked again, and the output
directory is refused if it is the `posters` directory or lies inside it,
before any report or subdirectory is created there. Both reports are first written to temporary files created relative
to that descriptor, flushed, and given mode `0644` with `os.fchmod` on the
open file descriptor (never by path name). The previous reports are copied
aside first; then each new report is moved into place with `os.replace`
relative to the descriptor. If writing fails, the previous report files are
left unchanged and no temporary files remain. If the second replace fails
after the first succeeded, the first report is rolled back to its previous
state (or removed if it did not exist before), so the `.md` and `.json`
reports are never left as a mix of old and new files. Still use a dedicated
output directory.

URLs in reports are redacted with an allowlist: in both `audit-links.md` and
`audit-links.json`, in `url`, in `final_url`, and in URLs inside `detail`,
only the values of known diagnostic query parameters are kept (for example
the affiliate `tag`, the YouTube video id `v` and `t`, `utm_*`, `page`, and
the other names listed in `DIAGNOSTIC_QUERY_NAMES`). The value of every other
parameter is replaced with `REDACTED`, including unknown or free-form names
such as `q`. A parameter whose name looks sensitive (for example `token`,
`key`, `api_key`, `auth`, `session`, `secret`, `sig`, `signature`,
`password`, or `credential`) is always redacted, even when its value is
itself a URL. Parameters separated by `;` are treated like those separated
by `&`. Nested URLs such as the YouTube oEmbed `url=` parameter are redacted
recursively, at most two levels deep; a deeper nested URL that carries a
query, fragment, or credentials is replaced with `REDACTED`. Credentials in
the URL (`user:password@host`) and bare fragments are replaced with
`REDACTED`; fragments written as parameters, such as `#page=3`, follow the
same allowlist. A non-empty query piece with no name, and `;name=value`
matrix parameters in the path, are redacted too. Other path segments are not
redacted. Affiliate checks run on the
original URLs before redaction.
