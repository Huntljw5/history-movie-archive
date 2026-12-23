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
import socket
import ssl
import sys
from urllib.parse import parse_qsl, quote, urljoin, urlsplit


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
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
        if not host or not 1 <= port <= 65535:
            raise ValueError("invalid host or port")
        return parsed, host, port
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"invalid URL: {exc}") from exc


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


def request(url, host, port, addresses):
    parsed = urlsplit(url)
    cls = http.client.HTTPSConnection if parsed.scheme.lower() == "https" else http.client.HTTPConnection
    kwargs = {"timeout": TIMEOUT}
    if cls is http.client.HTTPSConnection:
        kwargs["context"] = ssl.create_default_context()
    connection = cls(host, port, **kwargs)
    # Connect to the validated address, but retain the original host for TLS and Host.
    connection._create_connection = lambda _address, timeout, source_address=None: socket.create_connection(
        (addresses[0], port), timeout, source_address)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    try:
        connection.request("GET", path, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/json;q=0.9,*/*;q=0.1"})
        response = connection.getresponse()
        return response.status, dict((k.lower(), v) for k, v in response.getheaders()), response.read(MAX_BODY)
    finally:
        connection.close()


def check_network(url, trailer=False, transport=request, resolver=socket.getaddrinfo):
    try:
        _, original_host, _ = parse_url(url)
        if amazon_store_host(original_host):
            return "skipped", None, None, "Amazon store URLs are never fetched"
        if trailer and original_host not in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be"}:
            return "malformed", None, None, "trailer is not a YouTube URL"
        current = ("https://www.youtube.com/oembed?url=" + quote(url, safe="") + "&format=json") if trailer else url
        expected = None
        seen = set()
        redirected = False
        for hop in range(MAX_REDIRECTS + 1):
            parsed, host, port = parse_url(current)
            if current in seen:
                return "transient", current, None, "redirect loop"
            seen.add(current)
            addresses = public_addresses(host, port, resolver)
            domain = registrable_domain(host)
            if expected is None:
                expected = domain
            elif domain != expected:
                return "redirect_cross_domain", current, None, "redirect left the expected registrable domain"
            status, headers, body = transport(current, host, port, addresses)
            if status in (301, 302, 303, 307, 308):
                location = headers.get("location")
                if not location:
                    return "malformed", current, status, "redirect has no Location"
                if hop == MAX_REDIRECTS:
                    return "transient", current, status, "redirect hop limit exceeded"
                current = urljoin(current, location)
                redirected = True
                continue
            if trailer and status in (400, 401, 403, 404):
                return "dead_404_410", current, status, "YouTube trailer unavailable, private, or removed"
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
            if any(marker in text for marker in (b"captcha", b"verify you are human", b"checking your browser", b"access denied")):
                return "blocked", current, status, "possible bot wall"
            return ("redirect_same_domain" if redirected else "ok"), current, status, "HTTP response received"
    except ValueError as exc:
        return "malformed", locals().get("current", url), None, str(exc)
    except (OSError, http.client.HTTPException, UnicodeError) as exc:
        return "transient", locals().get("current", url), None, type(exc).__name__


def affiliate(url, strict):
    try:
        parsed, host, _ = parse_url(url)
        if not amazon_store_host(host):
            return "WARNING", "malformed", "affiliate URL is not on a recognized Amazon host"
        tags = [value for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key.lower() == "tag"]
        if any(tag.lower() == "happyhousew0c-20" for tag in tags):
            return "FAIL", "affiliate_retired", "retired affiliate tag"
        if len(tags) != 1:
            return "WARNING", "affiliate_drift", "expected exactly one tag parameter"
        if tags[0] == "YOURTAG-20":
            return ("FAIL" if strict else "KNOWN EXCEPTION"), "affiliate_placeholder", "KNOWN EXCEPTION [affiliate-placeholder]: unresolved owner decision"
        return "WARNING", "affiliate_drift", "unexpected affiliate tag"
    except ValueError as exc:
        return "WARNING", "malformed", str(exc)


def finding(severity, source, film_id, field, url, classification, detail, final_url=None, status_code=None):
    return dict(severity=severity, source_file=source, film_id=str(film_id), field=field,
                url=url, final_url=final_url, status_code=status_code,
                classification=classification, detail=detail)


def audit(root, catalogs, offline=False, strict=False, transport=request, resolver=socket.getaddrinfo):
    findings = []
    for source, records in catalogs:
        for record in records:
            film_id = record.get("film_id", "")
            poster = record.get("poster_local")
            if poster:
                if not isinstance(poster, str):
                    raise ValueError(f"{source}: poster_local must be a string")
                path = (root / poster).resolve()
                missing = not path.is_relative_to(root.resolve()) or not path.is_file()
                findings.append(finding("FAIL" if missing else "INFO", source, film_id, "poster_local", poster,
                                        "missing_poster" if missing else "ok",
                                        "poster missing or outside repository" if missing else "poster exists"))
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
                if offline:
                    classification, final, code, detail = "skipped", None, None, "offline mode"
                else:
                    classification, final, code, detail = check_network(url, field == "trailer_url", transport, resolver)
                severity = ("FAIL" if classification in ("dead_404_410", "redirect_cross_domain") else
                            "WARNING" if classification in ("blocked", "transient", "malformed") else "INFO")
                findings.append(finding(severity, source, film_id, field, url, classification, detail, final, code))
    return sorted(findings, key=lambda x: (SEVERITIES.index(x["severity"]), x["source_file"], x["film_id"], x["field"], x["url"]))


def reports(findings, checked_at=None):
    counts = {severity: sum(x["severity"] == severity for x in findings) for severity in SEVERITIES}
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


def write_reports(output_dir, root, inputs, contents):
    output_dir = Path(output_dir)
    resolved_dir = output_dir.resolve()
    posters = (root / "posters").resolve()
    if resolved_dir.is_relative_to(posters):
        raise ValueError("output directory must not be inside posters")
    paths = [output_dir / "audit-links.md", output_dir / "audit-links.json"]
    for path in paths:
        if path.is_symlink() or path.resolve() in inputs:
            raise ValueError(f"unsafe output path: {path}")
        if path.exists():
            if not path.is_file() or path.stat().st_nlink != 1:
                raise ValueError(f"unsafe output path: {path}")
            if any(os.path.samefile(path, input_path) for input_path in inputs):
                raise ValueError(f"output aliases input: {path}")
    output_dir.mkdir(parents=True, exist_ok=True)
    for path, content in zip(paths, contents):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
        stat = os.fstat(fd)
        if stat.st_nlink != 1 or any((stat.st_dev, stat.st_ino) == (p.stat().st_dev, p.stat().st_ino) for p in inputs):
            os.close(fd)
            raise ValueError(f"unsafe output file: {path}")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.truncate()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--strict-affiliate", action="store_true")
    parser.add_argument("--checked-at")
    args = parser.parse_args(argv)
    try:
        inputs = [(ROOT / "data.json").resolve(), (ROOT / "extended_archive.json").resolve()]
        catalogs = [("data.json", load_catalog(inputs[0], "films")),
                    ("extended_archive.json", load_catalog(inputs[1], "titles"))]
        findings = audit(ROOT, catalogs, args.offline, args.strict_affiliate)
        write_reports(args.output_dir, ROOT, inputs, reports(findings, args.checked_at))
        return int(any(x["severity"] == "FAIL" for x in findings))
    except (OSError, ValueError, UnicodeError) as exc:
        print(f"audit error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
