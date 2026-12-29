import json
import os
from pathlib import Path
import socket

import pytest

from tools import audit_links as auditor


def public_resolver(host, port, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port))]


def response(status, headers=None, body=b""):
    return lambda *args: (status, headers or {}, body)


@pytest.mark.parametrize(
    ("status", "classification"),
    [(200, "ok"), (404, "dead_404_410"), (410, "dead_404_410"),
     (401, "blocked"), (403, "blocked"), (429, "blocked"), (500, "transient"),
     (503, "transient")],
)
def test_http_statuses(status, classification):
    assert auditor.check_network("https://example.com/a", transport=response(status),
                                 resolver=public_resolver)[0] == classification


def test_timeout_and_dns_are_transient():
    def timeout(*args):
        raise TimeoutError()

    def dns(*args, **kwargs):
        raise socket.gaierror()

    assert auditor.check_network("https://example.com", transport=timeout, resolver=public_resolver)[0] == "transient"
    assert auditor.check_network("https://example.com", resolver=dns)[0] == "transient"


def test_redirects_and_parking():
    def transport(url, *args):
        if url.endswith("/start"):
            return 301, {"location": "https://www.example.com/end"}, b""
        return 200, {}, b"ok"

    assert auditor.check_network("http://example.com/start", transport=transport, resolver=public_resolver)[0] == "redirect_same_domain"
    cross = response(302, {"location": "https://unrelated.org/"})
    assert auditor.check_network("https://example.com", transport=cross, resolver=public_resolver)[0] == "redirect_cross_domain"
    assert auditor.check_network("https://example.com", transport=response(200, body=b"This domain is for sale"),
                                 resolver=public_resolver)[0] == "redirect_cross_domain"
    assert auditor.check_network("https://example.com", transport=response(200, body=b"verify you are human"),
                                 resolver=public_resolver)[0] == "blocked"


def test_loop_and_hop_limit():
    loop = response(302, {"location": "/start"})
    assert auditor.check_network("https://example.com/start", transport=loop, resolver=public_resolver)[3] == "redirect loop"

    def chain(url, *args):
        number = int(url.rsplit("/", 1)[1])
        return 302, {"location": f"/{number + 1}"}, b""

    assert "hop limit" in auditor.check_network("https://example.com/0", transport=chain, resolver=public_resolver)[3]


@pytest.mark.parametrize("status", [404])
def test_youtube_oembed(status):
    calls = []

    def transport(url, *args):
        calls.append(url)
        return status, {}, b""

    result = auditor.check_network("https://www.youtube.com/watch?v=abcdefghijk", True, transport, public_resolver)
    assert result[0] == "dead_404_410"
    assert "not found" in result[3]
    assert calls[0].startswith("https://www.youtube.com/oembed?url=")
    assert auditor.check_network("https://youtube.com.evil.test/watch?v=abcdefghijk", True, transport, public_resolver)[0] == "malformed"


@pytest.mark.parametrize("scheme", ["file:///etc/passwd", "ftp://example.com", "javascript:alert(1)", "data:text/plain,x"])
def test_unsupported_schemes(scheme):
    assert auditor.check_network(scheme, resolver=public_resolver)[0] == "malformed"


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.2.3", "169.254.169.254", "::1", "::ffff:127.0.0.1", "224.0.0.1", "0.0.0.0"])
def test_private_addresses_never_contacted(address):
    def resolver(host, port, **kwargs):
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, port))]

    def forbidden(*args):
        pytest.fail("unsafe address contacted")

    assert auditor.check_network("https://localhost/", transport=forbidden, resolver=resolver)[0] == "malformed"


def test_redirect_rechecks_ip_and_amazon_never_fetched():
    def resolver(host, port, **kwargs):
        ip = "10.0.0.1" if host == "evil.test" else "8.8.8.8"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    calls = []

    def transport(url, *args):
        calls.append(url)
        return 302, {"location": "http://evil.test/"}, b""

    # evil.test is a different registrable domain, so the redirect is reported as
    # cross-domain before the target is resolved; the target is never contacted.
    assert auditor.check_network("https://example.com", transport=transport, resolver=resolver)[0] == "redirect_cross_domain"
    assert len(calls) == 1

    def same_domain_transport(url, *args):
        calls.append(url)
        return 302, {"location": "https://www.example.com/"}, b""

    def same_domain_resolver(host, port, **kwargs):
        ip = "10.0.0.1" if host == "www.example.com" else "8.8.8.8"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    # A same-domain redirect target is still resolved and its private IP rejected.
    assert auditor.check_network("https://example.com", transport=same_domain_transport,
                                 resolver=same_domain_resolver)[0] == "malformed"
    assert len(calls) == 2
    assert auditor.check_network("https://www.amazon.com/dp/x", transport=transport, resolver=resolver)[0] == "skipped"
    assert len(calls) == 2


@pytest.mark.parametrize("host", ["amazon.com", "www.amazon.com", "smile.amazon.com", "amzn.to", "a.co"])
def test_amazon_hosts_are_never_fetched(host):
    def forbidden(*args, **kwargs):
        pytest.fail("Amazon store URL was fetched")

    assert auditor.check_network(f"https://{host}/dp/x", transport=forbidden, resolver=forbidden)[0] == "skipped"
    assert auditor.affiliate(f"https://{host}/dp/x?tag=YOURTAG-20", False)[0] == "KNOWN EXCEPTION"


@pytest.mark.parametrize("host", ["notamazon.com", "amazon.com.evil.test", "fakeamzn.to"])
def test_amazon_lookalikes_are_not_trusted(host):
    assert auditor.affiliate(f"https://{host}/?tag=YOURTAG-20", False)[1] == "malformed"


@pytest.mark.parametrize("tag", ["happyhousew0c-20", "HaPpYhOuSeW0C-20", "%68appyhousew0c-20", "YOURTAG-20&tag=happyhousew0c-20"])
def test_retired_tag(tag):
    assert auditor.affiliate(f"https://www.amazon.com/dp/x?tag={tag}", False)[0] == "FAIL"


def test_affiliates():
    url = "https://www.amazon.com/dp/x?tag=YOURTAG-20"
    assert auditor.affiliate(url, False)[0] == "KNOWN EXCEPTION"
    assert auditor.affiliate(url, True)[0] == "FAIL"
    assert auditor.affiliate("https://notamazon.com/?tag=YOURTAG-20", False)[1] == "malformed"
    assert auditor.affiliate("https://amazon.com/?tag=YOURTAG-20&tag=YOURTAG-20", False)[1] == "affiliate_drift"
    assert auditor.affiliate("https://amazon.com/dp/x", False)[1] == "affiliate_drift"
    assert auditor.affiliate("https://amazon.com/dp/x?tag=other", False)[1] == "affiliate_drift"


def test_posters_and_offline(tmp_path):
    (tmp_path / "posters").mkdir()
    (tmp_path / "posters" / "present.jpg").write_bytes(b"\xff\xd8\xff\xe0poster")
    records = [
        {"film_id": "a", "poster_local": "posters/present.jpg", "accuracy_source": "https://example.com"},
        {"film_id": "b", "poster_local": "posters/missing.jpg"},
        {"film_id": "c", "poster_local": "../escape.jpg"},
    ]

    def forbidden(*args, **kwargs):
        pytest.fail("offline mode made a network request")

    findings = auditor.audit(tmp_path, [("data.json", records)], offline=True, transport=forbidden, resolver=forbidden)
    assert [f["classification"] for f in findings].count("missing_poster") == 2
    assert {f["classification"] for f in findings} == {"ok", "missing_poster", "skipped"}


@pytest.mark.parametrize("contents", ['{"films":[],"films":[]}', '{"films":[],"x":NaN}', '{"films":[],"x":Infinity}', '{"films":'])
def test_invalid_json(tmp_path, contents):
    path = tmp_path / "data.json"
    path.write_text(contents)
    with pytest.raises(ValueError):
        auditor.load_catalog(path, "films")


def test_reports_and_determinism(tmp_path):
    (tmp_path / "posters").mkdir()
    (tmp_path / "posters" / "z.jpg").write_bytes(b"\xff\xd8\xff\xe0poster")
    findings = auditor.audit(tmp_path, [("data.json", [
        {"film_id": "z", "poster_local": "posters/z.jpg", "book_amazon_url": "https://amazon.com/?tag=YOURTAG-20"},
        {"film_id": "a", "poster_local": "missing"},
    ])], offline=True)
    markdown, encoded = auditor.reports(findings)
    payload = json.loads(encoded)
    assert payload["counts"]["FAIL"] == 1
    assert "KNOWN EXCEPTION [affiliate-placeholder]: 1" in markdown
    assert "## FAIL" in markdown
    assert set(payload["findings"][0]) == {"severity", "film_id", "source_file", "field", "url", "final_url", "status_code", "classification", "detail"}
    assert auditor.reports(findings) == (markdown, encoded)
    assert json.loads(auditor.reports(findings, "2024-01-01")[1])["checked_at"] == "2024-01-01"
    inputs = []
    auditor.write_reports(tmp_path / "out", tmp_path, inputs, (markdown, encoded))
    before = [(tmp_path / "out" / name).read_bytes() for name in ("audit-links.md", "audit-links.json")]
    auditor.write_reports(tmp_path / "out", tmp_path, inputs, (markdown, encoded))
    assert before == [(tmp_path / "out" / name).read_bytes() for name in ("audit-links.md", "audit-links.json")]


@pytest.mark.parametrize("alias", ["same", "symlink", "hardlink"])
def test_reject_output_aliases(tmp_path, alias):
    output = tmp_path / "out"
    output.mkdir()
    target = output / "audit-links.md" if alias == "same" else tmp_path / "input.json"
    target.write_text("unchanged")
    if alias == "symlink":
        (output / "audit-links.md").symlink_to(target)
    elif alias == "hardlink":
        os.link(target, output / "audit-links.md")
    with pytest.raises(ValueError):
        auditor.write_reports(output, tmp_path, [target.resolve()], ("x", "y"))
    assert target.read_text() == "unchanged"
    assert not (output / "audit-links.json").exists()


def test_output_directory_inside_posters(tmp_path):
    with pytest.raises(ValueError):
        auditor.write_reports(tmp_path / "posters" / "reports", tmp_path, [], ("x", "y"))


def test_cli_exit_codes(tmp_path, monkeypatch):
    monkeypatch.setattr(auditor, "ROOT", tmp_path)
    (tmp_path / "data.json").write_text(json.dumps({"films": []}))
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))
    (tmp_path / "posters").mkdir()
    (tmp_path / "posters" / "a.jpg").write_bytes(b"\xff\xd8\xff\xe0poster")
    args = ["--offline", "--output-dir", str(tmp_path / "out")]
    assert auditor.main(args) == 0
    (tmp_path / "data.json").write_text(json.dumps({"films": [{"poster_local": "posters/a.jpg"}]}))
    assert auditor.main(args) == 0
    (tmp_path / "data.json").write_text(json.dumps({"films": [{"poster_local": "missing"}]}))
    assert auditor.main(args) == 1
    (tmp_path / "data.json").write_text('{"films": [], "films": []}')
    assert auditor.main(args) == 2
    with pytest.raises(SystemExit) as exc:
        auditor.main([])
    assert exc.value.code == 2


# --- Contract tightening after the independent review of c244557 ---

JPEG = b"\xff\xd8\xff\xe0" + b"poster"


def make_posters(root):
    (root / "posters" / "extended").mkdir(parents=True, exist_ok=True)
    (root / "posters" / "a.jpg").write_bytes(JPEG)
    (root / "posters" / "extended" / "b.jpg").write_bytes(JPEG)


