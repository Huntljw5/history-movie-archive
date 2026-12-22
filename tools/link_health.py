"""Read-only link and local asset auditing for archive CSV files."""

from __future__ import annotations

import argparse
import csv
import http.client
import json
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import urlopen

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
    if host.startswith("www."):
        host = host[4:]
    return host == "amzn.to" or host.endswith(".amzn.to") or host.startswith("amazon.") or ".amazon." in host


def _is_youtube_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return host == "youtu.be" or host.endswith(".youtu.be") or host == "youtube.com" or host.endswith(".youtube.com")


def _status(response: Any) -> int | None:
    return getattr(response, "status", None) or getattr(response, "code", None)


def _response_url(response: Any, fallback: str) -> str:
    getter = getattr(response, "geturl", None)
    final_url = (getter() if getter else None) or getattr(response, "url", None) or fallback
    status = _status(response)
    location = _headers(response).get("location")
    if status is not None and 300 <= status < 400 and final_url == fallback and location:
        return urljoin(final_url, location)
    return final_url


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
    if status in (301, 302, 303, 307, 308) or (status is not None and 300 <= status < 400):
        return "redirect"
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
    if _is_amazon_url(url):
        return _record(film_id, field, url, "skipped_amazon", None, None, timestamp)

    youtube = _is_youtube_url(url)
    request_url = f"{YOUTUBE_OEMBED}?{urlencode({'url': url, 'format': 'json'})}" if youtube else url
    open_request = opener or urlopen
    try:
        with open_request(request_url, timeout=timeout) as response:
            status = _status(response)
            final_url = url if youtube else _response_url(response, url)
            if _is_challenge(response):
                classification = "access_blocked"
            else:
                classification = _classify_status(status, final_url, url)
                if youtube and classification in ("ok", "redirect"):
                    try:
                        payload = json.loads(response.read().decode("utf-8"))
                        if not isinstance(payload, dict):
                            raise ValueError("oEmbed response must be a JSON object")
                    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                        classification = "transient_error"
            return _record(film_id, field, url, classification, status, final_url, timestamp)
    except HTTPError as error:
        status = error.code
        final_url = url if youtube else _response_url(error, url)
        classification = "access_blocked" if _is_challenge(error) else _classify_status(status, final_url, url)
        return _record(film_id, field, url, classification, status, final_url, timestamp)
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
    base = Path(base_dir).resolve()
    candidate = (base / path).resolve()
    try:
        candidate.relative_to(base)
        present = candidate.is_file()
    except ValueError:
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
            with Path(args.output).open("w", encoding="utf-8", newline="") as destination:
                destination.write(report)
        else:
            sys.stdout.write(report)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
