"""Read-only link and local asset auditing for archive CSV files."""

from __future__ import annotations

import argparse
import csv
import http.client
import ipaddress
import json
import os
import socket
import ssl
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit

REPORT_FIELDS = (
    "film_id",
    "field",
    "url",
    "classification",
    "http_status",
    "final_url",
    "checked_at",
)
YOUTUBE_OEMBED = "https://www.youtube.com/oembed"
MAX_REDIRECTS = 5
AMAZON_DOMAINS = {
    "amazon.com", "amazon.co.uk", "amazon.ca", "amazon.com.au", "amazon.de",
    "amazon.fr", "amazon.it", "amazon.es", "amazon.co.jp", "amazon.in",
    "amazon.com.br", "amazon.com.mx", "amazon.nl", "amazon.se", "amazon.pl",
    "amazon.sg", "amazon.ae", "amazon.sa", "amazon.com.tr", "amazon.eg",
}


def _timestamp(value: str | None = None) -> str:
    if value is None:
        moment = datetime.now(timezone.utc)
    else:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            raise ValueError("--checked-at must include a UTC offset")
        moment = moment.astimezone(timezone.utc)
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _is_amazon_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return any(host == domain or host.endswith("." + domain)
               for domain in AMAZON_DOMAINS | {"amzn.to"})


class InvalidURL(ValueError):
    pass


class BlockedDestination(ValueError):
    pass


def _parse_url(url: str) -> Any:
    try:
        if any(ord(char) <= 32 or ord(char) == 127 for char in url) or "\\" in url:
            raise InvalidURL("invalid URL characters")
        parsed = urlsplit(url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            raise InvalidURL("HTTP(S) URL required")
        if parsed.username is not None or parsed.password is not None:
            raise InvalidURL("userinfo is not allowed")
        port = parsed.port
        if port is not None and not 1 <= port <= 65535:
            raise InvalidURL("invalid port")
        return parsed
    except (ValueError, UnicodeError) as error:
        raise InvalidURL(str(error)) from error


def _public_addresses(url: str) -> tuple[Any, list[str]]:
    parsed = _parse_url(url)
    port = parsed.port if parsed.port is not None else (443 if parsed.scheme.lower() == "https" else 80)
    addresses = list(dict.fromkeys(item[4][0] for item in
                                   socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)))
    if not addresses:
        raise OSError("no addresses")
    ips = [ipaddress.ip_address(address) for address in addresses]
    ips += [ip.ipv4_mapped for ip in ips if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped]
    if any(not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified or
           ip.is_loopback or ip.is_link_local or ip.is_private or
           (isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local) for ip in ips):
        raise BlockedDestination("destination is not public")
    return parsed, addresses


@contextmanager
def urlopen(url: str, timeout: float):
    """Fetch exactly one hop, connecting only to an address checked above."""
    parsed, addresses = _public_addresses(url)
    port = parsed.port if parsed.port is not None else (443 if parsed.scheme.lower() == "https" else 80)
    connection = http.client.HTTPConnection(parsed.hostname, port, timeout=timeout)
    try:
        connection.sock = socket.create_connection((addresses[0], port), timeout)
        if parsed.scheme.lower() == "https":
            context = ssl.create_default_context()
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            connection.sock = context.wrap_socket(connection.sock, server_hostname=parsed.hostname)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        connection.request("GET", path, headers={"Host": parsed.netloc, "Connection": "close"})
        response = connection.getresponse()
        try:
            yield response
        finally:
            response.close()
    finally:
        connection.close()


def _is_youtube_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return host == "youtu.be" or host.endswith(".youtu.be") or host == "youtube.com" or host.endswith(".youtube.com")


def _status(response: Any) -> int | None:
    return getattr(response, "status", None) or getattr(response, "code", None)


def _headers(response: Any) -> dict[str, str]:
    headers = getattr(response, "headers", {}) or {}
    return {str(key).lower(): str(value) for key, value in headers.items()}


def _is_challenge(response: Any) -> bool:
    headers = _headers(response)
    return headers.get("cf-mitigated", "").lower() == "challenge" or headers.get("x-captcha", "").lower() in {
        "required",
        "challenge",
    }


def _classify_status(status: int | None, final_url: str, requested_url: str) -> str:
    if status == 200:
        return "redirect" if final_url != requested_url else "ok"
    if status is not None and 300 <= status < 400:
        return "transient_error"
    if status in (404, 410):
        return "broken"
    if status == 429:
        return "rate_limited"
    if status in (401, 403, 407, 451):
        return "access_blocked"
    if status is not None and 500 <= status < 600:
        return "transient_error"
    return "access_blocked" if status is not None and 400 <= status < 500 else "transient_error"


