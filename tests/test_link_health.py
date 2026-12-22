import csv
import io
import json
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from tools import link_health


CHECKED_AT = "2025-01-02T03:04:05Z"


class MockResponse:
    def __init__(self, status=200, url=None, headers=None, body=b""):
        self.status = status
        self.url = url
        self.headers = headers or {}
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def geturl(self):
        return self.url

    def read(self):
        return self.body


@pytest.fixture
def mocked_urlopen(monkeypatch):
    responses = {}
    calls = []

    def fake_urlopen(url, timeout):
        calls.append((url, timeout))
        result = responses[url]
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(link_health, "urlopen", fake_urlopen)
    return responses, calls


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (MockResponse(200, "https://example.test/source"), "ok"),
        (MockResponse(200, "https://example.test/new"), "redirect"),
        (MockResponse(404, "https://example.test/source"), "broken"),
        (MockResponse(410, "https://example.test/source"), "broken"),
        (MockResponse(429, "https://example.test/source"), "rate_limited"),
        (MockResponse(403, "https://example.test/source"), "access_blocked"),
        (
            MockResponse(503, "https://example.test/source", {"cf-mitigated": "challenge"}),
            "access_blocked",
        ),
        (MockResponse(503, "https://example.test/source"), "transient_error"),
    ],
)
def test_http_classifications(mocked_urlopen, response, expected):
    responses, _calls = mocked_urlopen
    url = "https://example.test/source"
    responses[url] = response

    result = link_health.check_url(url, film_id="F1", field="source", checked_at=CHECKED_AT)

    assert result["classification"] == expected
    assert result["http_status"] == response.status
    if expected == "redirect":
        assert result["final_url"] == "https://example.test/new"


def test_403_http_error_is_blocked_not_broken(mocked_urlopen):
    responses, _calls = mocked_urlopen
    url = "https://example.test/private"
    responses[url] = HTTPError(url, 403, "Forbidden", {}, None)

    result = link_health.check_url(url, checked_at=CHECKED_AT)

    assert result["classification"] == "access_blocked"
    assert result["http_status"] == 403


def test_redirect_http_error_records_location_target(mocked_urlopen):
    responses, _calls = mocked_urlopen
    url = "https://example.test/old"
    responses[url] = HTTPError(url, 301, "Moved", {"Location": "/new"}, None)

    result = link_health.check_url(url, checked_at=CHECKED_AT)

    assert result["classification"] == "redirect"
    assert result["final_url"] == "https://example.test/new"


def test_timeout_and_retryable_transport_error_are_distinct(mocked_urlopen):
    responses, _calls = mocked_urlopen
    timed_out = "https://example.test/slow"
    failed = "https://example.test/unavailable"
    responses[timed_out] = URLError(socket.timeout("read timed out"))
    responses[failed] = URLError("temporary DNS failure")

    timeout_result = link_health.check_url(timed_out, checked_at=CHECKED_AT)
    error_result = link_health.check_url(failed, checked_at=CHECKED_AT)

    assert timeout_result["classification"] == "timeout"
    assert error_result["classification"] == "transient_error"


@pytest.mark.parametrize(
    "url",
    [
        "https://amazon.com/item",
        "https://www.amazon.co.uk/item",
        "https://smile.amazon.com/item",
        "https://amzn.to/short",
        "https://shop.amzn.to/short",
    ],
)
def test_amazon_urls_are_skipped_without_fetching(mocked_urlopen, url):
    _responses, calls = mocked_urlopen

    result = link_health.check_url(url, checked_at=CHECKED_AT)

    assert result["classification"] == "skipped_amazon"
    assert result["http_status"] is None
    assert calls == []


def test_youtube_is_checked_with_oembed_json_not_video_html(mocked_urlopen):
    responses, calls = mocked_urlopen
    video_url = "https://www.youtube.com/watch?v=abc123"
    api_url = f"{link_health.YOUTUBE_OEMBED}?url=https%3A%2F%2Fwww.youtube.com%2Fwatch%3Fv%3Dabc123&format=json"
    responses[api_url] = MockResponse(200, api_url, body=b'{"title":"Mock video","type":"video"}')

    result = link_health.check_url(video_url, field="trailer", checked_at=CHECKED_AT)

    assert result["classification"] == "ok"
    assert len(calls) == 1
    assert urlsplit(calls[0][0]).netloc == "www.youtube.com"
    assert urlsplit(calls[0][0]).path == "/oembed"
    assert parse_qs(urlsplit(calls[0][0]).query) == {
        "url": [video_url],
        "format": ["json"],
    }


