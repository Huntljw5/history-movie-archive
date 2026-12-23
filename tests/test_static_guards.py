import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tools import check_static_guards as guards


ANALYTICS_SOURCE = """
window.goatcounter = {
  path: function(p) {
    var base = p.split('?')[0];
    var h = (location.hash || '').trim();
    if (/^#(pair|film|view)=/.test(h)) return base + h;
    var view = new URLSearchParams(location.search).get('view');
    return view ? base + '?view=' + encodeURIComponent(view) : base;
  }
};
"""


def test_missing_baseline_file_fails(tmp_path):
    (tmp_path / "present.txt").write_text("ok", encoding="utf-8")
    errors = guards.check_inventory(tmp_path, ["present.txt", "missing.txt"])
    assert errors == ["inventory: missing required file missing.txt"]


@pytest.mark.parametrize("invalid", ['{"film":1,"film":2}', '{"value":NaN}', '{"value":Infinity}'])
def test_nonstandard_or_duplicate_json_is_rejected(invalid):
    with pytest.raises(ValueError):
        guards.strict_json_loads(invalid)


def test_embedded_json_blocks_reject_duplicate_keys():
    parser = guards.ScriptAndLinkParser()
    parser.feed('<script type="application/ld+json">{"name":1,"name":2}</script>')
    errors = []
    guards._check_embedded_json(parser, errors)
    assert errors and "duplicate JSON key" in errors[0]


def test_global_css_tokens_need_both_theme_definitions():
    assert guards.check_css(
        'html[data-theme="light"] { --panel: white; } .dialog { color: var(--panel); }'
    )
    assert guards.check_css(
        'html[data-theme="dark"] { --panel: black; } .dialog { color: var(--panel); }'
    )
    assert guards.check_css(
        'html[data-theme="dark"] .unrelated { --panel: black; } '
        '.dialog { color: var(--panel); }'
    )
    assert not guards.check_css(
        ':root { --panel: white; } html[data-theme="dark"] { --panel: black; } '
        '.dialog { color: var(--panel); }'
    )
    assert not guards.check_css(
        '.dialog { --panel: white; color: var(--panel); }'
    )


@pytest.mark.parametrize("selector", [
    "body > *",
    "html body > *",
    "html[data-theme] body > *",
    "body *",
    "main",
    "body",
])
def test_unscoped_print_hiding_fails(selector):
    css = f"@media print {{ {selector} {{ display: none !important; }} }}"
    assert guards.check_print_css(css)


def test_targeted_print_hiding_passes():
    css = (
        "@media print { body.wl-printing > *:not(#wlSyllabusDlg) "
        "{ display: none !important; } }"
    )
    assert not guards.check_print_css(css)


def test_affiliate_placeholder_shipping_fixture_and_strict_modes(capsys):
    url = "https://www.amazon.com/dp/0000000000?tag=YOURTAG-20"
    errors, count = guards.check_affiliate_urls([url], "fixture.json")
    assert not errors
    assert count == 1
    assert "KNOWN EXCEPTION [affiliate-placeholder] count=1" in capsys.readouterr().out

    errors, count = guards.check_affiliate_urls([url], "synthetic", fixture_mode=True)
    assert not errors and count == 1
    assert "KNOWN EXCEPTION [affiliate-placeholder] count=1" in capsys.readouterr().out

    errors, _ = guards.check_affiliate_urls([url], "shipping", strict=True)
    assert any("KNOWN EXCEPTION [affiliate-placeholder]" in error for error in errors)


def test_retired_tag_is_always_rejected():
    errors, _ = guards.check_affiliate_urls(
        ["https://amazon.com/dp/123?tag=" + ("HappyHouseW" + "0C-20")], "catalog"
    )
    assert any("retired affiliate tag" in error for error in errors)


def test_encoded_and_duplicate_tag_parameters_are_detected():
    encoded = "https://amazon.com/dp/123?%74ag=YOURTAG-20"
    errors, count = guards.check_affiliate_urls([encoded], "catalog")
    assert not errors and count == 1

    duplicate = "https://amazon.com/dp/123?tag=one&%74ag=two"
    errors, _ = guards.check_affiliate_urls([duplicate], "catalog")
    assert any("duplicate Amazon tag parameters" in error for error in errors)


def test_host_containing_amazon_is_not_amazon():
    errors, count = guards.check_affiliate_urls(
        ["https://amazon.example/dp/123?tag=YOURTAG-20"], "catalog"
    )
    assert not errors and count == 0


def test_unapproved_amazon_region_is_rejected():
    errors, _ = guards.check_affiliate_urls(
        ["https://www.amazon.co.uk/dp/123?tag=owner-tag"], "catalog"
    )
    assert any("Amazon host is not permitted" in error for error in errors)


