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


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_youtube_oembed(status):
    calls = []

    def transport(url, *args):
        calls.append(url)
        return status, {}, b""

    result = auditor.check_network("https://www.youtube.com/watch?v=abc", True, transport, public_resolver)
    assert result[0] == "dead_404_410"
    assert "unavailable" in result[3]
    assert calls[0].startswith("https://www.youtube.com/oembed?url=")
    assert auditor.check_network("https://youtube.com.evil.test/watch?v=x", True, transport, public_resolver)[0] == "malformed"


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
    (tmp_path / "posters" / "present.jpg").write_bytes(b"poster")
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
    findings = auditor.audit(tmp_path, [("data.json", [
        {"film_id": "z", "book_amazon_url": "https://amazon.com/?tag=YOURTAG-20"},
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
    args = ["--offline", "--output-dir", str(tmp_path / "out")]
    assert auditor.main(args) == 0
    (tmp_path / "data.json").write_text(json.dumps({"films": [{"poster_local": "missing"}]}))
    assert auditor.main(args) == 1
    (tmp_path / "data.json").write_text('{"films": [], "films": []}')
    assert auditor.main(args) == 2
    with pytest.raises(SystemExit) as exc:
        auditor.main([])
    assert exc.value.code == 2
