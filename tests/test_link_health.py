import csv
import io
import json
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from tools import link_health


CHECKED_AT = "2025-01-02T03:04:05Z"


@pytest.fixture(autouse=True)
def mocked_dns(monkeypatch):
    def resolve(host, port, **_kwargs):
        addresses = {"private.test": "127.0.0.1", "mixed.test": "10.0.0.1"}
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (addresses.get(host, "8.8.8.8"), port))]
    monkeypatch.setattr(link_health.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(link_health.socket, "create_connection",
                        lambda *_args, **_kwargs: pytest.fail("unexpected network connection"))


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

    def read(self, size=-1):
        return self.body if size < 0 else self.body[:size]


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
    responses["https://example.test/new"] = MockResponse(200, "https://example.test/new")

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
    responses[api_url] = MockResponse(200, api_url, body=b'{"title":"Mock video","author_name":"Mock author","type":"video"}')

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
            body=b'{"title":"Demo","author_name":"Mock author","type":"video"}' if url == api_url else b"",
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


@pytest.mark.parametrize("alias", ["exact", "symlink", "hardlink"])
def test_cli_rejects_output_alias_before_network(tmp_path, monkeypatch, alias):
    source = tmp_path / "input.csv"
    original = b"film_id,url\nF1,https://example.test/a\n"
    source.write_bytes(original)
    target = source if alias == "exact" else tmp_path / "output"
    if alias == "symlink":
        target.symlink_to(source)
    elif alias == "hardlink":
        target.hardlink_to(source)
    monkeypatch.setattr(link_health, "urlopen", lambda *_args, **_kwargs: pytest.fail("network access"))
    with pytest.raises(SystemExit) as exc:
        link_health.main(["--csv", str(source), "--url-column", "url", "--output", str(target)])
    assert exc.value.code != 0
    assert source.read_bytes() == original


@pytest.mark.parametrize(("url", "classification"), [
    ("file:///etc/passwd", "invalid_url"),
    ("ftp://example.test/file", "invalid_url"),
    ("https://user@example.test/", "invalid_url"),
    ("https://[broken", "invalid_url"),
    ("http://private.test/", "blocked_destination"),
    ("http://169.254.169.254/", "blocked_destination"),
    ("http://224.0.0.1/", "blocked_destination"),
])
def test_unsafe_urls_never_fetch(mocked_urlopen, monkeypatch, url, classification):
    original = socket.getaddrinfo
    def resolve(host, port, **kwargs):
        if host in ("169.254.169.254", "224.0.0.1"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, port))]
        return original(host, port, **kwargs)
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    responses, calls = mocked_urlopen
    assert link_health.check_url(url, checked_at=CHECKED_AT)["classification"] == classification
    assert not calls


@pytest.mark.parametrize(("location", "expected"), [
    ("http://private.test/secret", "blocked_destination"),
    ("https://www.amazon.com/item", "skipped_amazon"),
    ("file:///secret", "invalid_url"),
])
def test_redirect_target_checked_before_fetch(mocked_urlopen, location, expected):
    responses, calls = mocked_urlopen
    url = "https://example.test/start"
    responses[url] = MockResponse(302, url, {"Location": location})
    assert link_health.check_url(url, checked_at=CHECKED_AT)["classification"] == expected
    assert [call[0] for call in calls] == [url]


def test_redirect_chain_loop_limit_and_final_failure(mocked_urlopen):
    responses, calls = mocked_urlopen
    start = "https://example.test/start"
    end = "https://example.test/end"
    responses[start] = MockResponse(302, start, {"Location": "/end"})
    responses[end] = MockResponse(200, end)
    result = link_health.check_url(start, checked_at=CHECKED_AT)
    assert result["classification"] == "redirect" and result["final_url"] == end
    responses[end] = MockResponse(410, end)
    assert link_health.check_url(start, checked_at=CHECKED_AT)["classification"] == "broken"
    responses[end] = MockResponse(302, end, {"Location": "/start"})
    assert link_health.check_url(start, checked_at=CHECKED_AT)["classification"] == "transient_error"
    responses[end] = MockResponse(302, end)
    assert link_health.check_url(start, checked_at=CHECKED_AT)["classification"] == "transient_error"
    calls.clear()
    for i in range(link_health.MAX_REDIRECTS + 1):
        url = f"https://example.test/{i}"
        responses[url] = MockResponse(302, url, {"Location": f"/{i + 1}"})
    assert link_health.check_url("https://example.test/0", checked_at=CHECKED_AT)["classification"] == "transient_error"
    assert len(calls) == link_health.MAX_REDIRECTS + 1


@pytest.mark.parametrize("body", [
    b"not-json", b"{}", b'{"error":"unavailable"}',
    b'{"type":"photo","title":"T","author_name":"A"}',
    b'{"error":"unavailable","type":"video","title":"T","author_name":"A"}',
    b'{"type":"video","title":"T"}',
    b'{"type":"video","title":"","author_name":"A"}',
])
def test_invalid_oembed_objects_are_not_ok(mocked_urlopen, body):
    responses, _ = mocked_urlopen
    video = "https://youtu.be/demo"
    api = f"{link_health.YOUTUBE_OEMBED}?url=https%3A%2F%2Fyoutu.be%2Fdemo&format=json"
    responses[api] = MockResponse(200, api, body=body)
    assert link_health.check_url(video, checked_at=CHECKED_AT)["classification"] == "transient_error"


