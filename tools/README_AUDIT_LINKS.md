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
The manual-only GitHub Actions workflow is also offline: it never passes
`--live` or `--online`, whatever its `offline` input is set to (the input
defaults to `false`, and `--offline` is passed only when it is `true`).
Because offline is the CLI default, every workflow run is offline. Live
workflow runs stay disabled until the owner approves live
checks and sets rate limits and a total time budget; until then, keep audits offline.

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
Deprecated IPv6 site-local addresses (`fec0::/10`) are rejected even though
Python reports them as global. Live checks remain disabled.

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
to that descriptor, flushed, and given mode `0600` (owner read/write only) with `os.fchmod` on the
open file descriptor (never by path name). The previous reports are copied
aside first; then each new report is moved into place with `os.replace`
relative to the descriptor.

Failure behavior, stated with its limits:

- If writing fails before any report is moved into place, the previous
  report files are left unchanged and the temporary files are removed.
- If the second replace fails after the first succeeded, the first report is
  rolled back to its previous state (or removed if it did not exist before),
  so the `.md` and `.json` reports are not left as a mix of old and new
  files.
- If that rollback itself fails, the saved copy of the previous report is
  kept as `.audit-links.md.recovery.<random>` or
  `.audit-links.json.recovery.<random>` (mode `0600`) instead of being
  deleted, so it can be restored by hand. In that case the pair can be left
  as a mix of old and new files, and the error is reported (exit 2).
- Recovery files get a new random suffix each time and are created without
  replacing an existing file, so a recovery file left by an earlier failed
  run is never overwritten. If a recovery file cannot be created, the copy
  stays under its private `.audit-links.<ext>.bak.<random>.tmp` name.
- If the directory sync after both reports were moved into place fails, the
  new reports may already be visible but it is uncertain what is durable.
  The write is reported as failed (exit 2), and the copies of the previous
  reports are kept as recovery files rather than deleted.
- Recovery files are not removed automatically; review and delete them by
  hand once the reports are restored or no longer needed.

These steps do not make the pair crash-safe or power-loss-safe. Temporary
report files are closed as soon as they are written, so repeated writes do
not leak file descriptors. If checking the `posters` directory fails for any
reason other than it not existing (for example a permission error), the
write is refused.

**Concurrent runs are not supported.** Two audits writing to the same output
directory at the same time can interleave replacements, mix report pairs, or
have one run's rollback overwrite the other run's report. Use a separate,
dedicated output directory for each run, and do not run audits in parallel
against the same directory.

URLs in reports are redacted with an allowlist, on the safest path: in both
`audit-links.md` and `audit-links.json`, in `url`, in `final_url`, and in
URLs inside `detail` (absolute `https://...` and protocol-relative
`//host/...` URLs, plus relative paths such as `posters/...`).

- **Fragment first.** The fragment starts at the first `#`, even when a
  `?` comes after it, so `#TEST-MARK?token=abc` is treated as a fragment.
  Inside a fragment, `?` is treated as a separator, so the part before it is
  classified on its own.
- **Parameter names.** A parameter name is kept only if it is a diagnostic
  name (listed in `DIAGNOSTIC_QUERY_NAMES`), a sensitive name (whose value is
  redacted anyway), or a plain lowercase word of at most 20 characters. Any
  other name, such as a secret pasted where a name belongs
  (`?TEST-MARK=1`), is replaced, together with its value, with `REDACTED`.
  A name whose decoded form contains a known credential prefix is also
  replaced as a whole, even if it contains a sensitive word such as `key`.
  A name that contains a sensitive word but is not a conventional sensitive
  name (for example `secret-TEST-MARK` or `key_TEST-MARK`) may carry a secret
  in the name itself, so the whole parameter is replaced with `REDACTED`.
  Conventional sensitive names such as `token`, `api_key`, `access_token`,
  `session`, `signature` and `X-Amz-Signature` are kept, with their values
  redacted.