def offline_audit(root, records, source="data.json", strict=False):
    def forbidden(*args, **kwargs):
        pytest.fail("offline mode made a network or DNS request")

    return auditor.audit(root, [(source, records)], offline=True, strict=strict,
                         transport=forbidden, resolver=forbidden)


@pytest.mark.parametrize("url", [
    "https://example.com:0/a", "http://example.com:0/", "https://example.com:/a",
    "https://example.com:99999/", "https://example.com:abc/", "https://example.com:-1/",
    "javascript:alert(1)", "ftp://example.com/x", "file:///etc/passwd", "https:///nohost",
    "https://user:pw@example.com/x", "https://example.com/a b", "not a url", "",
])
def test_offline_mode_flags_malformed_urls_and_bad_ports(tmp_path, url):
    make_posters(tmp_path)
    findings = offline_audit(tmp_path, [{"film_id": "a", "poster_local": "posters/a.jpg",
                                         "accuracy_source": url + ";" if url else "https://example.com:0/"}])
    sources = [f for f in findings if f["field"] == "accuracy_source"]
    assert sources and all(f["classification"] == "malformed" and f["severity"] == "WARNING" for f in sources)


def test_port_zero_is_rejected_and_default_ports_still_parse():
    for url in ("https://example.com:0/a", "http://example.com:0/"):
        with pytest.raises(ValueError):
            auditor.parse_url(url)
    assert auditor.parse_url("https://example.com/a")[2] == 443
    assert auditor.parse_url("http://example.com/a")[2] == 80
    assert auditor.parse_url("https://example.com:8443/a")[2] == 8443
    assert auditor.parse_url("https://example.com:65535/a")[2] == 65535
    assert auditor.check_network("https://example.com:0/", transport=response(200), resolver=public_resolver)[0] == "malformed"


def test_offline_valid_urls_are_skipped_but_not_claimed_verified(tmp_path):
    make_posters(tmp_path)
    findings = offline_audit(tmp_path, [{"film_id": "a", "poster_local": "posters/a.jpg",
                                         "accuracy_source": "https://example.com/a; http://example.org/b",
                                         "trailer_url": "https://www.youtube.com/watch?v=T7O7BtBnsG4"}])
    urls = [f for f in findings if f["field"] in ("accuracy_source", "trailer_url")]
    assert len(urls) == 3
    assert all(f["classification"] == "skipped" and "not verified" in f["detail"] for f in urls)


@pytest.mark.parametrize("trailer", [
    "https://www.youtube.com/", "https://www.youtube.com/watch", "https://www.youtube.com/watch?v=",
    "https://www.youtube.com/watch?v=short", "https://www.youtube.com/results?search_query=x",
    "https://www.youtube.com/channel/UCabc", "https://youtu.be/", "https://vimeo.com/12345",
    "https://www.youtube.com/watch?v=T7O7BtBnsG4:0", "https://youtube.com.evil.test/watch?v=T7O7BtBnsG4",
])
def test_offline_malformed_trailer_shapes(tmp_path, trailer):
    make_posters(tmp_path)
    findings = offline_audit(tmp_path, [{"film_id": "a", "poster_local": "posters/a.jpg", "trailer_url": trailer}])
    item = [f for f in findings if f["field"] == "trailer_url"][0]
    assert (item["classification"], item["severity"]) == ("malformed", "WARNING")


@pytest.mark.parametrize("trailer", [
    "https://www.youtube.com/watch?v=T7O7BtBnsG4", "https://youtu.be/T7O7BtBnsG4",
    "https://www.youtube.com/embed/T7O7BtBnsG4", "https://www.youtube.com/shorts/T7O7BtBnsG4",
])
def test_valid_trailer_shapes_are_accepted(trailer):
    assert auditor.syntax_problem(trailer, trailer=True) is None


@pytest.mark.parametrize("status", [400, 401, 403])
def test_trailer_oembed_400_401_403_are_unknown_or_blocked(status):
    result = auditor.check_network("https://www.youtube.com/watch?v=abcdefghijk", True, response(status), public_resolver)
    assert result[0] == "unknown_or_blocked"
    assert result[2] == status
    assert "unverified" in result[3]


@pytest.mark.parametrize("status", [404, 410])
def test_trailer_oembed_404_410_stay_dead(status):
    assert auditor.check_network("https://www.youtube.com/watch?v=abcdefghijk", True, response(status), public_resolver)[0] == "dead_404_410"


def test_unknown_or_blocked_trailer_is_warning_not_fail(tmp_path):
    make_posters(tmp_path)
    findings = auditor.audit(tmp_path, [("data.json", [{"film_id": "a", "poster_local": "posters/a.jpg",
                                                        "trailer_url": "https://www.youtube.com/watch?v=abcdefghijk"}])],
                             transport=response(403), resolver=public_resolver)
    item = [f for f in findings if f["field"] == "trailer_url"][0]
    assert (item["classification"], item["severity"]) == ("unknown_or_blocked", "WARNING")
    assert auditor.check_network("https://example.com/", False, response(403), public_resolver)[0] == "blocked"


@pytest.mark.parametrize("tag", ["YOURTAG-20", "yourtag-20", "YourTag-20", "yOURtAG-20"])
def test_strict_placeholder_is_case_insensitive(tag):
    url = f"https://www.amazon.com/dp/x?tag={tag}"
    assert auditor.affiliate(url, True) == ("FAIL", "affiliate_placeholder",
                                            "KNOWN EXCEPTION [affiliate-placeholder]: unresolved owner decision")
    assert auditor.affiliate(url, False)[0] == "KNOWN EXCEPTION"


def test_strict_placeholder_case_insensitive_in_audit(tmp_path):
    make_posters(tmp_path)
    records = [{"film_id": "a", "poster_local": "posters/a.jpg",
                "book_amazon_url": "https://www.amazon.com/dp/x?tag=yourtag-20",
                "amazon_bluray_url": "https://www.amazon.com/dp/y?tag=YoUrTaG-20"}]
    strict = [f for f in offline_audit(tmp_path, records, strict=True) if f["classification"] == "affiliate_placeholder"]
    assert len(strict) == 2 and all(f["severity"] == "FAIL" for f in strict)
    loose = [f for f in offline_audit(tmp_path, records) if f["classification"] == "affiliate_placeholder"]
    assert len(loose) == 2 and all(f["severity"] == "KNOWN EXCEPTION" for f in loose)
    # Retired tag still wins, and duplicates are still drift.
    assert auditor.affiliate("https://amazon.com/?tag=yourtag-20&tag=happyhousew0c-20", True)[1] == "affiliate_retired"
    assert auditor.affiliate("https://amazon.com/?tag=yourtag-20&tag=YOURTAG-20", True)[1] == "affiliate_drift"


@pytest.mark.parametrize("record", [
    {"film_id": "a"},
    {"film_id": "a", "poster_local": None},
    {"film_id": "a", "poster_local": ""},
    {"film_id": "a", "poster_local": "   "},
])
def test_empty_or_missing_poster_path_is_flagged(tmp_path, record):
    make_posters(tmp_path)
    findings = offline_audit(tmp_path, [record])
    posters = [f for f in findings if f["field"] == "poster_local"]
    assert len(posters) == 1
    assert (posters[0]["classification"], posters[0]["severity"]) == ("missing_poster", "FAIL")


def test_missing_poster_flagged_in_extended_archive_too(tmp_path):
    findings = offline_audit(tmp_path, [{"film_id": "x", "poster_local": ""}], source="extended_archive.json")
    assert [(f["source_file"], f["classification"]) for f in findings] == [("extended_archive.json", "missing_poster")]


def test_non_string_poster_still_rejected(tmp_path):
    with pytest.raises(ValueError):
        offline_audit(tmp_path, [{"film_id": "a", "poster_local": 3}])


def test_poster_paths_limited_to_images_in_poster_directory(tmp_path):
    make_posters(tmp_path)
    (tmp_path / "index.html").write_text("<html></html>")
    (tmp_path / "posters" / "notes.txt").write_text("not an image")
    (tmp_path / "posters" / "fake.jpg").write_text("<html>not really a jpeg</html>")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "card.jpg").write_bytes(JPEG)
    cases = {
        "posters/a.jpg": "ok",
        "posters/extended/b.jpg": "ok",
        "index.html": "invalid_poster",
        "assets/card.jpg": "invalid_poster",
        "posters/notes.txt": "invalid_poster",
        "posters/fake.jpg": "invalid_poster",
        "posters": "invalid_poster",
        "posters/missing.jpg": "missing_poster",
        "posters/extended/missing.jpg": "missing_poster",
        "../escape.jpg": "missing_poster",
        "/etc/passwd": "missing_poster",
        "posters/../../escape.jpg": "missing_poster",
    }
    for poster, expected in cases.items():
        findings = offline_audit(tmp_path, [{"film_id": "a", "poster_local": poster}])
        assert findings[0]["classification"] == expected, poster
        assert findings[0]["severity"] == ("INFO" if expected == "ok" else "FAIL"), poster


def test_poster_symlink_escaping_poster_directory_is_flagged(tmp_path):
    make_posters(tmp_path)
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(JPEG)
    (tmp_path / "posters" / "link.jpg").symlink_to(outside)
    findings = offline_audit(tmp_path, [{"film_id": "a", "poster_local": "posters/link.jpg"}])
    assert (findings[0]["classification"], findings[0]["severity"]) == ("missing_poster", "FAIL")


def test_poster_exception_policy_is_not_hardcoded():
    source = Path(auditor.__file__).read_text(encoding="utf-8").lower()
    assert "eyes" not in source and "prize" not in source


def test_report_writes_are_atomic_on_replace_error(tmp_path, monkeypatch):
    output = tmp_path / "out"
    output.mkdir()
    (output / "audit-links.md").write_text("old markdown\n")
    (output / "audit-links.json").write_text("old json\n")

    def broken_replace(*args, **kwargs):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(auditor.os, "replace", broken_replace)
    with pytest.raises(OSError):
        auditor.write_reports(output, tmp_path, [], ("new markdown\n", "new json\n"))
    assert (output / "audit-links.md").read_text() == "old markdown\n"
    assert (output / "audit-links.json").read_text() == "old json\n"
    assert sorted(p.name for p in output.iterdir()) == ["audit-links.json", "audit-links.md"]


def test_report_writes_are_atomic_on_write_error(tmp_path, monkeypatch):
    output = tmp_path / "out"
    output.mkdir()
    (output / "audit-links.md").write_text("old markdown\n")
    (output / "audit-links.json").write_text("old json\n")
    real_create = auditor._create_temp
    calls = []

    def failing_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise OSError("simulated disk full")
        return real_create(*args, **kwargs)

    monkeypatch.setattr(auditor, "_create_temp", failing_second)
    with pytest.raises(OSError):
        auditor.write_reports(output, tmp_path, [], ("new markdown\n", "new json\n"))
    assert (output / "audit-links.md").read_text() == "old markdown\n"
    assert (output / "audit-links.json").read_text() == "old json\n"
    assert sorted(p.name for p in output.iterdir()) == ["audit-links.json", "audit-links.md"]


def test_atomic_write_replaces_existing_reports_and_leaves_no_temp_files(tmp_path):
    output = tmp_path / "out"
    output.mkdir()
    (output / "audit-links.md").write_text("old markdown\n")
    auditor.write_reports(output, tmp_path, [], ("new markdown\n", "new json\n"))
    assert (output / "audit-links.md").read_text() == "new markdown\n"
    assert (output / "audit-links.json").read_text() == "new json\n"
    assert sorted(p.name for p in output.iterdir()) == ["audit-links.json", "audit-links.md"]
    assert (output / "audit-links.json").stat().st_mode & 0o777 == 0o600