def test_node_harness_failure_and_script_throw():
    errors, _ = guards.run_analytics("/path/that/does/not/exist", ANALYTICS_SOURCE, True)
    assert any("Node harness could not run" in error for error in errors)

    throwing = "window.goatcounter = {path: function() { throw new Error('synthetic'); }};"
    errors, _ = guards.run_analytics(shutil.which("node"), throwing, True)
    assert any("Node harness failed" in error for error in errors)


def test_node_harness_timeout_and_malformed_result(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 4)

    monkeypatch.setattr(guards.subprocess, "run", timeout)
    errors, _ = guards.run_analytics("node", ANALYTICS_SOURCE, True)
    assert any("Node harness timed out" in error for error in errors)

    def malformed(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 0, "not-json", "")

    monkeypatch.setattr(guards.subprocess, "run", malformed)
    errors, _ = guards.run_analytics("node", ANALYTICS_SOURCE, True)
    assert any("malformed Node result" in error for error in errors)


def test_node_harness_rejects_sentinel_leakage():
    leaking = """
    window.goatcounter = {
      path: function(p) { return p + location.hash; }
    };
    """
    errors, _ = guards.run_analytics(shutil.which("node"), leaking, True)
    assert any("leaks selected ID or transformed sentinel" in error for error in errors)


@pytest.mark.parametrize("encoded_id", [
    "hw%3Astale-import%3A2046",
    "hw%253Astale-import%253A2046",
])
def test_node_harness_rejects_encoded_sentinel_leakage(encoded_id):
    leaking = (
        "window.goatcounter = {path: function() { return '"
        + encoded_id + "'; }};"
    )
    errors, _ = guards.run_analytics(shutil.which("node"), leaking, True)
    assert any("leaks selected ID or transformed sentinel" in error for error in errors)


def test_analytics_routes_match_exact_expected_paths():
    errors, warnings = guards.run_analytics(shutil.which("node"), ANALYTICS_SOURCE, True)
    assert not errors, errors
    assert len([warning for warning in warnings if "RELEASE BLOCKER" in warning]) == 9


def test_analytics_validated_fixture_rejects_bad_routes():
    source = """
    window.goatcounter = { path: function(p) {
      const base = p.split("?")[0];
      const h = location.hash;
      if (["#pair=P01", "#film=hw:dunkirk:2017", "#view=books"].includes(h))
        return base + h;
      const view = new URLSearchParams(location.search).get("view");
      return view === "books" ? base + "?view=books" : base;
    }};
    """
    errors, warnings = guards.run_analytics(shutil.which("node"), source, True)
    assert not errors, errors
    assert not warnings


def test_required_node_does_not_fall_back_to_static_mode():
    errors, warnings = guards.run_analytics(None, ANALYTICS_SOURCE, True)
    assert any("Node.js is unavailable" in error for error in errors)
    assert not warnings


def test_static_only_mode_is_labeled_unverified():
    errors, warnings = guards.run_analytics(None, ANALYTICS_SOURCE, False)
    assert not errors
    assert warnings and "UNVERIFIED (static-only)" in warnings[0]


def test_html_extraction_includes_javascript_but_skips_data_blocks():
    source = """
    <script type="application/ld+json">{}</script>
    <script type="module">window.moduleScript = true;</script>
    <script type="application/json">{}</script>
    <script>window.classicScript = true;</script>
    """
    parser = guards.ScriptAndLinkParser()
    parser.feed(source)
    executable = [script for kind, script in parser.scripts if guards._is_js_script(kind)]
    assert len(executable) == 2
    assert guards._is_js_script("text/javascript; charset=utf-8")


def test_malformed_catalog_schema_reports_errors_without_raising(tmp_path):
    master = {
        "project": "", "version": "", "films": [{
            "film_id": [], "pair_role": [], "book_isbn13": "9780062792143",
            "book_amazon_url": [],
        }],
        "pairs": [{"pair_id": [], "film_a_id": [], "film_b_id": []}],
        "collections": [{"collection_id": [], "film_ids": [], "pair_ids": {}}],
        "debates": [], "lenses": [],
    }
    extended = {
        "version": "", "count": 0, "buckets": [],
        "titles": [{"film_id": [], "book_isbn13": []}],
    }
    errors = []
    guards._check_catalog(master, extended, tmp_path, errors)
    assert any("invalid canonical film_id" in error for error in errors)
    assert any("film_ids and pair_ids must be strings" in error for error in errors)


def test_isbn10_conversion_is_checksum_arithmetic():
    assert guards._isbn10_to_13("0062792148") == "9780062792143"
    assert guards._isbn10_to_13("0062792149") is None


def test_generated_export_files_are_included(tmp_path):
    export = tmp_path / "exports"
    export.mkdir()
    path = export / "affiliate-links.json"
    path.write_text('{"url":"https://amazon.com/?tag=YOURTAG-20"}', encoding="utf-8")
    assert path in guards._generated_export_files(tmp_path)


def test_tracked_debris_patterns_are_rejected_in_fixture_tree(tmp_path):
    debris = tmp_path / "__pycache__" / "module.pyc"
    debris.parent.mkdir()
    debris.write_bytes(b"")
    errors = guards.check_hygiene(tmp_path)
    assert any("tracked build debris or editor backup" in error for error in errors)


