import shutil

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


def test_global_css_tokens_need_both_theme_definitions():
    assert guards.check_css(
        'html[data-theme="light"] { --panel: white; } .dialog { color: var(--panel); }'
    )
    assert guards.check_css(
        'html[data-theme="dark"] { --panel: black; } .dialog { color: var(--panel); }'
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
    assert capsys.readouterr().out == ""

    errors, _ = guards.check_affiliate_urls([url], "shipping", strict=True)
    assert any("KNOWN EXCEPTION [affiliate-placeholder]" in error for error in errors)


def test_retired_tag_is_always_rejected():
    errors, _ = guards.check_affiliate_urls(
        ["https://amazon.com/dp/123?tag=HappyHouseW0C-20"], "catalog"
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


def test_node_harness_failure_and_script_throw():
    errors, _ = guards.run_analytics("/path/that/does/not/exist", ANALYTICS_SOURCE, True)
    assert any("Node harness could not run" in error for error in errors)

    throwing = "window.goatcounter = {path: function() { throw new Error('synthetic'); }};"
    errors, _ = guards.run_analytics(shutil.which("node"), throwing, True)
    assert any("Node harness failed" in error for error in errors)


def test_node_harness_rejects_sentinel_leakage():
    leaking = """
    window.goatcounter = {
      path: function(p) { return p + location.hash; }
    };
    """
    errors, _ = guards.run_analytics(shutil.which("node"), leaking, True)
    assert any("leaks selected ID or transformed sentinel" in error for error in errors)


def test_analytics_routes_match_exact_expected_paths():
    errors, warnings = guards.run_analytics(shutil.which("node"), ANALYTICS_SOURCE, True)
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
