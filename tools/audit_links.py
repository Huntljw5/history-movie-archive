#!/usr/bin/env python3
"""Read-only catalog link, poster, and affiliate audit."""

import argparse
import ctypes
import ctypes.util
from functools import lru_cache
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import ssl
import sys
from urllib.parse import parse_qsl, quote, unquote_plus, urljoin, urlsplit


ROOT = Path(__file__).resolve().parent.parent
MAX_BODY = 65536
MAX_REDIRECTS = 5
TIMEOUT = 10
USER_AGENT = "HistoryMovieArchive-LinkAuditor/1.0 (read-only; manual audit)"
SEVERITIES = ("FAIL", "WARNING", "KNOWN EXCEPTION", "INFO")
AMAZON_HOSTS = {
    "amazon.com", "amazon.co.uk", "amazon.ca", "amazon.com.au", "amazon.de",
    "amazon.fr", "amazon.it", "amazon.es", "amazon.co.jp", "amazon.in",
    "amazon.com.mx", "amazon.com.br", "amazon.nl", "amazon.se", "amazon.pl",
    "amazon.sg", "amazon.ae", "amazon.sa", "amazon.com.tr", "amazon.eg",
}
AMAZON_SHORT_HOSTS = {"amzn.to", "amzn.com", "a.co"}
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be"}
YOUTUBE_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
# Poster paths must name an image file inside the site's poster directory.
POSTER_DIR = "posters"
POSTER_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
PLACEHOLDER_TAG = "yourtag-20"


def amazon_store_host(host):
    return any(host == domain or host.endswith("." + domain)
               for domain in AMAZON_HOSTS | AMAZON_SHORT_HOSTS)


def pairs_no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f"non-standard JSON constant: {value}")


def load_catalog(path, key):
    with path.open(encoding="utf-8") as stream:
        data = json.load(stream, object_pairs_hook=pairs_no_duplicates,
                         parse_constant=reject_constant)
    if not isinstance(data, dict) or not isinstance(data.get(key), list):
        raise ValueError(f"{path}: expected an object with a {key} array")
    if any(not isinstance(item, dict) for item in data[key]):
        raise ValueError(f"{path}: {key} must contain objects")
    return data[key]


def parse_url(url):
    try:
        parsed = urlsplit(url)
        if (parsed.scheme.lower() not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or any(ord(c) <= 32 or ord(c) == 127 for c in url)):
            raise ValueError("expected an absolute HTTP(S) URL without credentials or whitespace")
        host = parsed.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        # parsed.port is None when no port is given; an explicit :0 must not fall back to the default.
        explicit_port = parsed.port
        if explicit_port is None and parsed.netloc.rpartition("@")[2].endswith(":"):
            raise ValueError("empty port")
        port = (443 if parsed.scheme.lower() == "https" else 80) if explicit_port is None else explicit_port
        if not host or not 1 <= port <= 65535:
            raise ValueError("invalid host or port")
        return parsed, host, port
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"invalid URL: {exc}") from exc


def syntax_problem(url, trailer=False):
    """Local-only URL syntax check used in both offline and online modes.

    Returns None when the URL is syntactically acceptable, otherwise a reason.
    A syntactically valid URL is not thereby verified as reachable or live.
    """
    try:
        parsed, host, _ = parse_url(url)
    except ValueError as exc:
        return str(exc)
    if trailer:
        if host not in YOUTUBE_HOSTS:
            return "trailer is not a YouTube URL"
        video_ids = [value for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key == "v"]
        parts = [part for part in parsed.path.split("/") if part]
        if host in {"youtu.be", "www.youtu.be"}:
            shaped = len(parts) == 1 and not video_ids
            video_id = parts[0] if shaped else ""
        elif parsed.path.rstrip("/") == "/watch":
            shaped = len(video_ids) == 1
            video_id = video_ids[0] if shaped else ""
        elif len(parts) == 2 and parts[0] in {"embed", "shorts", "v"}:
            shaped = not video_ids
            video_id = parts[1]
        else:
            shaped, video_id = False, ""
        if not shaped or not YOUTUBE_VIDEO_ID.fullmatch(video_id):
            return "trailer is not a recognized YouTube video URL"
    return None