def test_cli_offline_malformed_url_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(auditor, "ROOT", tmp_path)
    make_posters(tmp_path)
    (tmp_path / "data.json").write_text(json.dumps({"films": [
        {"film_id": "a", "poster_local": "posters/a.jpg", "accuracy_source": "https://example.com:0/"}]}))
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))
    assert auditor.main(["--offline", "--output-dir", str(tmp_path / "out")]) == 0
    payload = json.loads((tmp_path / "out" / "audit-links.json").read_text())
    assert [f["classification"] for f in payload["findings"] if f["field"] == "accuracy_source"] == ["malformed"]


# --- Regression tests for the Copilot spot-check review (review 6491138788) ---

import http.server
import threading
import time


class _StallingHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.startswith("/404"):
            self.send_response(404)
        elif self.path.startswith("/410"):
            self.send_response(410)
        elif self.path.startswith("/302"):
            self.send_response(302)
            self.send_header("Location", "/ok")
        else:
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
            return
        self.send_header("Content-Length", "100")
        self.end_headers()
        self.wfile.flush()
        time.sleep(3)  # stall the body well past the client timeout


@pytest.fixture
def stalling_server(monkeypatch):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StallingHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(auditor, "TIMEOUT", 0.5)
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("path,status", [("/404", 404), ("/410", 410), ("/302", 302)])
def test_transport_keeps_status_when_error_or_redirect_body_stalls(stalling_server, path, status):
    port = stalling_server
    result = auditor.request(f"http://127.0.0.1:{port}{path}", "127.0.0.1", port, ["127.0.0.1"])
    assert result[0] == status
    if status == 302:
        assert result[1]["location"] == "/ok"


def test_transport_still_reads_success_bodies(stalling_server):
    port = stalling_server
    status, _, body = auditor.request(f"http://127.0.0.1:{port}/ok", "127.0.0.1", port, ["127.0.0.1"])
    assert (status, body) == (200, b"ok")


@pytest.mark.parametrize("status", [404, 410])
def test_dead_status_with_stalled_body_is_fail_and_exit_1(tmp_path, monkeypatch, stalling_server, status):
    port = stalling_server
    real_request = auditor.request

    def local_transport(url, host, port_, addresses):
        return real_request(f"http://127.0.0.1:{port}/{status}", "127.0.0.1", port, ["127.0.0.1"])

    monkeypatch.setattr(auditor, "ROOT", tmp_path)
    real_audit = auditor.audit
    # audit() binds its default transport/resolver at definition, so inject them here.
    monkeypatch.setattr(auditor, "audit", lambda *a, **k: real_audit(
        *a, **{**k, "transport": local_transport, "resolver": public_resolver}))
    (tmp_path / "posters").mkdir()
    (tmp_path / "posters" / "a.jpg").write_bytes(b"\xff\xd8\xff\xe0poster")
    (tmp_path / "data.json").write_text(json.dumps({"films": [
        {"film_id": "a", "poster_local": "posters/a.jpg", "accuracy_source": "https://example.com/gone"}]}))
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))
    out = tmp_path / "out"
    assert auditor.main(["--live", "--output-dir", str(out)]) == 1
    report = json.loads((out / "audit-links.json").read_text())
    item = [f for f in report["findings"] if f["field"] == "accuracy_source"][0]
    assert (item["classification"], item["severity"], item["status_code"]) == ("dead_404_410", "FAIL", status)


def test_redirect_with_stalled_body_is_followed(stalling_server):
    port = stalling_server
    real_request = auditor.request

    def transport(url, host, port_, addresses):
        path = "/302" if url.endswith("/start") else "/ok"
        return real_request(f"http://127.0.0.1:{port}{path}", "127.0.0.1", port, ["127.0.0.1"])

    assert auditor.check_network("https://example.com/start", transport=transport,
                                 resolver=public_resolver)[0] == "redirect_same_domain"


def test_transport_tries_every_validated_address(monkeypatch):
    attempts = []

    class FakeConnection:
        def __init__(self, host, port, **kwargs):
            self.host = host

        def request(self, *args, **kwargs):
            self._create_connection(None, 1)

        def getresponse(self):
            raise AssertionError("unreachable")

        def close(self):
            pass

    def fake_create_connection(address, timeout, source_address=None):
        attempts.append(address[0])
        raise ConnectionRefusedError()

    monkeypatch.setattr(auditor.http.client, "HTTPConnection", FakeConnection)
    monkeypatch.setattr(auditor.socket, "create_connection", fake_create_connection)
    with pytest.raises(ConnectionRefusedError):
        auditor.request("http://example.com/", "example.com", 80, ["2606:4700::1", "8.8.4.4"])
    assert attempts == ["2606:4700::1", "8.8.4.4"]


def test_transport_falls_back_to_reachable_address(monkeypatch):
    attempts = []

    class FakeResponse:
        status = 200

        def getheaders(self):
            return []

        def read(self, n):
            return b"ok"

    class FakeConnection:
        def __init__(self, host, port, **kwargs):
            self._create_connection = None

        def request(self, *args, **kwargs):
            self._create_connection(None, 1)

        def getresponse(self):
            return FakeResponse()

        def close(self):
            pass

    def fake_create_connection(address, timeout, source_address=None):
        attempts.append(address[0])
        if ":" in address[0]:
            raise OSError("network unreachable")
        return object()

    monkeypatch.setattr(auditor.http.client, "HTTPConnection", FakeConnection)
    monkeypatch.setattr(auditor.socket, "create_connection", fake_create_connection)
    assert auditor.request("http://example.com/", "example.com", 80, ["2606:4700::1", "8.8.4.4"])[0] == 200
    assert attempts == ["2606:4700::1", "8.8.4.4"]


def test_cross_domain_redirect_reported_when_target_dns_fails():
    def transport(*args):
        return 302, {"location": "https://nx-unrelated.invalid/"}, b""

    resolved = []

    def resolver(host, port, **kwargs):
        resolved.append(host)
        if host == "nx-unrelated.invalid":
            raise socket.gaierror("nxdomain")
        return public_resolver(host, port)

    result = auditor.check_network("https://example.com/", transport=transport, resolver=resolver)
    assert result[0] == "redirect_cross_domain"
    assert "nx-unrelated.invalid" not in resolved


def test_cross_domain_redirect_to_private_target_is_never_contacted():
    calls = []

    def transport(url, *args):
        calls.append(url)
        return 302, {"location": "http://169.254.169.254/"}, b""

    def resolver(host, port, **kwargs):
        if host == "169.254.169.254":
            pytest.fail("cross-domain target resolved")
        return public_resolver(host, port)

    assert auditor.check_network("https://example.com/", transport=transport, resolver=resolver)[0] == "redirect_cross_domain"
    assert calls == ["https://example.com/"]


def test_same_domain_redirect_dns_failure_stays_transient():
    def transport(*args):
        return 302, {"location": "https://www.example.com/x"}, b""

    def resolver(host, port, **kwargs):
        if host == "www.example.com":
            raise socket.gaierror()
        return public_resolver(host, port)

    assert auditor.check_network("https://example.com/", transport=transport, resolver=resolver)[0] == "transient"


ARTICLE_WITH_WIDGET = (b'<html><head><title>Battle of Agincourt</title>'
                       b'<script src="https://www.google.com/recaptcha/api.js"></script></head>'
                       b'<body><h1>Agincourt</h1><form><div class="g-recaptcha" data-sitekey="x"></div></form>'
                       + b"history " * 400 + b"</body></html>")


def test_article_with_embedded_captcha_widget_is_ok():
    assert auditor.check_network("https://example.com/a", transport=response(200, body=ARTICLE_WITH_WIDGET),
                                 resolver=public_resolver)[0] == "ok"


@pytest.mark.parametrize("body", [
    b"<html><title>CAPTCHA</title></html>",
    b"<p>Please complete the captcha to continue</p>",
    b"<p>solve the reCAPTCHA</p>",
    b"verify you are human",
    b"checking your browser",
    b"<title>Just a moment...</title><div id='cf-challenge'></div>",
])
def test_captcha_challenge_pages_are_blocked(body):
    assert auditor.check_network("https://example.com/a", transport=response(200, body=body),
                                 resolver=public_resolver)[0] == "blocked"


TRAILER = "https://www.youtube.com/watch?v=abcdefghijk"
VALID_OEMBED = b'{"type":"video","version":"1.0","title":"Trailer","html":"<iframe></iframe>","provider_name":"YouTube"}'


def test_valid_oembed_video_payload_is_ok():
    assert auditor.check_network(TRAILER, True, response(200, body=VALID_OEMBED), public_resolver)[0] == "ok"


@pytest.mark.parametrize("body", [
    b"{}", b'{"error":"x"}', b"<html>interstitial</html>", b"", b"[]", b'{"type":"rich","html":"<x>"}',
    b'{"type":"video"}', b'{"type":"video","title":"  "}', b'{"type":"video","type":"video","title":"x"}',
    b'{"type":"video","title":NaN}',
])
def test_invalid_oembed_success_payload_is_unverified_warning(body):
    result = auditor.check_network(TRAILER, True, response(200, body=body), public_resolver)
    assert result[0] == "unknown_or_blocked"
    assert "unverified" in result[3]


def test_invalid_oembed_payload_is_warning_in_audit(tmp_path):
    make_posters(tmp_path)
    findings = auditor.audit(tmp_path, [("data.json", [{"film_id": "a", "poster_local": "posters/a.jpg",
                                                        "trailer_url": TRAILER}])],
                             transport=response(200, body=b"{}"), resolver=public_resolver)
    item = [f for f in findings if f["field"] == "trailer_url"][0]
    assert (item["classification"], item["severity"]) == ("unknown_or_blocked", "WARNING")


def test_non_trailer_json_pages_are_not_oembed_validated():
    assert auditor.check_network("https://example.com/a.json", False, response(200, body=b"{}"),
                                 public_resolver)[0] == "ok"


def test_network_results_cached_per_url_and_mode(tmp_path):
    make_posters(tmp_path)
    calls = []

    def transport(url, *args):
        calls.append(url)
        return 200, {}, VALID_OEMBED

    shared = "https://example.com/time"
    records = [{"film_id": "a", "poster_local": "posters/a.jpg", "accuracy_source": shared, "sources": [shared],
                "trailer_url": TRAILER},
               {"film_id": "b", "poster_local": "posters/a.jpg", "accuracy_source": shared, "sources": [shared],
                "trailer_url": TRAILER}]
    findings = auditor.audit(tmp_path, [("data.json", records)], transport=transport, resolver=public_resolver)
    assert sum(1 for f in findings if f["url"] == shared) == 4
    assert sum(1 for f in findings if f["field"] == "trailer_url") == 2
    assert len(calls) == 2


# --- Copilot Round-2 regression coverage ---

import ctypes.util
import subprocess
import sys


def exact_host_fallback(monkeypatch):
    """Simulate a system without libpsl, where registrable domains fall back to exact hosts."""
    original = ctypes.util.find_library
    monkeypatch.setattr(ctypes.util, "find_library", lambda name: None if name == "psl" else original(name))
    auditor.registrable_domain.cache_clear()