def test_missing_inventory_cli_error_uses_exit_code_two(tmp_path, capsys):
    code = guards.main(["--root", str(tmp_path), "--inventory", str(tmp_path / "missing.txt")])
    assert code == 2
    assert "cannot read expected inventory" in capsys.readouterr().err


@pytest.mark.parametrize("url", [
    "https://amazon.com/dp/123?tag=unapproved-20",
    "https://amazon.com/dp/123?tag=",
    "https://amazon.com/dp/123?tag=%2574est",
    "https://user@amazon.com/dp/123?tag=test-20",
    "http://amazon.com/dp/123?tag=test-20",
    "https://amazon.co.uk/dp/123?tag=test-20",
])
def test_strict_affiliate_requires_approved_policy_and_safe_url(url):
    errors, _ = guards.check_affiliate_urls([url], "fixture", strict=True)
    assert any("no approved affiliate tag or untagged policy configured" in item for item in errors)
    assert len(errors) >= 2


def test_strict_affiliate_allows_only_configured_policy(monkeypatch):
    monkeypatch.setattr(guards, "APPROVED_AFFILIATE_TAG", "approved-20")
    assert not guards.check_affiliate_urls(
        ["https://amazon.com/dp/123?tag=approved-20"], "fixture", strict=True
    )[0]
    assert guards.check_affiliate_urls(
        ["https://amazon.com/dp/123?tag=other-20"], "fixture", strict=True
    )[0]
    monkeypatch.setattr(guards, "APPROVED_AFFILIATE_TAG", None)
    monkeypatch.setattr(guards, "APPROVED_UNTAGGED_POLICY", True)
    assert not guards.check_affiliate_urls(
        ["https://amazon.com/dp/123"], "fixture", strict=True
    )[0]


@pytest.fixture
def catalogs():
    root = Path(__file__).resolve().parents[1]
    return (json.loads((root / "data.json").read_text()),
            json.loads((root / "extended_archive.json").read_text()), root)


@pytest.mark.parametrize("mutation,expected", [
    ("duplicate_imdb", "duplicate IMDb ID"),
    ("wrong_collection", "collection membership/count/ownership mismatch"),
    ("count_bool", "count does not match titles"),
    ("count_string", "count does not match titles"),
    ("bucket_count_bool", "bucket EA1-A count/label mismatch"),
    ("bucket_unknown", "unknown bucket membership"),
    ("bucket_label", "bucket EA1-A count/label mismatch"),
])
def test_catalog_mutations_are_rejected(catalogs, mutation, expected):
    master, extended, root = copy.deepcopy(catalogs)
    if mutation == "duplicate_imdb":
        extended["titles"][0]["imdb_id"] = master["films"][0]["imdb_id"]
    elif mutation == "wrong_collection":
        master["collections"][0]["film_ids"] = master["collections"][1]["film_ids"]
    elif mutation == "count_bool":
        extended["count"] = True
    elif mutation == "count_string":
        extended["count"] = "225"
    elif mutation == "bucket_count_bool":
        extended["buckets"][0]["count"] = True
    elif mutation == "bucket_unknown":
        extended["titles"][0]["ea_bucket"] = "unknown"
    else:
        extended["titles"][0]["ea_bucket_label"] = "wrong"
    errors = []
    guards._check_catalog(master, extended, root, errors)
    assert any(expected in error for error in errors), errors


def test_embedded_catalog_mutation_is_rejected():
    parser = guards.ScriptAndLinkParser()
    parser.feed('<script>const DATA = {"films": []};</script>')
    errors = []
    guards.check_embedded_catalog(parser, {"films": [{"film_id": "hw:synthetic:2046"}]}, errors)
    assert errors == ["index.html: embedded DATA differs from data.json"]


def test_og_image_is_required(tmp_path):
    assert any("og-card.png" in error for error in guards.check_inventory(tmp_path, guards.load_inventory(guards.INVENTORY)))


def test_poster_exception_requires_exact_record_and_bytes(tmp_path, catalogs, capsys):
    _, extended, root = catalogs
    target = tmp_path / guards.POSTER_EXCEPTION_PATH
    target.parent.mkdir(parents=True)
    shutil.copyfile(root / guards.POSTER_EXCEPTION_PATH, target)
    guards.check_poster_exception(extended, tmp_path)
    assert "KNOWN EXCEPTION [eyes-on-the-prize-poster]" in capsys.readouterr().out
    changed = copy.deepcopy(extended)
    next(row for row in changed["titles"] if row["film_id"] == "hw:eyes-on-the-prize:1987")["poster_local"] = "posters/other.jpg"
    guards.check_poster_exception(changed, tmp_path)
    assert capsys.readouterr().out == ""
    target.write_bytes(b"unrelated change")
    guards.check_poster_exception(extended, tmp_path)
    assert capsys.readouterr().out == ""
