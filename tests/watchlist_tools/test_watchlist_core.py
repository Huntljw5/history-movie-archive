import csv
import io
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DATA = json.loads((ROOT / "data.json").read_text())
EXTENDED = json.loads((ROOT / "extended_archive.json").read_text())


def run(method, *args):
    result = subprocess.run(
        ["node", str(ROOT / "tests/watchlist_tools/run_core.js")],
        input=json.dumps({"method": method, "args": args}),
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(result.stdout)


def test_hash_validation_order_and_counts():
    result = run("parseHash", "#saved= P01 ,hw%3Adunkirk%3A2017,,hw:troy:2004,P01,hw:dunkirk:20,%25,__proto__,constructor,toString,", DATA, EXTENDED, False)
    assert result["valid"] == ["hw:dunkirk:2017", "P01", "hw:troy:2004"]
    assert result["counts"] == {"films": 1, "pairs": 1, "extended": 1}
    assert (result["unknown"], result["invalid"], result["empty"]) == (1, 4, 2)


@pytest.mark.parametrize("payload", [
    "<img src=x onerror=alert(1)>", 'hw:dunkirk:2017"><script>alert(1)</script>',
    "%3Csvg%20onload%3Dalert(1)%3E", "javascript:alert(1)", "%E0%A4%A", "%",
])
def test_unsafe_and_malformed_tokens_are_invalid(payload):
    result = run("parseHash", "#saved=" + payload, DATA, EXTENDED, False)
    assert result["valid"] == []
    assert result["invalid"] == 1


def test_limits_and_archive_failure():
    assert run("parseHash", "#view=films", DATA, None, False) == {"share": False}
    assert run("parseHash", "#saved=" + "a" * 16000, DATA, None, False)["tooLong"]
    result = run("parseHash", "#saved=" + ",".join(["P01"] * 1002), DATA, None, False)
    assert result["valid"] == ["P01"] and result["overflow"] == 2
    result = run("parseHash", "#saved=P01,hw:troy:2004", DATA, None, True)
    assert result["valid"] == ["P01"] and result["unchecked"] == 1


def test_share_and_syllabus_grouping():
    ids = ["hw:troy:2004", "P01", "hw:dunkirk:2017", "P01", "hw:missing:2000"]
    result = run("shareLink", "https://example.test/path#view=films", ids, DATA, EXTENDED)
    assert result["url"] == "https://example.test/path#saved=hw:dunkirk:2017,P01,hw:troy:2004"
    assert result["skipped"] == 1
    model = run("model", ids, DATA, EXTENDED)
    assert len(model["doubles"]) == 1 and not model["singles"]
    assert model["standalone"][0]["film"]["book_title"] == ""
    single = run("model", ["hw:dunkirk:2017"], DATA, EXTENDED)
    assert single["singles"][0]["counterpart"]["title"] == "Darkest Hour"
    both = run("model", ["hw:dunkirk:2017", "hw:darkest-hour:2017"], DATA, EXTENDED)
    assert len(both["doubles"]) == 1


def test_years_and_amazon():
    assert run("period", {"year_depicted_start": -480, "year_depicted_end": -479}) == "480 BCE–479 BCE"
    assert run("period", {"year_depicted_start": "", "year_depicted_end": ""}) == "Undated"
    assert run("amazonOk", "https://www.amazon.com/dp/example?tag=YOURTAG-20")
    assert not run("amazonOk", "https://www.amazon.com/dp/example?tag=OTHER-20")
    assert not run("amazonOk", "https://www.amazon.com/dp/example&tag=YOURTAG-20")
    assert not run("amazonOk", "javascript:alert(1)?tag=YOURTAG-20")


@pytest.mark.parametrize("prefix", list("=+-@\t\r\n＝＋－＠"))
@pytest.mark.parametrize("leading", ["", "  "])
def test_csv_neutralizes_formula_prefixes(prefix, leading):
    assert run("csvSafe", leading + prefix + "payload") == "'" + leading + prefix + "payload"


def test_csv_format_quoting_and_pair_rows():
    data = {"films": [dict(DATA["films"][0], title='=A, "title"\nline'), DATA["films"][1]], "pairs": [DATA["pairs"][0]]}
    output = run("csv", ["P01"], data, None)
    assert output.startswith('\ufeff"saved_id","saved_kind"')
    assert output.endswith("\r\n") and output.count("\r\n") == 3
    rows = list(csv.reader(io.StringIO(output.lstrip("\ufeff"), newline="")))
    assert len(rows) == 3 and len(rows[0]) == 23
    assert rows[1][0:3] == ["P01", "double_feature", '\'=A, "title"\nline']


def test_markdown_escaping():
    assert run("mdEscape", r"a\b[c]*d_e<f>`g`|h" + "\nnext") == r"a\\b\[c\]\*d\_e\<f\>\`g\`\|h next"
    text = run("markdown", ["P01"], DATA, None)
    assert "## Double features" in text and "YOURTAG-20" in text


def test_share_link_drops_query_and_flags_overlong_links():
    link = run("shareLink", "https://historymoviearchive.com/?private=example#old", ["P01"], DATA, EXTENDED)
    assert link["url"] == "https://historymoviearchive.com/#saved=P01" and not link["tooLong"]
    fake = {"films": [{"film_id": f"hw:synthetic-long-title-used-only-by-this-test-{i}:1900"} for i in range(600)], "pairs": []}
    assert run("shareLink", "https://historymoviearchive.com/", [f["film_id"] for f in fake["films"]], fake, None)["tooLong"]


@pytest.mark.parametrize("extra", [[], ["a"], ["b"], ["a", "b"]])
def test_csv_lists_each_film_once_with_pair_precedence(extra):
    pair = next(p for p in DATA["pairs"] if p["pair_id"] == "P01")
    a, b = pair["film_a_id"], pair["film_b_id"]
    archive = EXTENDED["titles"][0]["film_id"]
    selected = [{"a": a, "b": b}[x] for x in extra] + ["P01", archive]
    rows = list(csv.DictReader(io.StringIO(run("csv", selected, DATA, EXTENDED).lstrip("\ufeff"), newline="")))
    assert [(r["saved_id"], r["saved_kind"]) for r in rows] == [("P01", "double_feature"), ("P01", "double_feature"), (archive, "extended_archive")]


def test_csv_single_film_and_disclosure():
    a = next(p for p in DATA["pairs"] if p["pair_id"] == "P01")["film_a_id"]
    rows = list(csv.DictReader(io.StringIO(run("csv", [a], DATA, EXTENDED).lstrip("\ufeff"), newline="")))
    assert [r["saved_id"] for r in rows] == [a]
    assert "As an Amazon Associate" in run("markdown", ["P01"], DATA, EXTENDED)


def test_every_verified_companion_book_link_renders():
    books = [f for f in DATA["films"] + EXTENDED["titles"] if f.get("book_amazon_url")]
    assert sum(1 for t in EXTENDED["titles"] if t.get("book_amazon_url")) == 24
    assert all(run("amazonOk", f["book_amazon_url"]) for f in books[:5] + books[-24:])
    assert all(f["book_amazon_url"].endswith("?tag=YOURTAG-20") for f in books)