def test_local_asset_symlink_escape_and_malformed(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(b"synthetic")
    (base / "escape.jpg").symlink_to(outside)
    (base / "loop").symlink_to(base / "loop")
    for path in ("escape.jpg", "loop", str(outside), "../outside.jpg", "bad\0path", "foo\\bar"):
        assert link_health.audit_asset(path, base, checked_at=CHECKED_AT)["classification"] == "missing_asset"


def test_amazon_lookalike_is_not_skipped(mocked_urlopen):
    responses, _ = mocked_urlopen
    url = "https://aboutamazon.com/article"
    responses[url] = MockResponse(200, url)
    assert link_health.check_url(url, checked_at=CHECKED_AT)["classification"] == "ok"


@pytest.mark.parametrize("body", [b'<form><input type="password"></form>', b"<title>Just a moment...</title>"])
def test_html_login_or_challenge_is_not_confirmed(mocked_urlopen, body):
    responses, _ = mocked_urlopen
    url = "https://example.test/article"
    responses[url] = MockResponse(200, url, {"Content-Type": "text/html"}, body)
    assert link_health.check_url(url, checked_at=CHECKED_AT)["classification"] == "access_blocked"


def test_cli_writes_report_without_modifying_input(tmp_path):
    source = tmp_path / "input.csv"
    original = b"film_id,poster\nF1,poster.jpg\n"
    source.write_bytes(original)
    (tmp_path / "poster.jpg").write_bytes(b"synthetic")
    output = tmp_path / "report.json"
    assert link_health.main(["--csv", str(source), "--asset-column", "poster", "--base-dir", str(tmp_path),
                             "--output", str(output), "--checked-at", CHECKED_AT]) == 0
    assert json.loads(output.read_text())[0]["classification"] == "present"
    assert source.read_bytes() == original


def test_mixed_dns_answers_block_entire_destination(mocked_urlopen, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda _host, port, **_kwargs: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", port)),
    ])
    _, calls = mocked_urlopen
    assert link_health.check_url("https://mixed.test/", checked_at=CHECKED_AT)["classification"] == "blocked_destination"
    assert not calls


@pytest.mark.parametrize("address", [
    "0.0.0.0", "127.255.255.255", "10.0.0.0", "10.255.255.255",
    "172.16.0.0", "172.31.255.255", "192.168.0.0", "192.168.255.255",
    "169.254.0.1", "224.0.0.1", "240.0.0.1",
    "::", "::1", "fc00::1", "fdff:ffff::1", "fe80::1", "fec0::1", "ff02::1",
    "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:224.0.0.1", "::ffff:240.0.0.1",
])
def test_restricted_address_classes_are_blocked(mocked_urlopen, monkeypatch, address):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    monkeypatch.setattr(socket, "getaddrinfo", lambda _host, port, **_kwargs: [
        (family, socket.SOCK_STREAM, 6, "", (address, port)),
    ])
    _, calls = mocked_urlopen
    assert link_health.check_url("https://example.test/", checked_at=CHECKED_AT)["classification"] == "blocked_destination"
    assert not calls


@pytest.mark.parametrize("address", ["8.8.8.8", "2606:4700:4700::1111"])
def test_public_address_classes_are_allowed(mocked_urlopen, monkeypatch, address):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    monkeypatch.setattr(socket, "getaddrinfo", lambda _host, port, **_kwargs: [
        (family, socket.SOCK_STREAM, 6, "", (address, port)),
    ])
    responses, calls = mocked_urlopen
    url = "https://example.test/"
    responses[url] = MockResponse(200)
    assert link_health.check_url(url, checked_at=CHECKED_AT)["classification"] == "ok"
    assert len(calls) == 1


@pytest.mark.parametrize("url", ["http://example.test:0/", "https://example.test:0/"])
def test_explicit_port_zero_is_invalid(mocked_urlopen, url):
    _, calls = mocked_urlopen
    assert link_health.check_url(url, checked_at=CHECKED_AT)["classification"] == "invalid_url"
    assert not calls


def test_malformed_redirect_location_is_invalid(mocked_urlopen):
    responses, calls = mocked_urlopen
    url = "https://example.test/start"
    responses[url] = MockResponse(302, url, {"Location": "https://[broken"})
    assert link_health.check_url(url, checked_at=CHECKED_AT)["classification"] == "invalid_url"
    assert [call[0] for call in calls] == [url]


def test_malformed_url_is_classified_per_row(tmp_path, mocked_urlopen):
    source = tmp_path / "input.csv"
    source.write_text("film_id,url\nF1,https://[broken\nF2,https://example.test/good\n")
    responses, _ = mocked_urlopen
    responses["https://example.test/good"] = MockResponse(200)
    records = link_health.audit_csv(source, url_columns=["url"], checked_at=CHECKED_AT)
    assert [row["classification"] for row in records] == ["invalid_url", "ok"]


def test_transport_pins_checked_address_and_tls_hostname(monkeypatch):
    calls = []
    sock = object()

    class Connection:
        def __init__(self, host, port, timeout):
            calls.append(("connection", host, port, timeout))

        def request(self, method, path, headers):
            calls.append(("request", method, path, headers))

        def getresponse(self):
            return self

        def close(self):
            pass

    class Context:
        def wrap_socket(self, value, server_hostname):
            calls.append(("tls", value, server_hostname, self.minimum_version))
            return value

    monkeypatch.setattr(link_health.http.client, "HTTPConnection", Connection)
    monkeypatch.setattr(socket, "create_connection", lambda address, timeout: calls.append(("socket", address, timeout)) or sock)
    monkeypatch.setattr(link_health.ssl, "create_default_context", Context)
    with link_health.urlopen("https://example.test/a?b=c", timeout=5):
        pass
    assert ("socket", ("8.8.8.8", 443), 5) in calls
    assert ("tls", sock, "example.test", link_health.ssl.TLSVersion.TLSv1_2) in calls
    assert ("request", "GET", "/a?b=c", {"Host": "example.test", "Connection": "close"}) in calls