def test_same_domain_redirect_private_ip_rejected_without_libpsl(monkeypatch):
    exact_host_fallback(monkeypatch)
    try:
        assert auditor.registrable_domain("www.example.com") == auditor.registrable_domain("example.com")
        calls = []

        def transport(url, *args):
            calls.append(url)
            return 302, {"location": "https://www.example.com/"}, b""

        def resolver(host, port, **kwargs):
            ip = "10.0.0.1" if host == "www.example.com" else "8.8.8.8"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

        assert auditor.check_network("https://example.com", transport=transport, resolver=resolver)[0] == "malformed"
        assert len(calls) == 1
        # The original same-domain test must also pass on the fallback.
        test_redirect_rechecks_ip_and_amazon_never_fetched()
    finally:
        monkeypatch.undo()
        auditor.registrable_domain.cache_clear()


@pytest.mark.parametrize("host", ["notamazon.com", "amazon.com.evil.test", "fakeamzn.to", "example.org"])
@pytest.mark.parametrize("tag", ["happyhousew0c-20", "HaPpYhOuSeW0C-20", "%68appyhousew0c-20",
                                 "YOURTAG-20&tag=happyhousew0c-20"])
def test_retired_tag_on_non_amazon_host_is_fail(host, tag):
    assert auditor.affiliate(f"https://{host}/?tag={tag}", False) == ("FAIL", "affiliate_retired", "retired affiliate tag")
    assert auditor.affiliate(f"https://{host}/?tag={tag}", True)[0] == "FAIL"


def test_non_amazon_host_without_retired_tag_still_warns():
    assert auditor.affiliate("https://notamazon.com/?tag=YOURTAG-20", False)[:2] == ("WARNING", "malformed")
    assert auditor.affiliate("https://notamazon.com/", False)[:2] == ("WARNING", "malformed")


def test_offline_audit_fails_on_retired_tag_on_non_amazon_host(tmp_path, monkeypatch):
    monkeypatch.setattr(auditor, "ROOT", tmp_path)
    (tmp_path / "posters").mkdir()
    (tmp_path / "posters" / "a.jpg").write_bytes(b"\xff\xd8\xff\xe0poster")
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))
    (tmp_path / "data.json").write_text(json.dumps({"films": [
        {"film_id": "a", "poster_local": "posters/a.jpg",
         "book_amazon_url": "https://notamazon.com/?tag=happyhousew0c-20"}]}))
    out = tmp_path / "out"
    assert auditor.main(["--offline", "--output-dir", str(out)]) == 1
    payload = json.loads((out / "audit-links.json").read_text())
    assert any(f["classification"] == "affiliate_retired" and f["severity"] == "FAIL" for f in payload["findings"])


def make_symlink_loop(tmp_path):
    (tmp_path / "loop_a").symlink_to(tmp_path / "loop_b")
    (tmp_path / "loop_b").symlink_to(tmp_path / "loop_a")
    return tmp_path / "loop_a" / "out"


def test_symlink_loop_output_dir_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(auditor, "ROOT", tmp_path)
    (tmp_path / "data.json").write_text(json.dumps({"films": []}))
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))
    (tmp_path / "posters").mkdir()
    assert auditor.main(["--offline", "--output-dir", str(make_symlink_loop(tmp_path))]) == 2
    err = capsys.readouterr().err
    assert err.startswith("audit error:") and "Traceback" not in err
    # Same behaviour through the real command line on whichever Python runs the tests.
    script = Path(auditor.__file__).resolve()
    result = subprocess.run([sys.executable, str(script), "--offline", "--output-dir",
                             str(tmp_path / "loop_b" / "out")], capture_output=True, text=True)
    assert result.returncode == 2
    assert "Traceback" not in result.stderr and result.stderr.startswith("audit error:")


# --- Round-3 fixes and hardening (Copilot review 6498821974 and residual gates) ---

import stat as stat_module


PUBLIC = lambda h, p, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", p))]


# r5048333090: retired tag detected before URL syntax validation.
@pytest.mark.parametrize("url", [
    "https://www.amazon.com:0/dp/x?tag=happyhousew0c-20",
    "https://www.amazon.com:0/dp/x?tag=%68appyhousew0c-20",
    "https://www.amazon.com:0/dp/x?tag=HaPpYhOuSeW0C-20",
    "https://www.amazon.com:99999/dp/x?tag=happyhousew0c-20",
    "https://www.amazon.com:/dp/x?tag=happyhousew0c-20",
    "http://[bad?tag=HaPpYhOuSeW0C-20",
    "ftp://www.amazon.com/x?tag=happyhousew0c-20",
    "https://user:pw@www.amazon.com/x?tag=happyhousew0c-20",
    "https://notamazon.com:0/?tag=happyhousew0c-20",
    "https://www.amazon.com:0/dp/x?a=1;tag=happyhousew0c-20",
])
@pytest.mark.parametrize("strict", [False, True])
def test_retired_tag_in_malformed_url_is_fail(url, strict):
    assert auditor.affiliate(url, strict)[:2] == ("FAIL", "affiliate_retired")


@pytest.mark.parametrize("url", [
    "https://www.amazon.com:0/dp/x?tag=YOURTAG-20",
    "https://www.amazon.com:0/dp/x",
    "http://[bad?tag=YOURTAG-20",
    "https://www.amazon.com:0/dp/x?tag=happyhousew0c-21",
])
def test_malformed_affiliate_url_without_retired_tag_still_warns(url):
    assert auditor.affiliate(url, False)[:2] == ("WARNING", "malformed")


def test_valid_affiliate_results_unchanged_by_early_retired_check():
    assert auditor.affiliate("https://www.amazon.com/dp/x?tag=YOURTAG-20", False)[0] == "KNOWN EXCEPTION"
    assert auditor.affiliate("https://www.amazon.com/dp/x?tag=happyhousew0c-20", False)[0] == "FAIL"
    assert auditor.affiliate("https://notamazon.com/?tag=YOURTAG-20", False)[1] == "malformed"


def test_cli_offline_fails_on_retired_tag_in_malformed_url(tmp_path, monkeypatch):
    monkeypatch.setattr(auditor, "ROOT", tmp_path)
    make_posters(tmp_path)
    (tmp_path / "data.json").write_text(json.dumps({"films": [
        {"film_id": "a", "poster_local": "posters/a.jpg",
         "amazon_bluray_url": "https://www.amazon.com:0/dp/x?tag=%68appyhousew0c-20"}]}))
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))
    out = tmp_path / "out"
    assert auditor.main(["--output-dir", str(out)]) == 1
    payload = json.loads((out / "audit-links.json").read_text())
    assert [(f["severity"], f["classification"]) for f in payload["findings"]
            if f["field"] == "amazon_bluray_url"] == [("FAIL", "affiliate_retired")]


# r5048333043: redirect destination domain checked before the hop limit.
def redirect_chain(final_location, same_domain_hops=5):
    def transport(url, *args):
        n = int(url.rsplit("/", 1)[1])
        if n < same_domain_hops:
            return 302, {"location": f"https://example.com/{n + 1}"}, b""
        return 302, {"location": final_location}, b""
    return transport


@pytest.mark.parametrize("final_location", [
    "https://unrelated.test/x",
    "https://www.unrelated.test/x",
    "//unrelated.test/x",
])
def test_cross_domain_redirect_past_hop_limit_is_fail(final_location):
    contacted = []

    def transport(url, *args):
        contacted.append(url)
        return redirect_chain(final_location)(url)

    result = auditor.check_network("https://example.com/0", transport=transport, resolver=PUBLIC)
    assert result[0] == "redirect_cross_domain"
    assert result[1] == "https:" + final_location if final_location.startswith("//") else final_location
    assert not any("unrelated" in url for url in contacted)


def test_same_domain_redirect_past_hop_limit_stays_transient():
    result = auditor.check_network("https://example.com/0", transport=redirect_chain("https://www.example.com/9"),
                                   resolver=PUBLIC)
    assert result[:2] == ("transient", "https://example.com/5")
    assert result[3] == "redirect hop limit exceeded"


def test_malformed_redirect_destination_past_hop_limit_is_malformed():
    result = auditor.check_network("https://example.com/0", transport=redirect_chain("ftp://example.com/9"),
                                   resolver=PUBLIC)
    assert result[0] == "malformed"


def test_cross_domain_redirect_past_hop_limit_fails_audit_and_cli(tmp_path, monkeypatch):
    monkeypatch.setattr(auditor, "ROOT", tmp_path)
    make_posters(tmp_path)
    (tmp_path / "data.json").write_text(json.dumps({"films": [
        {"film_id": "a", "poster_local": "posters/a.jpg", "accuracy_source": "https://example.com/0"}]}))
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))
    real_audit = auditor.audit
    chain = redirect_chain("https://unrelated.test/x")
    monkeypatch.setattr(auditor, "audit", lambda *a, **k: real_audit(
        *a, **{**k, "transport": chain, "resolver": PUBLIC}))
    out = tmp_path / "out"
    assert auditor.main(["--live", "--output-dir", str(out)]) == 1
    payload = json.loads((out / "audit-links.json").read_text())
    assert [(f["severity"], f["classification"]) for f in payload["findings"]
            if f["field"] == "accuracy_source"] == [("FAIL", "redirect_cross_domain")]


# r5048332992: IP literals compared exactly before public-suffix lookup.
@pytest.mark.parametrize("hide_libpsl", [False, True])
def test_redirect_between_distinct_ip_literals_is_cross_domain(monkeypatch, hide_libpsl):
    if hide_libpsl:
        exact_host_fallback(monkeypatch)
    auditor.registrable_domain.cache_clear()
    contacted = []

    def transport(url, *args):
        contacted.append(url)
        return (302, {"location": "https://8.8.1.1/"}, b"") if "1.1.1.1" in url else (200, {}, b"ok")

    result = auditor.check_network("https://1.1.1.1/", transport=transport,
                                   resolver=lambda h, p, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (h, p))])
    assert result[0] == "redirect_cross_domain"
    assert contacted == ["https://1.1.1.1/"]
    auditor.registrable_domain.cache_clear()


@pytest.mark.parametrize("hide_libpsl", [False, True])
def test_redirect_between_same_ip_literal_is_same_domain(monkeypatch, hide_libpsl):
    if hide_libpsl:
        exact_host_fallback(monkeypatch)
    auditor.registrable_domain.cache_clear()

    def transport(url, *args):
        return (302, {"location": "https://1.1.1.1/next"}, b"") if url.endswith("/") else (200, {}, b"ok")

    assert auditor.check_network("https://1.1.1.1/", transport=transport,
                                 resolver=lambda h, p, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (h, p))])[0] == "redirect_same_domain"
    auditor.registrable_domain.cache_clear()


def test_domain_key_ip_literals_and_names():
    assert auditor.domain_key("1.1.1.1") != auditor.domain_key("8.8.1.1")
    assert auditor.domain_key("1.1.1.1") == auditor.domain_key("1.1.1.1")
    assert auditor.domain_key("2606:4700:4700::1111") == auditor.domain_key("2606:4700:4700:0:0:0:0:1111")
    assert auditor.domain_key("2606:4700:4700::1111") != auditor.domain_key("2606:4700:4700::1001")
    assert auditor.domain_key("::ffff:1.1.1.1") == auditor.domain_key("1.1.1.1")
    assert auditor.domain_key("1.1.1.1") != auditor.domain_key("example.com")
    assert auditor.domain_key("www.example.com") == auditor.domain_key("example.com")


def test_ipv6_literal_redirect_to_other_ipv6_is_cross_domain():
    def transport(url, *args):
        return ((302, {"location": "https://[2606:4700:4700::1001]/"}, b"")
                if url.endswith("::1111]/") else (200, {}, b"ok"))

    def resolver(h, p, **k):
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (h, p, 0, 0))]

    assert auditor.check_network("https://[2606:4700:4700::1111]/", transport=transport,
                                 resolver=resolver)[0] == "redirect_cross_domain"