def test_invalid_youtube_oembed_payload_is_not_reported_as_ok(mocked_urlopen):
    responses, _calls = mocked_urlopen
    video_url = "https://youtu.be/abc123"
    api_url = f"{link_health.YOUTUBE_OEMBED}?url=https%3A%2F%2Fyoutu.be%2Fabc123&format=json"
    responses[api_url] = MockResponse(200, api_url, body=b"<html>not oEmbed</html>")

    result = link_health.check_url(video_url, checked_at=CHECKED_AT)

    assert result["classification"] == "transient_error"


def test_local_asset_audit_stays_inside_base_directory(tmp_path):
    (tmp_path / "posters").mkdir()
    (tmp_path / "posters" / "present.jpg").write_bytes(b"synthetic")

    present = link_health.audit_asset(
        "posters/present.jpg", tmp_path, film_id="F1", field="poster", checked_at=CHECKED_AT
    )
    missing = link_health.audit_asset(
        "posters/missing.jpg", tmp_path, film_id="F1", field="poster", checked_at=CHECKED_AT
    )
    outside = link_health.audit_asset(
        "../outside.jpg", tmp_path, film_id="F1", field="poster", checked_at=CHECKED_AT
    )

    assert present["classification"] == "present"
    assert missing["classification"] == "missing_asset"
    assert outside["classification"] == "missing_asset"


def test_csv_audit_reports_url_and_asset_fields_without_modifying_input(tmp_path, monkeypatch):
    csv_path = tmp_path / "archive.csv"
    csv_bytes = (
        b"movie_code,trailer,source,poster_file\n"
        b"F-1,https://youtu.be/demo,https://source.test/article,posters/one.jpg\n"
    )
    csv_path.write_bytes(csv_bytes)
    (tmp_path / "posters").mkdir()
    (tmp_path / "posters" / "one.jpg").write_bytes(b"poster")
    api_url = f"{link_health.YOUTUBE_OEMBED}?url=https%3A%2F%2Fyoutu.be%2Fdemo&format=json"
    monkeypatch.setattr(
        link_health,
        "urlopen",
        lambda url, timeout: MockResponse(
            200,
            url,
            body=b'{"title":"Demo","type":"video"}' if url == api_url else b"",
        ),
    )

    results = link_health.audit_csv(
        csv_path,
        id_column="movie_code",
        youtube_columns=["trailer=trailer"],
        url_columns=["accuracy=source"],
        asset_columns=["poster=poster_file"],
        base_dir=tmp_path,
        checked_at=CHECKED_AT,
    )

    assert [(row["film_id"], row["field"], row["classification"]) for row in results] == [
        ("F-1", "accuracy", "ok"),
        ("F-1", "trailer", "ok"),
        ("F-1", "poster", "present"),
    ]
    assert csv_path.read_bytes() == csv_bytes


def test_reports_are_reproducible_and_include_required_fields():
    record = {
        "film_id": "F1",
        "field": "source",
        "url": "https://example.test/a|b",
        "classification": "ok",
        "http_status": 200,
        "final_url": "https://example.test/a|b",
        "checked_at": CHECKED_AT,
    }
    records = [record]

    first = link_health.render_report(records, "json")
    second = link_health.render_report(records, "json")
    csv_report = link_health.render_report(records, "csv")
    markdown = link_health.render_report(records, "markdown")

    assert first == second
    assert json.loads(first) == records
    assert next(csv.DictReader(io.StringIO(csv_report))) == {
        **record,
        "http_status": "200",
    }
    assert "film_id" in markdown and "checked_at" in markdown
    assert r"https://example.test/a\|b" in markdown


def test_asset_columns_require_a_base_directory(tmp_path):
    csv_path = tmp_path / "archive.csv"
    csv_path.write_text("film_id,poster\nF1,poster.jpg\n", encoding="utf-8")

    with pytest.raises(ValueError, match="--base-dir is required"):
        link_health.audit_csv(csv_path, asset_columns=["poster"])