def check_poster(root, poster):
    """Validate a poster_local value. Returns (classification, detail)."""
    if poster is None:
        return "missing_poster", "poster_local is missing"
    if not isinstance(poster, str):
        raise ValueError("poster_local must be a string")
    if not poster.strip():
        return "missing_poster", "poster_local is empty"
    if "\\" in poster or poster.startswith("/") or Path(poster).is_absolute():
        return "missing_poster", "poster path must be a relative path inside the repository"
    parts = poster.split("/")
    if ".." in parts:
        return "missing_poster", "poster path escapes the repository"
    if len(parts) < 2 or parts[0] != POSTER_DIR or any(part in ("", ".") for part in parts):
        return "invalid_poster", f"poster path is not inside the {POSTER_DIR}/ directory"
    if Path(poster).suffix.lower() not in POSTER_EXTENSIONS:
        return "invalid_poster", "poster path is not an image file (" + ", ".join(sorted(POSTER_EXTENSIONS)) + ")"
    root_resolved = root.resolve()
    poster_root = (root_resolved / POSTER_DIR).resolve()
    resolved = (root / poster).resolve()
    if (not poster_root.is_relative_to(root_resolved) or not resolved.is_relative_to(poster_root)
            or not resolved.is_relative_to(root_resolved)):
        return "missing_poster", "poster path resolves outside the poster directory"
    if not resolved.is_file():
        return "missing_poster", "poster file is missing"
    if not is_image_file(resolved):
        return "invalid_poster", "poster file is not a recognized image"
    return "ok", "poster exists"