# Pinned directory descriptor, fchmod, and paired rollback.
def old_pair(tmp_path):
    output = tmp_path / "out"
    output.mkdir()
    (output / "audit-links.md").write_text("old markdown\n")
    (output / "audit-links.json").write_text("old json\n")
    return output


def test_second_replace_failure_rolls_back_first_report(tmp_path, monkeypatch):
    output = old_pair(tmp_path)
    real_replace = os.replace
    calls = []

    def fail_second(src, dst, *args, **kwargs):
        calls.append(dst)
        if len(calls) == 2:
            raise OSError("simulated failure replacing the second report")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(auditor.os, "replace", fail_second)
    with pytest.raises(OSError):
        auditor.write_reports(output, tmp_path, [], ("new markdown\n", "new json\n"))
    assert (output / "audit-links.md").read_text() == "old markdown\n"
    assert (output / "audit-links.json").read_text() == "old json\n"
    assert sorted(p.name for p in output.iterdir()) == ["audit-links.json", "audit-links.md"]


def test_second_replace_failure_removes_first_report_when_none_existed(tmp_path, monkeypatch):
    output = tmp_path / "out"
    real_replace = os.replace
    calls = []

    def fail_second(src, dst, *args, **kwargs):
        calls.append(dst)
        if len(calls) == 2:
            raise OSError("simulated failure replacing the second report")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(auditor.os, "replace", fail_second)
    with pytest.raises(OSError):
        auditor.write_reports(output, tmp_path, [], ("new markdown\n", "new json\n"))
    assert list(output.iterdir()) == []


def test_report_permissions_use_fchmod_not_path_chmod(tmp_path, monkeypatch):
    output = tmp_path / "out"

    def forbidden_chmod(*args, **kwargs):
        raise AssertionError("path-based chmod used")

    monkeypatch.setattr(auditor.os, "chmod", forbidden_chmod)
    seen = []
    real_fchmod = os.fchmod

    def recording_fchmod(fd, mode):
        seen.append((stat_module.S_ISREG(os.fstat(fd).st_mode), mode))
        return real_fchmod(fd, mode)

    monkeypatch.setattr(auditor.os, "fchmod", recording_fchmod)
    auditor.write_reports(output, tmp_path, [], ("m\n", "j\n"))
    assert seen == [(True, 0o600), (True, 0o600)]
    for name in ("audit-links.md", "audit-links.json"):
        assert (output / name).stat().st_mode & 0o777 == 0o600


def test_report_writes_go_through_pinned_directory_descriptor(tmp_path, monkeypatch):
    output = tmp_path / "out"
    calls = []
    real_replace = os.replace

    def recording_replace(src, dst, *args, **kwargs):
        calls.append((kwargs.get("src_dir_fd"), kwargs.get("dst_dir_fd")))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(auditor.os, "replace", recording_replace)
    auditor.write_reports(output, tmp_path, [], ("m\n", "j\n"))
    assert len(calls) == 2
    assert all(src is not None and src == dst for src, dst in calls)


def test_symlinked_output_directory_is_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    with pytest.raises(ValueError, match="unsafe output directory"):
        auditor.write_reports(link, tmp_path, [], ("m\n", "j\n"))
    with pytest.raises(ValueError, match="unsafe output directory"):
        auditor.write_reports(link / "sub", tmp_path, [], ("m\n", "j\n"))
    assert list(real.iterdir()) == []


def test_cli_symlinked_output_directory_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(auditor, "ROOT", tmp_path)
    make_posters(tmp_path)
    (tmp_path / "data.json").write_text(json.dumps({"films": []}))
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    assert auditor.main(["--output-dir", str(tmp_path / "link")]) == 2
    assert "audit error" in capsys.readouterr().err
    assert list(real.iterdir()) == []


def test_output_directory_swap_after_open_does_not_redirect_writes(tmp_path, monkeypatch):
    output = tmp_path / "out"
    output.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    real_create = auditor._create_temp
    swapped = []

    def swap_then_create(*args, **kwargs):
        if not swapped:
            swapped.append(True)
            output.rename(tmp_path / "moved")
            output.symlink_to(elsewhere)
        return real_create(*args, **kwargs)

    monkeypatch.setattr(auditor, "_create_temp", swap_then_create)
    auditor.write_reports(output, tmp_path, [], ("m\n", "j\n"))
    assert list(elsewhere.iterdir()) == []
    assert sorted(p.name for p in (tmp_path / "moved").iterdir()) == ["audit-links.json", "audit-links.md"]


# Query-string redaction in reports.
def report_item(**overrides):
    item = dict(severity="INFO", source_file="data.json", film_id="x", field="accuracy_source",
                url="https://example.com/a", final_url=None, status_code=200,
                classification="ok", detail="HTTP response received")
    item.update(overrides)
    return item


@pytest.mark.parametrize("param", ["token", "access_token", "api_key", "key", "auth", "session",
                                   "sessionid", "secret", "sig", "signature", "password", "X-Amz-Signature"])
def test_sensitive_query_values_redacted_in_both_reports(param):
    markdown, encoded = auditor.reports([report_item(
        url=f"https://example.com/a?{param}=SECRET123&tag=YOURTAG-20",
        final_url=f"https://example.com/b?{param}=SECRET123")])
    assert "SECRET123" not in markdown
    assert "SECRET123" not in encoded
    assert f"{param}=REDACTED" in markdown
    assert "tag=YOURTAG-20" in markdown
    assert json.loads(encoded)["findings"][0]["final_url"] == f"https://example.com/b?{param}=REDACTED"


def test_nested_url_query_in_final_url_is_redacted():
    markdown, encoded = auditor.reports([report_item(
        field="trailer_url",
        final_url="https://www.youtube.com/oembed?url=https%3A%2F%2Fexample.com%2F%3Ftoken%3DSECRET123&format=json")])
    assert "SECRET123" not in markdown and "SECRET123" not in encoded
    assert "format=json" in encoded


def test_urls_inside_detail_are_redacted():
    markdown, encoded = auditor.reports([report_item(detail="redirect to https://example.com/x?token=SECRET123")])
    assert "SECRET123" not in markdown and "SECRET123" not in encoded


def test_nonsensitive_query_parameters_are_kept():
    url = "https://www.youtube.com/watch?v=abcdefghijk&t=30"
    markdown, encoded = auditor.reports([report_item(url=url)])
    assert url in markdown and url in encoded


def test_cli_report_never_contains_token_value(tmp_path, monkeypatch):
    monkeypatch.setattr(auditor, "ROOT", tmp_path)
    make_posters(tmp_path)
    (tmp_path / "data.json").write_text(json.dumps({"films": [
        {"film_id": "a", "poster_local": "posters/a.jpg",
         "accuracy_source": "https://example.com/a?token=SECRET123"}]}))
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))
    out = tmp_path / "out"
    assert auditor.main(["--output-dir", str(out)]) == 0
    for name in ("audit-links.md", "audit-links.json"):
        text = (out / name).read_text()
        assert "SECRET123" not in text
        assert "token=REDACTED" in text


# Offline is the default.
def cli_root(tmp_path, monkeypatch):
    monkeypatch.setattr(auditor, "ROOT", tmp_path)
    make_posters(tmp_path)
    (tmp_path / "data.json").write_text(json.dumps({"films": [
        {"film_id": "a", "poster_local": "posters/a.jpg", "accuracy_source": "https://example.com/a"}]}))
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))


def record_network(monkeypatch):
    modes = []
    real_audit = auditor.audit

    def recording(*args, **kwargs):
        findings = real_audit(*args, **{**kwargs, "transport": lambda *a: (200, {}, b"ok"),
                                         "resolver": PUBLIC})
        modes.append(args[2] if len(args) > 2 else kwargs.get("offline"))
        return findings

    monkeypatch.setattr(auditor, "audit", recording)
    return modes


def test_cli_defaults_to_offline(tmp_path, monkeypatch):
    cli_root(tmp_path, monkeypatch)
    modes = record_network(monkeypatch)
    out = tmp_path / "out"
    assert auditor.main(["--output-dir", str(out)]) == 0
    assert modes == [True]
    payload = json.loads((out / "audit-links.json").read_text())
    assert [f["classification"] for f in payload["findings"] if f["field"] == "accuracy_source"] == ["skipped"]


@pytest.mark.parametrize("flag", ["--live", "--online"])
def test_cli_live_flag_enables_network_checks(tmp_path, monkeypatch, flag):
    cli_root(tmp_path, monkeypatch)
    modes = record_network(monkeypatch)
    out = tmp_path / "out"
    assert auditor.main([flag, "--output-dir", str(out)]) == 0
    assert modes == [False]
    payload = json.loads((out / "audit-links.json").read_text())
    assert [f["classification"] for f in payload["findings"] if f["field"] == "accuracy_source"] == ["ok"]


def test_cli_offline_flag_still_accepted(tmp_path, monkeypatch):
    cli_root(tmp_path, monkeypatch)
    modes = record_network(monkeypatch)
    assert auditor.main(["--offline", "--output-dir", str(tmp_path / "out")]) == 0
    assert modes == [True]