- **Values under allowed names are checked too.** A value under a diagnostic
  name is kept only if its decoded form fully matches the recognized shape
  for that name (`DIAGNOSTIC_VALUE_SHAPES`, or the generic shapes in
  `_GENERIC_DIAGNOSTIC_VALUE`). For example, `v` must be an 11-character
  YouTube video id or `lg`, `tag` must be an Amazon tag ending in `-20`,
  `t` must be a start offset in seconds or `con`, and most other names
  accept digits, lowercase words, or a few catalog id shapes such as
  `CH045`, `T1_60` and `ART002010496`. Anything else, such as
  `?v=TEST-MARK`, is replaced with `REDACTED`.
  A value that matches its shape is still replaced with `REDACTED` when it
  contains a known credential prefix (for example `ghp_`, `github_pat_`,
  `sk_live_`, `xoxb-`), when it looks like a hex or opaque token, or when a
  path segment inside it looks secret-like (for example
  `?file=/reset/TEST-MARK`).
  It is also replaced when it is uppercase token-shaped, that is,
  uppercase/digit groups joined by `-` or `_`, such as `?v=TEST-MARK12`,
  `?list=TEST-MARK-ABC` or `?tag=TEST-MARK-20`. The exceptions are the
  Amazon placeholder tag `YOURTAG-20` (any case) and short catalog ids such
  as `T1_60`. An uppercase YouTube video id with a `-` or `_`, such as
  `YENUNSKOQ-M`, has the same shape and is redacted too. Limit: a mixed-case
  value that fits an allowed shape, such as an 11-character YouTube id
  shape, cannot be told apart from a mixed-case token of the same shape, so
  it is kept. This is a heuristic, not a secret-management boundary.
- The value of every parameter whose name is not on the allowlist is
  replaced with `REDACTED`, including unknown or free-form names such as
  `q`. A parameter whose name looks sensitive (for example `token`,
  `key`, `api_key`, `auth`, `session`, `secret`, `sig`, `signature`,
  `password`, or `credential`) is always redacted, even when its value is
  itself a URL. Parameters separated by `;` are treated like those separated
  by `&`. A non-empty query piece with no name is redacted.
- Nested URLs such as the YouTube oEmbed `url=` parameter are redacted
  recursively, at most two levels deep; a deeper nested URL is replaced as a
  whole with `REDACTED`.
  This also applies to nested URLs in `;` matrix parameters, including
  nested URLs written with raw slashes, and the depth is counted across both
  kinds of nesting. A nested value is decoded only until it looks like a
  URL, so separators that belong to the nested URL are not mistaken for
  outer separators.
- A path segment that contains an encoded slash (`%2F`) is also checked
  subsegment by subsegment after decoding, so `reset%2FTEST-MARK` is
  redacted like `reset/TEST-MARK`.
- Surrounding whitespace does not hide a URL from redaction, so credentials
  in ` https://user:password@host/` are still replaced.
- When a URL cannot be parsed, the report detail gives a fixed reason and
  never quotes the parser's own error text, which can include credentials.
- Root-relative paths such as `/reset/TEST-MARK`, in `url`, `final_url` or
  `detail`, are redacted like relative paths such as `reset/TEST-MARK`.
- Credentials in the URL (`user:password@host`) and bare fragments are
  replaced with `REDACTED`; fragments written as parameters, such as
  `#page=3`, follow the same rules as query parameters.
- **Path segments.** `;name=value` matrix parameters in the path follow the
  query rules. A path segment is also replaced with `REDACTED` when its
  decoded form looks like a secret or token: it starts with a known
  credential prefix (`ghp_`, `github_pat_`, `sk_live_`, `xoxb-`, `AKIA`,
  `ASIA`, or a JWT starting `eyJ`); it is a hexadecimal string of 20 or more
  characters; it has no lowercase letter, contains an uppercase letter, and
  joins uppercase/digit groups with `-` or `_` without starting with a
  digit (for example `TEST-MARK`); or it contains an unbroken run of 24 or
  more letters, digits, `-` or `_` that mixes uppercase, lowercase and
  digits and contains no readable word of four or more letters. Ordinary
  slugs, numeric ids and readable file names are kept. This is a heuristic:
  a short or word-like secret in a path can still be missed, so reports
  should be treated as private.

Affiliate checks run on the
original URLs before redaction.