def is_image_file(path):
    try:
        with path.open("rb") as stream:
            head = stream.read(12)
    except OSError:
        return False
    return (head.startswith(b"\xff\xd8\xff") or head.startswith(b"\x89PNG\r\n\x1a\n")
            or head[:6] in (b"GIF87a", b"GIF89a")
            or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"))


def public_addresses(host, port, resolver=socket.getaddrinfo):
    addresses = []
    for result in resolver(host, port, type=socket.SOCK_STREAM):
        address = result[4][0].split("%")[0]
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise ValueError("host resolves to a non-public address")
        addresses.append(address)
    if not addresses:
        raise OSError("host has no addresses")
    return sorted(set(addresses))


@lru_cache(maxsize=1024)
def registrable_domain(host):
    # libpsl supplies the public suffix list on common Linux distributions.
    # Without it, compare exact hosts rather than guess across public suffixes.
    name = ctypes.util.find_library("psl")
    if name:
        try:
            lib = ctypes.CDLL(name)
            lib.psl_builtin.restype = ctypes.c_void_p
            lib.psl_registrable_domain.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.psl_registrable_domain.restype = ctypes.c_char_p
            result = lib.psl_registrable_domain(lib.psl_builtin(), host.encode("ascii"))
            if result:
                return result.decode("ascii")
        except (OSError, AttributeError):
            pass
    return host.removeprefix("www.")


def ip_literal(host):
    """Return the canonical form of an IP-literal host, or None for a name."""
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return str(ip)


def domain_key(host):
    """Key used to decide whether a redirect stayed on the same site.

    IP-address literals are compared exactly (after canonicalization), before
    any public-suffix lookup: with libpsl, 1.1.1.1 and 8.8.1.1 would otherwise
    both map to the key "1.1". An IP literal never matches a host name.
    """
    ip = ip_literal(host)
    if ip is not None:
        return ("ip", ip)
    return ("name", registrable_domain(host))


def redirect_target_problem(target, expected):
    """Inspect a redirect Location without contacting it.

    Returns (classification, detail) when the redirect must stop here, else None.
    """
    try:
        _, host, _ = parse_url(target)
    except ValueError as exc:
        return "malformed", str(exc)
    if domain_key(host) != expected:
        return "redirect_cross_domain", "redirect left the expected registrable domain"
    return None


def request(url, host, port, addresses):
    parsed = urlsplit(url)
    cls = http.client.HTTPSConnection if parsed.scheme.lower() == "https" else http.client.HTTPConnection
    kwargs = {"timeout": TIMEOUT}
    if cls is http.client.HTTPSConnection:
        kwargs["context"] = ssl.create_default_context()
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    last_error = None
    # Try every validated address in turn (for example when an IPv6 address is
    # unreachable on an IPv4-only host), retaining the original host for TLS and Host.
    for address in addresses:
        connection = cls(host, port, **kwargs)
        connection._create_connection = lambda _address, timeout, source_address=None, address=address: socket.create_connection(
            (address, port), timeout, source_address)
        received = False
        try:
            connection.request("GET", path, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/json;q=0.9,*/*;q=0.1"})
            response = connection.getresponse()
            received = True
            status = response.status
            headers = dict((k.lower(), v) for k, v in response.getheaders())
            # Bodies are only inspected for successful responses. Redirects and
            # error statuses are decided from the status line and headers, so a
            # stalled or truncated body must not discard an already-known status.
            body = response.read(MAX_BODY) if 200 <= status < 300 else b""
            return status, headers, body
        except (OSError, http.client.HTTPException) as exc:
            if received:
                raise
            last_error = exc
        finally:
            connection.close()
    if last_error is not None:
        raise last_error
    raise OSError("host has no addresses")


BOT_WALL_MARKERS = (b"verify you are human", b"checking your browser", b"access denied",
                    b"are you a robot", b"cf-challenge", b"challenge-platform", b"cf-browser-verification")
# Captcha words only count as a bot wall when they appear in the page title or a
# visible challenge prompt; an ordinary article may embed a reCAPTCHA widget or script.
CAPTCHA_PROMPT = re.compile(
    rb"(?:complete|solve|enter|fill in|pass|verify)\s+(?:the\s+|this\s+)?(?:re)?captcha"
    rb"|(?:re)?captcha\s+(?:challenge|verification|required|test)")
TITLE = re.compile(rb"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def looks_like_bot_wall(text):
    if any(marker in text for marker in BOT_WALL_MARKERS):
        return True
    if CAPTCHA_PROMPT.search(text):
        return True
    match = TITLE.search(text)
    return bool(match and b"captcha" in match.group(1))


def oembed_problem(body):
    """Return None for a valid oEmbed video response, otherwise a reason."""
    try:
        payload = json.loads(body.decode("utf-8"), object_pairs_hook=pairs_no_duplicates,
                             parse_constant=reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        return "YouTube oEmbed returned HTTP success without valid JSON; trailer availability unverified"
    if not isinstance(payload, dict) or payload.get("type") != "video":
        return "YouTube oEmbed returned HTTP success without video metadata; trailer availability unverified"
    if not any(isinstance(payload.get(key), str) and payload[key].strip() for key in ("html", "title")):
        return "YouTube oEmbed returned HTTP success without video metadata; trailer availability unverified"
    return None


def check_network(url, trailer=False, transport=request, resolver=socket.getaddrinfo):
    try:
        _, original_host, _ = parse_url(url)
        if amazon_store_host(original_host):
            return "skipped", None, None, "Amazon store URLs are never fetched"
        if trailer:
            problem = syntax_problem(url, trailer=True)
            if problem:
                return "malformed", None, None, problem
        current = ("https://www.youtube.com/oembed?url=" + quote(url, safe="") + "&format=json") if trailer else url
        expected = None
        seen = set()
        redirected = False
        for hop in range(MAX_REDIRECTS + 1):
            parsed, host, port = parse_url(current)
            if current in seen:
                return "transient", current, None, "redirect loop"
            seen.add(current)
            # Compare domains before resolving, so a cross-domain redirect is
            # reported even when the target's DNS lookup fails. The target is
            # never contacted, so the IP guards are not needed for it.
            domain = domain_key(host)
            if expected is None:
                expected = domain
            elif domain != expected:
                return "redirect_cross_domain", current, None, "redirect left the expected registrable domain"
            addresses = public_addresses(host, port, resolver)
            status, headers, body = transport(current, host, port, addresses)
            if status in (301, 302, 303, 307, 308):
                location = headers.get("location")
                if not location:
                    return "malformed", current, status, "redirect has no Location"
                target = urljoin(current, location)
                # Inspect the destination before applying the hop limit, so a
                # redirect past the limit to another domain is still reported as
                # redirect_cross_domain (FAIL) rather than transient (WARNING).
                # The destination is not contacted here.
                problem = redirect_target_problem(target, expected)
                if problem:
                    return problem[0], target, status, problem[1]
                if hop == MAX_REDIRECTS:
                    return "transient", current, status, "redirect hop limit exceeded"
                current = target
                redirected = True
                continue
            if trailer and status == 404:
                return "dead_404_410", current, status, "YouTube oEmbed reports the trailer as not found"
            if trailer and status in (400, 401, 403):
                return ("unknown_or_blocked", current, status,
                        "YouTube oEmbed returned an invalid-request or access/policy response; trailer availability unverified")
            if status in (404, 410):
                return "dead_404_410", current, status, "HTTP resource not found or gone"
            if status in (401, 403, 429):
                return "blocked", current, status, "HTTP access blocked or rate-limited"
            if status >= 500 or status == 408:
                return "transient", current, status, "HTTP server error or timeout"
            if not 200 <= status < 300:
                return "malformed", current, status, "unexpected HTTP status"
            text = body.lower()
            if any(marker in text for marker in (b"this domain is for sale", b"buy this domain", b"domain parking", b"this domain has expired")):
                return "redirect_cross_domain", current, status, "possible parked or sale domain"
            if looks_like_bot_wall(text):
                return "blocked", current, status, "possible bot wall"
            if trailer:
                problem = oembed_problem(body)
                if problem:
                    return "unknown_or_blocked", current, status, problem
            return ("redirect_same_domain" if redirected else "ok"), current, status, "HTTP response received"
    except ValueError as exc:
        return "malformed", locals().get("current", url), None, str(exc)
    except (OSError, http.client.HTTPException, UnicodeError) as exc:
        return "transient", locals().get("current", url), None, type(exc).__name__


RETIRED_TAG = "happyhousew0c-20"


def raw_query(url):
    """Best-effort query string, even when the URL fails syntax validation."""
    try:
        return urlsplit(url).query
    except ValueError:
        pass
    # urlsplit rejects some malformed authorities (for example an unclosed
    # IPv6 bracket); fall back to splitting the text directly.
    rest = url.partition("?")[2]
    return rest.partition("#")[0]


def has_retired_tag(url):
    if not isinstance(url, str):
        return False
    query = raw_query(url)
    tags = [value for key, value in parse_qsl(query, keep_blank_values=True) if key.lower() == "tag"]
    if any(tag.lower() == RETIRED_TAG for tag in tags):
        return True
    # Also catch a retired tag hidden behind a stray ";" or an undecodable
    # query, which parse_qsl would not split into a tag parameter.
    for piece in re.split(r"[&;]", query):
        key, sep, value = piece.partition("=")
        if sep and unquote_plus(key).lower() == "tag" and unquote_plus(value).lower() == RETIRED_TAG:
            return True
    return False


def affiliate(url, strict):
    # A retired tag is a FAIL wherever it appears, so look for it (decoded and
    # case-insensitively) before URL syntax validation, which would otherwise
    # turn a malformed URL carrying the retired tag into a WARNING.
    if has_retired_tag(url):
        return "FAIL", "affiliate_retired", "retired affiliate tag"
    try:
        parsed, host, _ = parse_url(url)
        tags = [value for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key.lower() == "tag"]
        # A retired tag is a FAIL wherever it appears, so check it before the
        # non-Amazon-host warning, which would otherwise mask it.
        if any(tag.lower() == "happyhousew0c-20" for tag in tags):
            return "FAIL", "affiliate_retired", "retired affiliate tag"
        if not amazon_store_host(host):
            return "WARNING", "malformed", "affiliate URL is not on a recognized Amazon host"
        if len(tags) != 1:
            return "WARNING", "affiliate_drift", "expected exactly one tag parameter"
        if tags[0].lower() == PLACEHOLDER_TAG:
            return ("FAIL" if strict else "KNOWN EXCEPTION"), "affiliate_placeholder", "KNOWN EXCEPTION [affiliate-placeholder]: unresolved owner decision"
        return "WARNING", "affiliate_drift", "unexpected affiliate tag"
    except ValueError as exc:
        return "WARNING", "malformed", str(exc)


REDACTED = "REDACTED"
# Reports keep only the values of known diagnostic query parameters (an
# allowlist). The value of every other parameter, including names that merely
# look harmless, is replaced with REDACTED, so a secret under an unknown or
# free-form name (for example "q") never reaches a report. Names that look
# sensitive are always redacted, even if they were ever added to the allowlist.
SENSITIVE_QUERY_NAME = re.compile(
    r"token|key|auth|sess|secret|sig|passw|pwd|cred|cookie|jwt|bearer|nonce|otp"
    r"|ticket|oauth|saml|csrf|xsrf|sid",
    re.IGNORECASE)
# Diagnostic parameters seen in the catalog (affiliate "tag", YouTube "v" and
# "t", page anchors, utm_* campaign labels, and similar) plus the oEmbed
# "url"/"format" parameters. "url" is not emitted as-is: a nested URL is
# redacted recursively, and any other value under "url" is redacted.
DIAGNOSTIC_QUERY_NAMES = frozenset({
    "v", "t", "tag", "format", "url", "feature", "list", "index",
    "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
    "id", "cxt", "lang", "review", "pageid", "entry", "reviewcat", "inline",
    "width", "login", "film", "dl", "f", "page", "ps", "cid", "lid",
    "arti_id", "blbdcomcd", "mode", "pagerowsize", "seq", "articleid",
    "pageindex", "licensetype", "file",
})
# Nested URLs (oEmbed ?url=) are followed at most this many levels deep.
MAX_NESTED_URL_DEPTH = 2
URL_IN_TEXT = re.compile(r"https?://[^\s\`<>\"']+", re.IGNORECASE)
_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*:)(.*)$", re.DOTALL)
_NESTED_SCHEME = re.compile(r"^(?:https?:)?//", re.IGNORECASE)


def _fully_unquote(text, rounds=3):
    """Decode percent-encoding a few times, so double-encoded names and nested
    URLs are classified by what they decode to. Used for decisions only."""
    for _ in range(rounds):
        decoded = unquote_plus(text)
        if decoded == text:
            break
        text = decoded
    return text


def _split_fragment(text):
    head, sep, fragment = text.partition("#")
    return head, sep, fragment


def _redact_base(base):
    """Redact credentials (userinfo) in the authority of a URL without a query."""
    match = _SCHEME.match(base)
    if not match or not match.group(2).startswith("//"):
        return base
    scheme, rest = match.group(1), match.group(2)[2:]
    cuts = [i for i in (rest.find("/"), rest.find("?"), rest.find("#")) if i != -1]
    end = min(cuts) if cuts else len(rest)
    authority, tail = rest[:end], rest[end:]
    if "@" in authority:
        authority = REDACTED + "@" + authority.rsplit("@", 1)[1]
    # A ";name=value" matrix parameter in the path has no query marker, so it
    # is redacted with the same query rules.
    slash = tail.find("/")
    if slash != -1 and ";" in tail:
        tail = tail[:slash] + _redact_matrix(tail[slash:])
    return scheme + "//" + authority + tail


def _redact_matrix(path):
    head, sep, tail = path.partition(";")
    if not sep:
        return path
    return head + sep + redact_query(tail)


def _looks_like_nested_url(value):
    return bool(_NESTED_SCHEME.match(_fully_unquote(value).strip()))


def _redact_nested(key, sep, value, depth):
    nested = _fully_unquote(value)
    if nested.startswith("//"):
        nested = "https:" + nested
    if depth >= MAX_NESTED_URL_DEPTH:
        # Fail closed: too deep to inspect, so drop the nested value unless it
        # carries nothing that could hide a secret.
        if not any(ch in nested for ch in "?#@") and ";" not in nested:
            return key + sep + value
        return key + sep + REDACTED
    redacted = redact_url(nested, depth + 1)
    if redacted == nested:
        return key + sep + value
    if nested == value:
        return key + sep + redacted
    # Re-encode to the same depth the nested URL had.
    encoded = redacted
    for _ in range(3):
        if unquote_plus(value) == value:
            break
        encoded = quote(encoded, safe="")
        value = unquote_plus(value)
    return key + sep + encoded


def redact_query(query, depth=0):
    pieces = []
    # ";" separates parameters in some URLs, so split on it as well as "&".
    for piece in re.split(r"([&;])", query):
        if piece in ("&", ";"):
            pieces.append(piece)
            continue
        key, sep, value = piece.partition("=")
        if not sep:
            # A bare query piece has no name to classify it, so a non-empty one
            # (for example "?v=abc;SECRET" or "?SECRET") is redacted. Empty
            # pieces, such as a trailing ";", are kept.
            pieces.append(REDACTED if piece else piece)
            continue
        if value == "":
            pieces.append(piece)
            continue
        name = _fully_unquote(key).strip().lower()
        # A sensitive name is redacted first, whatever its value looks like
        # (including a nested URL such as ?token=https%3A%2F%2F...).
        if SENSITIVE_QUERY_NAME.search(name):
            pieces.append(key + sep + REDACTED)
        elif name not in DIAGNOSTIC_QUERY_NAMES:
            pieces.append(key + sep + REDACTED)
        elif _looks_like_nested_url(value):
            pieces.append(_redact_nested(key, sep, value, depth))
        elif name == "url":
            # "url" is diagnostic only as a nested-URL carrier.
            pieces.append(key + sep + REDACTED)
        else:
            pieces.append(piece)
    return "".join(pieces)


def _redact_fragment(fragment, depth):
    if fragment == "":
        return fragment
    if "=" in _fully_unquote(fragment) or "&" in fragment or ";" in fragment.strip(";"):
        return redact_query(fragment, depth)
    # A bare fragment (for example an implicit-flow access token) is opaque.
    return REDACTED


def redact_url(url, depth=0):
    """Return url with credentials, non-allowlisted query values and opaque fragments redacted."""
    if not isinstance(url, str):
        return url
    base, sep, rest = url.partition("?")
    if not sep:
        base, hash_sep, fragment = _split_fragment(url)
        return _redact_base(base) + hash_sep + _redact_fragment(fragment, depth)
    query, hash_sep, fragment = _split_fragment(rest)
    return (_redact_base(base) + "?" + redact_query(query, depth)
            + hash_sep + _redact_fragment(fragment, depth))


def redact_text(text):
    if not isinstance(text, str):
        return text
    return URL_IN_TEXT.sub(lambda m: redact_url(m.group(0)), text)


def redacted_finding(item):
    result = dict(item)
    for key in ("url", "final_url"):
        result[key] = redact_url(result.get(key))
    result["detail"] = redact_text(result.get("detail"))
    return result


def finding(severity, source, film_id, field, url, classification, detail, final_url=None, status_code=None):
    return dict(severity=severity, source_file=source, film_id=str(film_id), field=field,
                url=url, final_url=final_url, status_code=status_code,
                classification=classification, detail=detail)


def audit(root, catalogs, offline=False, strict=False, transport=request, resolver=socket.getaddrinfo):
    findings = []
    # Cache network results per audit by URL and trailer-check mode, so a URL
    # cited by several films or fields is requested once. Every field still
    # gets its own finding.
    cache = {}
    for source, records in catalogs:
        for record in records:
            film_id = record.get("film_id", "")
            poster = record.get("poster_local")
            try:
                classification, detail = check_poster(root, poster)
            except ValueError as exc:
                raise ValueError(f"{source}: {exc}") from exc
            findings.append(finding("INFO" if classification == "ok" else "FAIL", source, film_id, "poster_local",
                                    poster if isinstance(poster, str) else "", classification, detail))
            for field in ("book_amazon_url", "amazon_bluray_url"):
                url = record.get(field)
                if url:
                    if not isinstance(url, str):
                        raise ValueError(f"{source}: {field} must be a string")
                    severity, classification, detail = affiliate(url, strict)
                    findings.append(finding(severity, source, film_id, field, url, classification, detail))
            sources = record.get("accuracy_source", "")
            if not isinstance(sources, str):
                raise ValueError(f"{source}: accuracy_source must be a string")
            source_list = record.get("sources", [])
            if not isinstance(source_list, list) or any(not isinstance(x, str) for x in source_list):
                raise ValueError(f"{source}: sources must be an array of strings")
            urls = [("accuracy_source", x.strip()) for x in sources.split(";") if x.strip()]
            urls += [("sources", x.strip()) for x in source_list if x.strip()]
            trailer = record.get("trailer_url", "")
            if not isinstance(trailer, str):
                raise ValueError(f"{source}: trailer_url must be a string")
            if trailer:
                urls.append(("trailer_url", trailer))
            for field, url in urls:
                problem = syntax_problem(url, field == "trailer_url")
                if problem:
                    classification, final, code, detail = "malformed", None, None, problem
                elif offline and amazon_store_host(parse_url(url)[1]):
                    classification, final, code, detail = "skipped", None, None, "Amazon store URLs are never fetched"
                elif offline:
                    classification, final, code, detail = "skipped", None, None, "offline mode: syntax ok, network check omitted (not verified)"
                else:
                    key = (url, field == "trailer_url")
                    if key not in cache:
                        cache[key] = check_network(url, field == "trailer_url", transport, resolver)
                    classification, final, code, detail = cache[key]
                severity = ("FAIL" if classification in ("dead_404_410", "redirect_cross_domain") else
                            "WARNING" if classification in ("blocked", "transient", "malformed", "unknown_or_blocked") else "INFO")
                findings.append(finding(severity, source, film_id, field, url, classification, detail, final, code))
    return sorted(findings, key=lambda x: (SEVERITIES.index(x["severity"]), x["source_file"], x["film_id"], x["field"], x["url"]))


def reports(findings, checked_at=None):
    counts = {severity: sum(x["severity"] == severity for x in findings) for severity in SEVERITIES}
    # Reports are shareable artifacts, so query values are redacted in both
    # the Markdown and JSON output (url, final_url, and URLs inside detail).
    findings = [redacted_finding(x) for x in findings]
    payload = {"counts": counts, "findings": findings}
    if checked_at is not None:
        payload["checked_at"] = checked_at
    lines = ["# Link health audit", "", "## Summary", ""]
    lines += [f"- {severity}: {counts[severity]}" for severity in SEVERITIES]
    placeholders = sum(x["classification"] == "affiliate_placeholder" for x in findings)
    lines += [f"- KNOWN EXCEPTION [affiliate-placeholder]: {placeholders}", ""]
    if checked_at is not None:
        lines += [f"Checked at: {checked_at}", ""]
    for severity in SEVERITIES:
        lines += [f"## {severity}", ""]
        for item in findings:
            if item["severity"] == severity:
                # Inline code prevents ordinary URL punctuation from changing the report layout.
                value = lambda text: str(text).replace("`", "'").replace("\n", " ").replace("\r", " ")
                lines.append(f"- `{value(item['source_file'])}` / `{value(item['film_id'])}` / `{value(item['field'])}`: "
                             f"**{value(item['classification'])}** — {value(item['detail'])} — `{value(item['url'])}`")
        lines.append("")
    return ("\n".join(lines) + "\n", json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


REPORT_NAMES = ("audit-links.md", "audit-links.json")
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _stat_at(dir_fd, name):
    try:
        return os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _same_file(info, other):
    return info is not None and other is not None and (info.st_dev, info.st_ino) == (other.st_dev, other.st_ino)


def _inside_posters(fd, posters_root):
    posters = _posters_info(posters_root)
    if posters is None:
        return False
    probe = fd
    opened = []
    try:
        for _ in range(256):
            info = os.fstat(probe)
            if _same_file(info, posters):
                return True
            up = os.open("..", DIR_FLAGS, dir_fd=probe)
            opened.append(up)
            if _same_file(os.fstat(up), info):
                return False
            probe = up
        return True  # too deep to prove it is outside posters: fail closed
    finally:
        for up in opened:
            os.close(up)


def _lexical_parts(output_dir):
    """Absolute path components of output_dir without resolving ".." or symlinks."""
    raw = os.fspath(output_dir)
    if isinstance(raw, bytes):
        raw = os.fsdecode(raw)
    if not os.path.isabs(raw):
        raw = os.getcwd() + os.sep + raw
    return ["/"] + [part for part in raw.split(os.sep) if part not in ("", ".")]


def _posters_info(posters_root):
    if posters_root is None:
        return None
    try:
        return os.stat(posters_root)
    except OSError:
        return None


def _open_output_dir(output_dir, posters_root=None):
    """Open (creating if needed) the output directory component by component.

    Every component is opened relative to its parent's descriptor with
    O_DIRECTORY | O_NOFOLLOW, so no symlinked directory on the path is
    followed and the returned descriptor pins the directory that is used.
    The path is split as given, without collapsing ".." first, so a ".."
    after a symlink cannot erase that symlink from the walk: the symlink is
    still opened with O_NOFOLLOW and refused. The directory finally reached is
    checked by the caller, so ".." cannot land the reports inside posters.
    """
    parts = _lexical_parts(output_dir)
    fd = os.open(parts[0], os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
    try:
        for part in parts[1:]:
            try:
                next_fd = os.open(part, DIR_FLAGS, dir_fd=fd)
            except FileNotFoundError:
                if part == "..":
                    raise
                if _inside_posters(fd, posters_root):
                    raise ValueError("output directory must not be inside posters")
                try:
                    os.mkdir(part, 0o755, dir_fd=fd)
                except FileExistsError:
                    pass
                next_fd = os.open(part, DIR_FLAGS, dir_fd=fd)
            except OSError as exc:
                info = _stat_at(fd, part)
                if info is not None and stat.S_ISLNK(info.st_mode):
                    raise ValueError(f"unsafe output directory: {output_dir} (symlinked path component)") from exc
                raise
            os.close(fd)
            fd = next_fd
    except BaseException:
        os.close(fd)
        raise
    return fd


def _check_destination(dir_fd, name, inputs, input_infos):
    info = _stat_at(dir_fd, name)
    if info is None:
        return None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"unsafe output path: {name}")
    if any(_same_file(info, other) for other in input_infos):
        raise ValueError(f"output aliases input: {name}")
    return info


def _create_temp(dir_fd, prefix, content=None, source_fd_name=None):
    for _ in range(100):
        name = f"{prefix}{secrets.token_hex(8)}.tmp"
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
                         0o600, dir_fd=dir_fd)
        except FileExistsError:
            continue
        try:
            if source_fd_name is not None:
                src = os.open(source_fd_name, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), dir_fd=dir_fd)
                try:
                    while True:
                        chunk = os.read(src, 1 << 16)
                        if not chunk:
                            break
                        _write_all(fd, chunk)
                finally:
                    os.close(src)
            else:
                _write_all(fd, content.encode("utf-8"))
                # Permissions are set on the open descriptor, never by path name.
                os.fchmod(fd, 0o644)
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            _unlink_at(dir_fd, name)
            raise
        return name, fd
    raise OSError("could not create a temporary report file")


def _write_all(fd, data):
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _unlink_at(dir_fd, name):
    try:
        os.unlink(name, dir_fd=dir_fd)
    except FileNotFoundError:
        pass


def write_reports(output_dir, root, inputs, contents):
    output_dir = Path(output_dir)
    # resolve() follows symlinks before collapsing "..", so it is only a first
    # check; the descriptor walk below re-checks the directory actually reached.
    resolved_dir = output_dir.resolve()
    posters = (root / "posters").resolve()
    if resolved_dir.is_relative_to(posters):
        raise ValueError("output directory must not be inside posters")
    posters_root = root / "posters"
    paths = [output_dir / name for name in REPORT_NAMES]
    input_infos = []
    for input_path in inputs:
        try:
            input_infos.append(os.stat(input_path))
        except FileNotFoundError:
            pass
    for path in paths:
        if path.is_symlink() or path.resolve() in inputs:
            raise ValueError(f"unsafe output path: {path}")
        if path.exists():
            if not path.is_file() or path.stat().st_nlink != 1:
                raise ValueError(f"unsafe output path: {path}")
            if any(os.path.samefile(path, input_path) for input_path in inputs):
                raise ValueError(f"output aliases input: {path}")
    dir_fd = _open_output_dir(output_dir, posters_root)
    try:
        if _inside_posters(dir_fd, posters_root):
            raise ValueError("output directory must not be inside posters")
    except BaseException:
        os.close(dir_fd)
        raise
    temps = []      # new report contents, staged beside their targets
    backups = []    # copies of the previous reports, for pair rollback
    replaced = []   # (name, existed_before)
    try:
        for name in REPORT_NAMES:
            _check_destination(dir_fd, name, inputs, input_infos)
        # Stage both new reports through the pinned directory descriptor first,
        # so a failed write never touches the existing reports.
        for name, content in zip(REPORT_NAMES, contents):
            temps.append((_create_temp(dir_fd, f".{name}.", content=content)[0], name))
        # Keep a private copy of each previous report before replacing anything.
        for name in REPORT_NAMES:
            if _stat_at(dir_fd, name) is not None:
                backups.append((_create_temp(dir_fd, f".{name}.bak.", source_fd_name=name)[0], name))
        try:
            for temporary, name in temps:
                _check_destination(dir_fd, name, inputs, input_infos)
                existed = _stat_at(dir_fd, name) is not None
                os.replace(temporary, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                replaced.append((name, existed))
        except BaseException:
            # Pair rollback: if the second replace fails after the first
            # succeeded, restore the first report to its previous state so the
            # pair is never a mix of old and new files.
            for name, existed in reversed(replaced):
                backup = next((b for b, n in backups if n == name), None)
                if existed and backup is not None:
                    os.replace(backup, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                elif not existed:
                    _unlink_at(dir_fd, name)
            raise
        os.fsync(dir_fd)
    finally:
        for temporary, _ in temps + backups:
            _unlink_at(dir_fd, temporary)
        os.close(dir_fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true",
                      help="skip network checks (the default; accepted for compatibility)")
    mode.add_argument("--live", "--online", dest="live", action="store_true",
                      help="perform network checks (must be requested explicitly)")
    parser.add_argument("--strict-affiliate", action="store_true")
    parser.add_argument("--checked-at")
    args = parser.parse_args(argv)
    try:
        inputs = [(ROOT / "data.json").resolve(), (ROOT / "extended_archive.json").resolve()]
        catalogs = [("data.json", load_catalog(inputs[0], "films")),
                    ("extended_archive.json", load_catalog(inputs[1], "titles"))]
        # Offline is the default; network checks run only with --live/--online.
        findings = audit(ROOT, catalogs, not args.live, args.strict_affiliate)
        write_reports(args.output_dir, ROOT, inputs, reports(findings, args.checked_at))
        return int(any(x["severity"] == "FAIL" for x in findings))
    except (OSError, ValueError, UnicodeError, RuntimeError) as exc:
        # Python 3.12's Path.resolve() raises RuntimeError for a symlink loop.
        print(f"audit error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