def test_cli_live_and_offline_together_rejected(tmp_path, monkeypatch):
    cli_root(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as exc:
        auditor.main(["--live", "--offline", "--output-dir", str(tmp_path / "out")])
    assert exc.value.code == 2


def test_workflow_runs_offline_unless_live_is_requested():
    # The CLI is offline unless --live/--online is given, so the workflow stays
    # offline by default as long as it passes --live only when its offline input
    # is explicitly false (or never passes --live at all).
    text = (Path(auditor.__file__).resolve().parent.parent / ".github" / "workflows" / "audit-links.yml").read_text()
    assert "--online" not in text
    if "--live" in text:
        assert 'if [ "$OFFLINE" = "false" ]; then args+=(--live); else args+=(--offline); fi' in text


# Round 4: sensitive values must not bypass redaction (synthetic markers only).
from urllib.parse import quote as _quote


def _both_reports(**overrides):
    markdown, encoded = auditor.reports([report_item(**overrides)])
    return markdown, encoded


def _assert_marker_absent(marker, **overrides):
    markdown, encoded = _both_reports(**overrides)
    assert marker not in markdown
    assert marker not in encoded
    return markdown, encoded


NESTED_SECRET = "https%3A%2F%2Fexample.invalid%2FTEST-MARK"


@pytest.mark.parametrize("param", ["token", "access_token", "api_key", "api%5Fkey", "sig", "X-Amz-Signature",
                                   "session", "password", "%74oken", "%2574oken"])
@pytest.mark.parametrize("value", [NESTED_SECRET, "https://example.invalid/TEST-MARK",
                                   "HTTPS%3A%2F%2Fexample.invalid%2FTEST-MARK",
                                   "%68ttps%3A%2F%2Fexample.invalid%2FTEST-MARK",
                                   "http%3A%2F%2Fexample.invalid%2F%3Fa%3DTEST-MARK"])
def test_sensitive_parameter_with_nested_url_value_is_redacted(param, value):
    for field in ("url", "final_url"):
        _, encoded = _assert_marker_absent("TEST-MARK", **{field: f"https://example.invalid/a?{param}={value}"})
        assert json.loads(encoded)["findings"][0][field] == f"https://example.invalid/a?{param}=REDACTED"
    _assert_marker_absent("TEST-MARK", detail=f"redirect to https://example.invalid/a?{param}={value}")


@pytest.mark.parametrize("query", [
    "a=1;token=TEST-MARK",
    "feature=share;token=TEST-MARK",
    "v=abc&feature=youtu.be;api_key=TEST-MARK",
    "q=TEST-MARK",
    "unknown=TEST-MARK",
    "next=%2F%3Ftoken%3DTEST-MARK",
    "url=TEST-MARK",
    "token%3DTEST-MARK",
    "=TEST-MARK",
])
def test_semicolon_unknown_and_freeform_query_values_are_redacted(query):
    _assert_marker_absent("TEST-MARK", url=f"https://example.invalid/a?{query}")
    _assert_marker_absent("TEST-MARK", final_url=f"https://example.invalid/a?{query}")
    _assert_marker_absent("TEST-MARK", detail=f"see https://example.invalid/a?{query} now")


def _deep_nested(levels, inner):
    value = inner
    for level in range(levels):
        value = f"https://n{level}.invalid/?url=" + _quote(value, safe="")
    return "https://example.invalid/?url=" + _quote(value, safe="")


def test_nested_url_beyond_depth_limit_fails_closed():
    for levels in (2, 3, 4):
        deep = _deep_nested(levels, "https://c.invalid/?token=TEST-MARK")
        _assert_marker_absent("TEST-MARK", url=deep)
        _assert_marker_absent("TEST-MARK", final_url=deep)
    # Depth is counted the same way when the nested secret sits in a fragment or credentials.
    _assert_marker_absent("TEST-MARK", url=_deep_nested(3, "https://c.invalid/#TEST-MARK"))
    _assert_marker_absent("TEST-MARK", url=_deep_nested(3, "https://u:TEST-MARK@c.invalid/"))


def test_nested_oembed_url_within_depth_is_still_redacted_recursively():
    markdown, encoded = _both_reports(
        final_url="https://www.youtube.com/oembed?url=https%3A%2F%2Fexample.com%2F%3Ftoken%3DSECRET123&format=json")
    assert "SECRET123" not in markdown and "SECRET123" not in encoded
    assert "format=json" in encoded
    assert "example.com" in encoded


@pytest.mark.parametrize("url", [
    "https://example.invalid/x#TEST-MARK",
    "https://example.invalid/x#access_token=TEST-MARK",
    "https://example.invalid/x?v=abc#access_token=TEST-MARK",
    "https://user:TEST-MARK@example.invalid/x",
    "https://TEST-MARK@example.invalid/x?v=abc",
    "https://user:TEST-MARK@example.invalid/x#page=2",
])
def test_fragment_and_credential_disclosure_is_redacted(url):
    _assert_marker_absent("TEST-MARK", url=url)
    _assert_marker_absent("TEST-MARK", final_url=url)
    _assert_marker_absent("TEST-MARK", detail=f"redirect to {url}")


def test_diagnostic_parameters_and_page_fragments_are_kept():
    for url in ("https://www.youtube.com/watch?v=abcdefghijk&t=30",
                "https://www.amazon.com/dp/B000?tag=YOURTAG-20",
                "https://example.invalid/doc.pdf#page=3;",
                "https://example.invalid/a?id=76953569;",
                "https://example.invalid/a?utm_source=x&utm_campaign=y"):
        markdown, encoded = _both_reports(url=url)
        assert url in markdown and url in encoded


def test_cli_reports_never_contain_nested_url_secret(tmp_path, monkeypatch):
    monkeypatch.setattr(auditor, "ROOT", tmp_path)
    make_posters(tmp_path)
    (tmp_path / "data.json").write_text(json.dumps({"films": [
        {"film_id": "a", "poster_local": "posters/a.jpg",
         "accuracy_source": "https://example.invalid/a?token=https%3A%2F%2Fexample.invalid%2FTEST-MARK",
         "sources": ["https://example.invalid/b?feature=share;api_key=TEST-MARK2",
                     "https://user:TEST-MARK3@example.invalid/c#TEST-MARK4"]}]}))
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))
    out = tmp_path / "out"
    assert auditor.main(["--offline", "--output-dir", str(out)]) == 0
    for name in ("audit-links.md", "audit-links.json"):
        text = (out / name).read_text()
        assert "TEST-MARK" not in text


# Round 4: output-path safety. ".." must not erase a symlink before the
# no-follow walk, and reports must never land inside posters.
def _poster_tree(tmp_path):
    root = tmp_path / "root"
    (root / "posters" / "sub").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "posters" / "link").symlink_to(outside)
    (root / "outlink").symlink_to(root / "posters")
    (root / "sublink").symlink_to(root / "posters" / "sub")
    return root, outside


def _snapshot(path):
    return sorted(str(p.relative_to(path)) for p in path.rglob("*") if not p.is_symlink())


@pytest.mark.parametrize("relative", [
    "posters/link/../reports",
    "posters/link/../../reports",
    "outlink/../reports",
    "posters/sub/../reports",
    "posters/reports",
    "posters/newsub/reports",
    "sublink/../newrep",
])
def test_output_dir_cannot_reach_posters_through_symlink_and_dotdot(tmp_path, relative):
    root, outside = _poster_tree(tmp_path)
    before_posters = _snapshot(root / "posters")
    with pytest.raises(ValueError):
        auditor.write_reports(root / relative, root, [], ("m\n", "j\n"))
    assert _snapshot(root / "posters") == before_posters
    assert list(outside.iterdir()) == []
    assert not (root / "reports").exists()


