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

    assert auditor.check_network("https://example.com", transport=transport, resolver=resolver)[0] == "malformed"
    assert len(calls) == 1
    assert auditor.check_network("https://www.amazon.com/dp/x", transport=transport, resolver=resolver)[0] == "skipped"
    assert len(calls) == 1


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

    def broken_replace(*args):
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
    real_mkstemp = auditor.tempfile.mkstemp
    calls = []

    def failing_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise OSError("simulated disk full")
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr(auditor.tempfile, "mkstemp", failing_second)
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
    assert (output / "audit-links.json").stat().st_mode & 0o777 == 0o644


def test_cli_offline_malformed_url_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(auditor, "ROOT", tmp_path)
    make_posters(tmp_path)
    (tmp_path / "data.json").write_text(json.dumps({"films": [
        {"film_id": "a", "poster_local": "posters/a.jpg", "accuracy_source": "https://example.com:0/"}]}))
    (tmp_path / "extended_archive.json").write_text(json.dumps({"titles": []}))
    assert auditor.main(["--offline", "--output-dir", str(tmp_path / "out")]) == 0
    payload = json.loads((tmp_path / "out" / "audit-links.json").read_text())
    assert [f["classification"] for f in payload["findings"] if f["field"] == "accuracy_source"] == ["malformed"]