def _is_timeout(error: BaseException) -> bool:
    if isinstance(error, (TimeoutError, socket.timeout)):
        return True
    if isinstance(error, URLError):
        return isinstance(error.reason, BaseException) and _is_timeout(error.reason)
    return False


def _record(
    film_id: str,
    field: str,
    url: str,
    classification: str,
    http_status: int | None,
    final_url: str | None,
    checked_at: str,
) -> dict[str, Any]:
    return {
        "film_id": film_id,
        "field": field,
        "url": url,
        "classification": classification,
        "http_status": http_status,
        "final_url": final_url,
        "checked_at": checked_at,
    }


def check_url(
    url: str,
    *,
    film_id: str = "",
    field: str = "",
    checked_at: str | None = None,
    timeout: float = 10.0,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Check a web URL, routing YouTube URLs through its oEmbed endpoint."""
    timestamp = _timestamp(checked_at)
    try:
        _parse_url(url)
        if _is_amazon_url(url):
            return _record(film_id, field, url, "skipped_amazon", None, None, timestamp)
        _public_addresses(url)
        youtube = _is_youtube_url(url)
        current = f"{YOUTUBE_OEMBED}?{urlencode({'url': url, 'format': 'json'})}" if youtube else url
        seen = set()
        for _ in range(MAX_REDIRECTS + 1):
            _parse_url(current)
            if _is_amazon_url(current):
                return _record(film_id, field, url, "skipped_amazon", None, current, timestamp)
            _public_addresses(current)
            if current in seen:
                return _record(film_id, field, url, "transient_error", None, current, timestamp)
            seen.add(current)
            try:
                response = (opener or urlopen)(current, timeout=timeout)
            except HTTPError as error:
                response = error
            with response:
                status = _status(response)
                location = _headers(response).get("location")
                if _is_challenge(response):
                    return _record(film_id, field, url, "access_blocked", status, current, timestamp)
                if status in (301, 302, 303, 307, 308) and location:
                    try:
                        current = urljoin(current, location)
                    except ValueError as error:
                        raise InvalidURL("invalid redirect location") from error
                    continue
                final = url if youtube and current.startswith(YOUTUBE_OEMBED + "?") else current
                classification = _classify_status(status, final, url)
                if status == 200 and youtube:
                    try:
                        payload = json.loads(response.read(1048577).decode("utf-8"))
                        if not isinstance(payload, dict) or "error" in payload or payload.get("type") != "video" or not all(
                                isinstance(payload.get(key), str) and payload[key].strip()
                                for key in ("title", "author_name")):
                            raise ValueError("invalid oEmbed video metadata")
                    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                        classification = "transient_error"
                elif status == 200 and "text/html" in _headers(response).get("content-type", "").lower():
                    body = response.read(65536).decode("utf-8", errors="replace").lower()
                    if ("type=\"password\"" in body or "type='password'" in body or
                            "just a moment..." in body or "verify you are human" in body):
                        classification = "access_blocked"
                return _record(film_id, field, url, classification, status, final, timestamp)
        return _record(film_id, field, url, "transient_error", None, current, timestamp)
    except InvalidURL:
        return _record(film_id, field, url, "invalid_url", None, None, timestamp)
    except BlockedDestination:
        return _record(film_id, field, url, "blocked_destination", None, None, timestamp)
    except (URLError, OSError, http.client.HTTPException, ValueError) as error:
        classification = "timeout" if _is_timeout(error) else "transient_error"
        return _record(film_id, field, url, classification, None, None, timestamp)


def audit_asset(
    path: str,
    base_dir: str | Path,
    *,
    film_id: str = "",
    field: str = "",
    checked_at: str | None = None,
) -> dict[str, Any]:
    """Check that a relative asset path exists under the configured base directory."""
    timestamp = _timestamp(checked_at)
    try:
        if not path or "\\" in path or "\0" in path or Path(path).is_absolute():
            raise ValueError("asset path must be relative")
        base = Path(base_dir).resolve()
        candidate = (base / path).resolve()
        candidate.relative_to(base)
        present = candidate.is_file()
    except (ValueError, OSError, RuntimeError):
        present = False
    return _record(
        film_id,
        field,
        path,
        "present" if present else "missing_asset",
        None,
        None,
        timestamp,
    )


def _column_spec(spec: str) -> tuple[str, str]:
    field, separator, column = spec.partition("=")
    if not separator:
        field = column = spec
    field, column = field.strip(), column.strip()
    if not field or not column:
        raise ValueError(f"Invalid column mapping: {spec!r}; use FIELD=COLUMN")
    return field, column


def audit_csv(
    csv_path: str | Path,
    *,
    id_column: str = "film_id",
    url_columns: Iterable[str] = (),
    youtube_columns: Iterable[str] = (),
    asset_columns: Iterable[str] = (),
    base_dir: str | Path | None = None,
    timeout: float = 10.0,
    checked_at: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """Audit configured CSV columns without modifying the input file."""
    url_specs = [_column_spec(spec) for spec in url_columns]
    youtube_specs = [_column_spec(spec) for spec in youtube_columns]
    asset_specs = [_column_spec(spec) for spec in asset_columns]
    if asset_specs and base_dir is None:
        raise ValueError("--base-dir is required when --asset-column is used")
    if base_dir is None:
        base_dir = "."

    timestamp = _timestamp(checked_at)
    results: list[dict[str, Any]] = []
    with Path(csv_path).open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames is None:
            raise ValueError("The CSV file must include a header row")
        needed = {id_column, *(column for _, column in url_specs + youtube_specs + asset_specs)}
        missing = sorted(needed.difference(reader.fieldnames))
        if missing:
            raise ValueError(f"CSV is missing configured column(s): {', '.join(missing)}")
        for row in reader:
            film_id = row.get(id_column, "")
            for field, column in url_specs + youtube_specs:
                value = (row.get(column) or "").strip()
                if value:
                    results.append(
                        check_url(
                            value,
                            film_id=film_id,
                            field=field,
                            checked_at=timestamp,
                            timeout=timeout,
                            opener=opener,
                        )
                    )
            for field, column in asset_specs:
                value = (row.get(column) or "").strip()
                if value:
                    results.append(
                        audit_asset(
                            value,
                            base_dir,
                            film_id=film_id,
                            field=field,
                            checked_at=timestamp,
                        )
                    )
    return results


def render_report(records: list[dict[str, Any]], output_format: str) -> str:
    """Render records as deterministic JSON, CSV, or Markdown."""
    if output_format == "json":
        return json.dumps(records, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if output_format == "csv":
        from io import StringIO

        output = StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=REPORT_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
        return output.getvalue()
    if output_format == "markdown":
        def cell(value: Any) -> str:
            return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")

        lines = [
            "| " + " | ".join(REPORT_FIELDS) + " |",
            "| " + " | ".join("---" for _ in REPORT_FIELDS) + " |",
        ]
        lines.extend("| " + " | ".join(cell(record.get(field)) for field in REPORT_FIELDS) + " |" for record in records)
        return "\n".join(lines) + "\n"
    raise ValueError(f"Unsupported report format: {output_format}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read-only link and local asset audit for an archive CSV.")
    parser.add_argument("--csv", required=True, help="Input CSV path (never modified).")
    parser.add_argument("--id-column", default="film_id", help="CSV film identifier column (default: film_id).")
    parser.add_argument(
        "--url-column",
        action="append",
        default=[],
        metavar="FIELD=COLUMN",
        help="HTTP/HTTPS source column; repeat as needed.",
    )
    parser.add_argument(
        "--youtube-column",
        action="append",
        default=[],
        metavar="FIELD=COLUMN",
        help="YouTube trailer column checked through oEmbed; repeat as needed.",
    )
    parser.add_argument(
        "--asset-column",
        action="append",
        default=[],
        metavar="FIELD=COLUMN",
        help="Local asset path column; repeat as needed.",
    )
    parser.add_argument("--base-dir", help="Base directory for local asset paths.")
    parser.add_argument("--timeout", type=float, default=10.0, help="Per-request timeout in seconds (default: 10).")
    parser.add_argument("--checked-at", help="Fixed UTC timestamp for reproducible reports (ISO 8601).")
    parser.add_argument("--format", choices=("json", "csv", "markdown"), default="json")
    parser.add_argument("--output", help="Report path; defaults to standard output.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.output and (os.path.realpath(args.output) == os.path.realpath(args.csv) or
                            (os.path.exists(args.output) and os.path.exists(args.csv) and
                             os.path.samefile(args.output, args.csv))):
            raise ValueError("output aliases input CSV")
        records = audit_csv(
            args.csv,
            id_column=args.id_column,
            url_columns=args.url_column,
            youtube_columns=args.youtube_column,
            asset_columns=args.asset_column,
            base_dir=args.base_dir,
            timeout=args.timeout,
            checked_at=args.checked_at,
        )
        report = render_report(records, args.format)
        if args.output:
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", delete=False,
                                                 dir=os.path.dirname(os.path.abspath(args.output))) as destination:
                    temporary = destination.name
                    destination.write(report)
                os.replace(temporary, args.output)
            finally:
                if temporary and os.path.exists(temporary):
                    os.unlink(temporary)
        else:
            sys.stdout.write(report)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