def test_symlinked_component_before_dotdot_is_refused_outside_posters(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    with pytest.raises(ValueError, match="unsafe output directory"):
        auditor.write_reports(tmp_path / "link" / ".." / "out", tmp_path, [], ("m\n", "j\n"))
    assert list(real.iterdir()) == []
    assert not (tmp_path / "out").exists()


def test_plain_dotdot_outside_posters_still_works(tmp_path):
    root, _ = _poster_tree(tmp_path)
    (root / "reports").mkdir()
    auditor.write_reports(root / "reports" / ".." / "out", root, [], ("m\n", "j\n"))
    auditor.write_reports(root / "posters" / ".." / "fine", root, [], ("m\n", "j\n"))
    auditor.write_reports(root / "posters" / "sub" / ".." / ".." / "ok3", root, [], ("m\n", "j\n"))
    for name in ("out", "fine", "ok3"):
        assert sorted(p.name for p in (root / name).iterdir()) == ["audit-links.json", "audit-links.md"]
    assert not (root / "posters" / "reports").exists()


def test_relative_output_dir_with_dotdot_is_checked(tmp_path, monkeypatch):
    root, outside = _poster_tree(tmp_path)
    monkeypatch.chdir(root)
    with pytest.raises(ValueError):
        auditor.write_reports(Path("posters/link/../reports"), root, [], ("m\n", "j\n"))
    assert not (root / "posters" / "reports").exists()
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("relative", ["posters/link/../reports", "outlink/../reports", "posters/sub/../reports"])
def test_cli_output_dir_symlink_dotdot_into_posters_exits_2(tmp_path, monkeypatch, capsys, relative):
    root, outside = _poster_tree(tmp_path)
    monkeypatch.setattr(auditor, "ROOT", root)
    (root / "posters" / "a.jpg").write_bytes(b"\xff\xd8\xff\xe0poster")
    (root / "data.json").write_text(json.dumps({"films": []}))
    (root / "extended_archive.json").write_text(json.dumps({"titles": []}))
    before_posters = _snapshot(root / "posters")
    assert auditor.main(["--offline", "--output-dir", str(root / relative)]) == 2
    assert "audit error" in capsys.readouterr().err
    assert _snapshot(root / "posters") == before_posters
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("url", [
    "https://example.invalid/?v=abc;TEST-MARK",
    "https://example.invalid/?TEST-MARK",
    "https://example.invalid/?v=abc&TEST-MARK",
    "https://example.invalid/x#page=1;TEST-MARK",
    "https://example.invalid/?feature=share;TEST-MARK;",
])
def test_bare_query_pieces_without_a_name_are_redacted(url):
    _assert_marker_absent("TEST-MARK", url=url)
    _assert_marker_absent("TEST-MARK", final_url=url)
    _assert_marker_absent("TEST-MARK", detail=f"see {url} now")


def test_trailing_semicolon_and_empty_pieces_are_kept():
    for url in ("https://example.invalid/a?id=76953569;", "https://example.invalid/doc.pdf#page=3;"):
        assert auditor.redact_url(url) == url


@pytest.mark.parametrize("url", [
    "https://example.invalid/path;jsessionid=TEST-MARK/x",
    "https://example.invalid/;TEST-MARK",
    "https://example.invalid/p;token=https%3A%2F%2Fx.invalid%2FTEST-MARK?v=1",
    "https://example.invalid/?url=https%3A%2F%2Fx.invalid%2F%3Bq%3DTEST-MARK",
])
def test_semicolon_matrix_parameters_in_path_are_redacted(url):
    _assert_marker_absent("TEST-MARK", url=url)
    _assert_marker_absent("TEST-MARK", final_url=url)


# Round 5: Dot #168 counterexamples and remaining path/write gaps (synthetic markers only).
def _assert_marker_absent_everywhere(url, marker="TEST-MARK"):
    from urllib.parse import unquote_plus
    for overrides in ({"url": url}, {"final_url": url}, {"detail": "redirect to " + url},
                      {"detail": "see " + url + " now"}):
        markdown, encoded = _both_reports(**overrides)
        for text in (markdown, encoded):
            decoded = text
            for _ in range(3):
                decoded = unquote_plus(decoded)
            assert marker not in text and marker not in decoded, (overrides, text)


@pytest.mark.parametrize("url", [
    "https://example.invalid/a#TEST-MARK?token=abc",
    "https://example.invalid/a#TEST-MARK?page=2",
    "https://example.invalid/a?v=1#TEST-MARK?x=1",
    "https://example.invalid/a#TEST-MARK%3Ftoken%3Dabc",
    "https://example.invalid/a#%54EST-MARK?token=abc",
    "https://example.invalid/?url=https%3A%2F%2Fx.invalid%2Fa%23TEST-MARK%3Ftoken%3Dabc",
])
def test_fragment_before_question_mark_is_redacted(url):
    _assert_marker_absent_everywhere(url)


@pytest.mark.parametrize("url", [
    "https://example.invalid/a?TEST-MARK=1",
    "https://example.invalid/a?TEST-MARK=",
    "https://example.invalid/a?v=1&TEST-MARK=1",
    "https://example.invalid/a?v=1;TEST-MARK=1",
    "https://example.invalid/a?%54EST-MARK=1",
    "https://example.invalid/a?%2554EST-MARK=1",
    "https://example.invalid/a#TEST-MARK=1",
    "https://example.invalid/p;TEST-MARK=1",
    "https://example.invalid/a?Test-Mark=1",
])
def test_secret_used_as_parameter_name_is_redacted(url):
    _assert_marker_absent_everywhere(url)


def test_plain_unknown_parameter_names_are_still_shown_with_redacted_values():
    assert auditor.redact_url("https://example.invalid/a?unknown=TEST-MARK&q=x") == \
        "https://example.invalid/a?unknown=REDACTED&q=REDACTED"
    assert auditor.redact_url("https://example.invalid/a?token=x") == "https://example.invalid/a?token=REDACTED"


@pytest.mark.parametrize("detail", [
    "redirect to //example.invalid/a?token=TEST-MARK",
    "redirect to //example.invalid/TEST-MARK",
    "see //example.invalid/a#TEST-MARK end",
    "(//example.invalid/reset/TEST-MARK/x)",
    "redirect to //user:TEST-MARK@example.invalid/a",
    "redirect to //example.invalid/a?v=TEST-MARK",
])
def test_protocol_relative_urls_in_detail_are_redacted(detail):
    markdown, encoded = _both_reports(detail=detail, url=detail, final_url=detail)
    assert "TEST-MARK" not in markdown and "TEST-MARK" not in encoded


def test_protocol_relative_url_itself_is_redacted():
    assert auditor.redact_url("//example.invalid/a?token=TEST-MARK") == "//example.invalid/a?token=REDACTED"
    assert auditor.redact_url("//user:TEST-MARK@example.invalid/a") == "//REDACTED@example.invalid/a"


def _deep(levels, inner):
    value = inner
    for level in range(levels):
        value = f"https://n{level}.invalid/p?url=" + _quote(value, safe="")
    return "https://example.invalid/?url=" + _quote(value, safe="")


@pytest.mark.parametrize("url", [
    "https://example.invalid/reset/TEST-MARK/x",
    "https://example.invalid/reset/%54EST-MARK/x",
    "https://example.invalid/reset/%2554EST-MARK/x",
    "https://example.invalid/t/ghp_TESTMARK0123456789abcdefghij",
    "https://example.invalid/h/0123456789abcdef0123456789abcdef",
    "https://example.invalid/r/aB3dE5fG6hI7jK8lM9nO0pQ1rS2t",
    "https://example.invalid/?url=https%3A%2F%2Fx.invalid%2Freset%2FTEST-MARK",
    "posters/TEST-MARK.jpg",
])
def test_secret_like_path_segments_are_redacted(url):
    marker = "TESTMARK" if "ghp_" in url else "TEST-MARK"
    if "0123456789abcdef" in url:
        marker = "0123456789abcdef0123456789abcdef"
    if "aB3dE5" in url:
        marker = "aB3dE5fG6hI7jK8lM9nO0pQ1rS2t"
    _assert_marker_absent_everywhere(url, marker)


@pytest.mark.parametrize("levels", [2, 3, 4])
def test_deep_nested_url_with_secret_path_segment_fails_closed(levels):
    _assert_marker_absent_everywhere(_deep(levels, "https://c.invalid/reset/TEST-MARK/x"))
    _assert_marker_absent_everywhere(_deep(levels, "https://c.invalid/plain/path"))


def test_ordinary_path_segments_are_kept():
    for url in ("https://www.amazon.com/dp/B00005JLXB?tag=YOURTAG-20",
                "https://example.invalid/19853-THE-FALL-OF-THE-ROMAN-EMPIRE",
                "https://example.invalid/files/UMagFall2017_Web.pdf",
                "posters/hw_12_years_a_slave_2013.jpg"):
        assert auditor.redact_url(url) == url


@pytest.mark.parametrize("url", [
    "https://example.invalid/a?v=TEST-MARK",
    "https://example.invalid/a?t=TEST-MARK",
    "https://example.invalid/a?tag=TEST-MARK",
    "https://example.invalid/a?id=TEST-MARK",
    "https://example.invalid/a?page=TEST-MARK",
    "https://example.invalid/a?format=TEST-MARK",
    "https://example.invalid/a?utm_source=TEST-MARK",
    "https://example.invalid/a?login=TEST-MARK",
    "https://example.invalid/a?v=%54EST-MARK",
    "https://example.invalid/a?list=TEST-MARK",
    "https://example.invalid/a?feature=TEST-MARK",
])
def test_token_like_values_under_allowed_names_are_redacted(url):
    _assert_marker_absent_everywhere(url)


def test_recognized_diagnostic_values_are_kept():
    for url in ("https://www.youtube.com/watch?v=abcdefghijk&t=30",
                "https://www.amazon.com/dp/B000?tag=YOURTAG-20",
                "https://example.invalid/a?id=76953569;",
                "https://example.invalid/a?utm_source=x&utm_campaign=y",
                "https://example.invalid/a?mode=VIEW&entry=CH045&pageId=T1_60",
                "https://example.invalid/a?licenseType=open-access&f=763352f2",
                "https://example.invalid/doc.pdf#page=3;"):
        assert auditor.redact_url(url) == url


def test_posters_check_permission_error_refuses_write(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "posters").mkdir(parents=True)
    real_stat = os.stat

    def denied(path, *args, **kwargs):
        if isinstance(path, (str, Path)) and str(path).endswith("posters") and not kwargs.get("dir_fd"):
            raise PermissionError(13, "simulated permission error")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(auditor.os, "stat", denied)
    with pytest.raises((ValueError, PermissionError)):
        auditor.write_reports(root / "out", root, [], ("m\n", "j\n"))
    monkeypatch.undo()
    assert not (root / "out" / "audit-links.md").exists()
    assert not (root / "out" / "audit-links.json").exists()


def test_posters_check_other_errors_refuse_write_but_missing_posters_is_allowed(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "posters").mkdir(parents=True)
    real_stat = os.stat

    def io_error(path, *args, **kwargs):
        if isinstance(path, (str, Path)) and str(path).endswith("posters") and not kwargs.get("dir_fd"):
            raise OSError(5, "simulated I/O error")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(auditor.os, "stat", io_error)
    with pytest.raises((ValueError, OSError)):
        auditor.write_reports(root / "out", root, [], ("m\n", "j\n"))
    monkeypatch.undo()
    assert not (root / "out").exists()
    missing_root = tmp_path / "no_posters"
    missing_root.mkdir()
    auditor.write_reports(missing_root / "out", missing_root, [], ("m\n", "j\n"))
    assert (missing_root / "out" / "audit-links.md").exists()


def test_posters_replaced_by_unreadable_entry_refuses_write(tmp_path, monkeypatch):
    if os.geteuid() == 0:
        pytest.skip("root bypasses directory permissions")
    root = tmp_path / "root"
    locked = root / "locked"
    (locked / "posters").mkdir(parents=True)
    (root / "posters").symlink_to(locked / "posters")
    locked.chmod(0)
    try:
        with pytest.raises((ValueError, PermissionError)):
            auditor.write_reports(root / "out", root, [], ("m\n", "j\n"))
    finally:
        locked.chmod(0o755)
    assert not (root / "out" / "audit-links.md").exists()


def _open_fds():
    """Open descriptors other than the one used to list /proc/self/fd itself."""
    listing = os.listdir("/proc/self/fd")
    targets = []
    for entry in listing:
        try:
            targets.append(os.readlink("/proc/self/fd/" + entry))
        except OSError:
            pass
    return sum(1 for target in targets if target != "/proc/self/fd")


def test_report_writes_do_not_leak_file_descriptors(tmp_path):
    output = tmp_path / "out"
    auditor.write_reports(output, tmp_path, [], ("m\n", "j\n"))
    before = _open_fds()
    for _ in range(25):
        auditor.write_reports(output, tmp_path, [], ("m2\n", "j2\n"))
    assert _open_fds() <= before  # a leak would add descriptors


def test_failed_rollback_keeps_recovery_copy_of_previous_report(tmp_path, monkeypatch):
    output = tmp_path / "out"
    output.mkdir()
    (output / "audit-links.md").write_text("old markdown\n")
    (output / "audit-links.json").write_text("old json\n")
    real_replace = os.replace

    def failing_replace(src, dst, *args, **kwargs):
        src_name, dst_name = str(src), str(dst)
        if dst_name == "audit-links.json" and ".bak." not in src_name:
            raise OSError("simulated failure of the second replace")
        if dst_name == "audit-links.md" and ".bak." in src_name:
            raise OSError("simulated rollback failure")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(auditor.os, "replace", failing_replace)
    before = _open_fds()
    with pytest.raises(OSError):
        auditor.write_reports(output, tmp_path, [], ("new markdown\n", "new json\n"))
    monkeypatch.undo()
    assert _open_fds() <= before  # a leak would add descriptors
    recoveries = sorted(output.glob(".audit-links.md.recovery*"))
    assert len(recoveries) == 1
    recovery = recoveries[0]
    assert recovery.name.startswith(".audit-links.md.recovery.")
    assert recovery.read_text() == "old markdown\n"
    assert recovery.stat().st_mode & 0o777 == 0o600
    assert (output / "audit-links.json").read_text() == "old json\n"
    leftovers = sorted(p.name for p in output.iterdir() if p.name.endswith(".tmp"))
    assert leftovers == []


def test_successful_rollback_leaves_no_recovery_files(tmp_path, monkeypatch):
    output = tmp_path / "out"
    output.mkdir()
    (output / "audit-links.md").write_text("old markdown\n")
    (output / "audit-links.json").write_text("old json\n")
    real_replace = os.replace

    def failing_second(src, dst, *args, **kwargs):
        if str(dst) == "audit-links.json" and ".bak." not in str(src):
            raise OSError("simulated failure of the second replace")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(auditor.os, "replace", failing_second)
    with pytest.raises(OSError):
        auditor.write_reports(output, tmp_path, [], ("new markdown\n", "new json\n"))
    monkeypatch.undo()
    assert (output / "audit-links.md").read_text() == "old markdown\n"
    assert sorted(p.name for p in output.iterdir()) == ["audit-links.json", "audit-links.md"]


def test_reports_are_written_owner_only(tmp_path):
    output = tmp_path / "out"
    auditor.write_reports(output, tmp_path, [], ("m\n", "j\n"))
    for name in ("audit-links.md", "audit-links.json"):
        assert (output / name).stat().st_mode & 0o777 == 0o600


# Round 5 follow-up: Copilot spot-check of b7cc904 (synthetic markers only).
@pytest.mark.parametrize("url", [
    "https://example.invalid/a?file=/reset/ghp_testmark0123456789abcdefghij",
    "https://example.invalid/a?file=%2Freset%2Fghp_testmark0123456789abcdefghij",
    "https://example.invalid/a?file=/reset/TEST-MARK",
    "https://example.invalid/a?utm_source=ghp_testmark0123456789abcdefghij",
    "https://example.invalid/a?list=ghp_testmark0123456789abcdefghij",
    "https://example.invalid/a?utm_content=xoxb-testmark-0123456789",
    "https://example.invalid/a?id=0123456789abcdef01234567",
])
def test_credential_like_values_under_allowed_names_are_redacted(url):
    marker = "TEST-MARK" if "TEST-MARK" in url else ("testmark" if "testmark" in url else "0123456789abcdef01234567")
    _assert_marker_absent_everywhere(url, marker)


@pytest.mark.parametrize("url", [
    "https://example.invalid/a?api_key_ghp_1234567890abcdef1234567890abcdef12345678=1",
    "https://example.invalid/a?token_github_pat_11ABCDEFG0123456789_abcdefghijklmnop=1",
    "https://example.invalid/a?v=1&session_xoxb-1234567890-abcdefghij=1",
])
def test_credential_embedded_in_parameter_name_redacts_whole_parameter(url):
    markdown, encoded = _both_reports(url=url, final_url=url, detail="redirect to " + url)
    for text in (markdown, encoded):
        assert "1234567890abcdef" not in text
        assert "11ABCDEFG0123456789" not in text
        assert "xoxb-1234567890" not in text
    assert auditor.redact_url(url).count("REDACTED") >= 1
    assert "ghp_" not in auditor.redact_url(url) and "github_pat_" not in auditor.redact_url(url)


# Round 6: Dot #179 follow-up (synthetic markers only).
@pytest.mark.parametrize("url", [
    "https://example.invalid/a?secret-TEST-MARK=1",
    "https://example.invalid/a?key_TEST-MARK=1",
    "https://example.invalid/a?token_TEST-MARK=1",
    "https://example.invalid/a?auth-TEST-MARK=1",
    "https://example.invalid/a?secret%2DTEST-MARK=1",
    "https://example.invalid/a?SECRET-TEST-MARK=1",
    "https://example.invalid/p;secret-TEST-MARK=1",
    "https://example.invalid/a#key_TEST-MARK=1",
    "https://example.invalid/a?v=1&password.TEST-MARK=x",
])
def test_sensitive_word_with_extra_text_in_parameter_name_is_redacted(url):
    _assert_marker_absent_everywhere(url)


def test_conventional_sensitive_parameter_names_are_still_shown():
    for param in ("token", "access_token", "api_key", "key", "auth", "session",
                  "sessionid", "secret", "sig", "signature", "password", "X-Amz-Signature"):
        url = f"https://example.invalid/a?{param}=SECRET123&tag=YOURTAG-20"
        assert auditor.redact_url(url) == f"https://example.invalid/a?{param}=REDACTED&tag=YOURTAG-20"


@pytest.mark.parametrize("url", [
    "https://example.invalid/a?v=TEST-MARK12",
    "https://example.invalid/a?list=TEST-MARK-ABC",
    "https://example.invalid/a?tag=TEST-MARK-20",
    "https://example.invalid/a?v=%54EST-MARK12",
    "https://example.invalid/a?list=TEST_MARK_ABC",
    "https://example.invalid/a?id=TEST-MARK-1",
    "https://example.invalid/a?utm_campaign=TEST-MARK-ABC",
    "https://example.invalid/a#list=TEST-MARK-ABC",
    "https://example.invalid/p;v=TEST-MARK12",
])
def test_uppercase_token_shaped_values_under_allowed_names_are_redacted(url):
    _assert_marker_absent_everywhere(url)


def test_reviewed_uppercase_controls_are_kept():
    for url in ("https://www.amazon.com/dp/B000?tag=YOURTAG-20",
                "https://www.amazon.com/dp/B000?tag=yourtag-20",
                "https://example.invalid/a?mode=VIEW&entry=CH045&pageId=T1_60",
                "https://www.youtube.com/watch?v=abcdefghijk&t=30"):
        assert auditor.redact_url(url) == url


@pytest.mark.parametrize("value", [
    "/reset/TEST-MARK",
    "/reset/TEST-MARK/x",
    "/reset/%54EST-MARK",
    "/h/0123456789abcdef0123456789abcdef",
])
def test_root_relative_paths_are_redacted_like_relative_paths(value):
    marker = "0123456789abcdef0123456789abcdef" if "0123" in value else "TEST-MARK"
    redacted = auditor.redact_url(value)
    assert marker not in redacted and "REDACTED" in redacted
    for overrides in ({"url": value}, {"final_url": value}, {"detail": value},
                      {"detail": "missing " + value}):
        markdown, encoded = _both_reports(**overrides)
        assert marker not in markdown and marker not in encoded, overrides


def test_root_relative_ordinary_paths_are_kept():
    for value in ("/posters/hw_12_years_a_slave_2013.jpg", "/docs/index.html"):
        assert auditor.redact_url(value) == value
        assert auditor.redact_text("see " + value) == "see " + value


def _chain(kinds, inner):
    from urllib.parse import quote
    value = inner
    for i, kind in enumerate(kinds):
        sep = ";" if kind == "m" else "?"
        value = f"https://n{i}.invalid/p{sep}url=" + quote(value, safe="")
    return value


@pytest.mark.parametrize("kinds", ["mmm", "mmmm", "qmq", "mqq", "mmq", "qmm", "mqm"])
def test_nested_urls_in_matrix_parameters_count_toward_depth_limit(kinds):
    # A plain nested path is dropped as a whole once it is deeper than the
    # two-level limit, whether the nesting goes through "?" or ";" parameters.
    inner = "https://deep.invalid/plain/TESTMARKPLAIN"
    _assert_marker_absent_everywhere(_chain(kinds, inner), "TESTMARKPLAIN")
    assert "TESTMARKPLAIN" not in auditor.redact_url(_chain("qqq", inner))


def test_nested_urls_in_matrix_parameters_within_depth_are_still_redacted():
    _assert_marker_absent_everywhere(_chain("mm", "https://deep.invalid/p;token=TEST-MARK"))
    _assert_marker_absent_everywhere(_chain("mm", "https://deep.invalid/reset/TEST-MARK"))
    oembed = "https://www.youtube.com/oembed?url=https%3A%2F%2Fwww.youtube.com%2Fwatch%3Fv%3Dabcdefghijk&format=json"
    assert auditor.redact_url(oembed) == oembed


def test_secret_segment_docstring_matches_regex_threshold():
    assert auditor._OPAQUE_RUN.pattern == "[A-Za-z0-9_-]{24,}"
    assert "24 or more" in auditor._secret_like_segment.__doc__
    assert "32 or more" not in auditor._secret_like_segment.__doc__


def _failing_rollback_run(output, root, monkeypatch, old_markdown):
    (output / "audit-links.md").write_text(old_markdown)
    (output / "audit-links.json").write_text("old json\n")
    real_replace = os.replace

    def failing_replace(src, dst, *args, **kwargs):
        src_name, dst_name = str(src), str(dst)
        if dst_name == "audit-links.json" and ".bak." not in src_name:
            raise OSError("simulated failure of the second replace")
        if dst_name == "audit-links.md" and ".bak." in src_name:
            raise OSError("simulated rollback failure")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(auditor.os, "replace", failing_replace)
    try:
        with pytest.raises(OSError):
            auditor.write_reports(output, root, [], ("new markdown\n", "new json\n"))
    finally:
        monkeypatch.undo()


def test_recovery_files_from_earlier_failed_runs_are_never_overwritten(tmp_path, monkeypatch):
    output = tmp_path / "out"
    output.mkdir()
    _failing_rollback_run(output, tmp_path, monkeypatch, "first generation\n")
    _failing_rollback_run(output, tmp_path, monkeypatch, "second generation\n")
    recoveries = sorted(p for p in output.iterdir() if p.name.startswith(".audit-links.md.recovery"))
    assert len(recoveries) == 2
    assert sorted(p.read_text() for p in recoveries) == ["first generation\n", "second generation\n"]
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in recoveries)


def test_recovery_name_collision_does_not_replace_existing_file(tmp_path, monkeypatch):
    output = tmp_path / "out"
    output.mkdir()
    existing = output / (".audit-links.md.recovery." + "0" * 16)
    existing.write_text("earlier recovery\n")
    # Every random suffix collides with the existing recovery file.
    monkeypatch.setattr(auditor.secrets, "token_hex", lambda n: "0" * (2 * n))
    (output / "audit-links.md").write_text("new recovery\n")
    (output / "audit-links.json").write_text("old json\n")
    real_replace = os.replace

    def failing_replace(src, dst, *args, **kwargs):
        src_name, dst_name = str(src), str(dst)
        if dst_name == "audit-links.json" and ".bak." not in src_name:
            raise OSError("simulated failure of the second replace")
        if dst_name == "audit-links.md" and ".bak." in src_name:
            raise OSError("simulated rollback failure")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(auditor.os, "replace", failing_replace)
    with pytest.raises(OSError):
        auditor.write_reports(output, tmp_path, [], ("new markdown\n", "new json\n"))
    monkeypatch.undo()
    assert existing.read_text() == "earlier recovery\n"
    others = [p for p in output.iterdir() if p != existing and p.read_text() == "new recovery\n"]
    assert others, sorted(p.name for p in output.iterdir())


def test_directory_sync_failure_after_publish_keeps_previous_reports(tmp_path, monkeypatch):
    output = tmp_path / "out"
    output.mkdir()
    (output / "audit-links.md").write_text("old markdown\n")
    (output / "audit-links.json").write_text("old json\n")
    real_fsync = os.fsync

    def failing_dir_fsync(fd):
        if os.path.isdir(f"/proc/self/fd/{fd}"):
            raise OSError(5, "simulated directory sync failure")
        return real_fsync(fd)

    monkeypatch.setattr(auditor.os, "fsync", failing_dir_fsync)
    with pytest.raises(OSError):
        auditor.write_reports(output, tmp_path, [], ("new markdown\n", "new json\n"))
    monkeypatch.undo()
    kept = {p.read_text() for p in output.iterdir()
            if p.name.startswith(".audit-links.md.recovery") or p.name.startswith(".audit-links.json.recovery")}
    assert kept == {"old markdown\n", "old json\n"}
    assert not [p for p in output.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.parametrize("address", ["fec0::1", "feff::1", "FECO::abcd"])
def test_ipv6_site_local_addresses_are_rejected_by_live_guard(address):
    def resolver(host, port, **kwargs):
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, port))]

    with pytest.raises(ValueError):
        auditor.public_addresses("example.invalid", 443, resolver=resolver)


def test_public_ipv6_address_is_still_accepted_by_live_guard():
    def resolver(host, port, **kwargs):
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:4700:4700::1111", port))]

    assert auditor.public_addresses("example.invalid", 443, resolver=resolver) == ["2606:4700:4700::1111"]


def test_readme_documents_recovery_limits_and_no_concurrent_runs():
    readme = (Path(auditor.__file__).resolve().parent / "README_AUDIT_LINKS.md").read_text()
    assert "Concurrent runs" in readme and "not supported" in readme
    assert ".recovery.<random>" in readme
    assert "directory sync" in readme


# Round 6 follow-up: Copilot spot-check of a82693b, three high findings (synthetic markers only).
@pytest.mark.parametrize("url", [
    "https://example.invalid/reset%2Fghp_testmark0123456789abcdefghij",
    "https://example.invalid/reset%252Fghp_testmark0123456789abcdefghij",
    "https://example.invalid/reset%2FTEST-MARK",
    "https://example.invalid/reset%2F0123456789abcdef0123456789abcdef",
])
def test_encoded_slash_in_path_does_not_hide_secret_subsegment(url):
    marker = ("testmark" if "testmark" in url else "TEST-MARK" if "TEST-MARK" in url
              else "0123456789abcdef0123456789abcdef")
    _assert_marker_absent_everywhere(url, marker)


@pytest.mark.parametrize("url", [
    " https://user:TEST-MARK@example.invalid/a",
    "\thttps://user:TEST-MARK@example.invalid/a",
    "https://user:TEST-MARK@example.invalid/a ",
])
def test_surrounding_whitespace_does_not_bypass_credential_redaction(url):
    for overrides in ({"url": url}, {"final_url": url}):
        markdown, encoded = _both_reports(**overrides)
        assert "TEST-MARK" not in markdown and "TEST-MARK" not in encoded
    assert auditor.redact_url(url).strip() == "https://REDACTED@example.invalid/a"
    assert auditor.redact_url(url)[:1] == url[:1] or auditor.redact_url(url)[-1:] == url[-1:]


def test_parser_error_details_do_not_quote_credentials(tmp_path):
    bad = "https://user:TEST-MARK@example.invalid\uff0f/a"
    (tmp_path / "data.json").write_text(json.dumps({"films": [
        {"film_id": "x", "title": "x", "accuracy_source": bad}]}))
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))
    findings = auditor.audit(tmp_path, [
        ("data.json", auditor.load_catalog(tmp_path / "data.json", "films")),
        ("extended_archive.json", auditor.load_catalog(tmp_path / "extended_archive.json", "titles")),
    ], offline=True)
    markdown, encoded = auditor.reports(findings)
    assert "TEST-MARK" not in markdown and "TEST-MARK" not in encoded
    details = [f["detail"] for f in findings if f["url"] == bad]
    assert details and all(d == "invalid URL: URL cannot be parsed" for d in details)
