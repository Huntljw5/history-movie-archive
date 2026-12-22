import importlib.util
import json

import pytest
from PIL import Image

from conftest import EXTENDED, run


def test_import_has_no_side_effects(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    spec = importlib.util.spec_from_file_location("extended_validator", EXTENDED)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert list(tmp_path.iterdir()) == []


def test_clean_optional_blanks_and_determinism(extended_data):
    *_, validate = extended_data
    first, second = validate(), validate()
    assert first.returncode == 0, first.stdout + first.stderr
    assert first.stdout == second.stdout
    assert "ERRORS 0" in first.stdout


@pytest.mark.parametrize(("key", "value"), [("film_id", "FAKE-1"), ("imdb_id", "tt9000001"),
                                           ("film_id", "FAKE-2"), ("imdb_id", "tt9000002")])
def test_cross_catalog_overlap_names_field_and_row(extended_data, key, value):
    base, enriched, _, _, save, validate = extended_data
    base[0][key] = enriched[0][key] = value
    save()
    result = validate()
    assert result.returncode != 0
    assert key in result.stdout and value in result.stdout and enriched[0]["film_id"] in result.stdout


@pytest.mark.parametrize(("key", "value"), [("film_id", "FAKE-1"), ("imdb_id", "tt9000001")])
def test_overlap_with_paired_master_csv(master_data, extended_data, tmp_path, key, value):
    base, enriched, _, _, save, _ = extended_data
    base[0][key] = enriched[0][key] = value
    save()
    result = run(EXTENDED, "--baseline", tmp_path / "base.csv", "--enriched", tmp_path / "enriched.csv",
                 "--master", tmp_path / "hw_films_master.csv", "--pinned", tmp_path / "pinned.csv",
                 "--expected-rows", 1, "--poster-dir", "", "--output", "")
    assert result.returncode != 0
    assert key in result.stdout and value in result.stdout and enriched[0]["film_id"] in result.stdout


@pytest.mark.parametrize(("field", "value"), [("content_rating", "Unrated"), ("imdb_rating", "Unrated"),
                                             ("notes", "happyhousew0c-20")])
def test_invalid_values_name_field_and_row(extended_data, field, value):
    base, enriched, _, _, save, validate = extended_data
    base[0][field] = enriched[0][field] = value
    save()
    result = validate()
    assert result.returncode != 0
    assert "EA-FAKE" in result.stdout and field in result.stdout


@pytest.mark.parametrize("key", ["film_id", "imdb_id"])
def test_duplicate_ids(extended_data, key):
    base, enriched, _, _, save, validate = extended_data
    base.append(base[0].copy())
    enriched.append(enriched[0].copy())
    if key == "imdb_id":
        base[1]["film_id"] = enriched[1]["film_id"] = "EA-FAKE-2"
    save()
    result = validate()
    assert result.returncode != 0
    assert "duplicate " + key in result.stdout and "EA-FAKE" in result.stdout


@pytest.mark.parametrize("bad_row", ['"unterminated', 'one,two,three'])
def test_malformed_csv_reports_row_and_field(extended_data, tmp_path, bad_row):
    *_, validate = extended_data
    with (tmp_path / "enriched.csv").open("a", encoding="utf-8") as fh:
        fh.write(bad_row + "\n")
    result = validate()
    assert result.returncode != 0
    assert "row 3" in result.stdout and ("field count" in result.stdout or "quoting" in result.stdout)


def test_poster_validation_and_json_output(extended_data, tmp_path):
    _, enriched, _, _, save, _ = extended_data
    enriched[0].update(poster_url="https://example.test/fake.jpg", poster_source="Wikipedia")
    save()
    poster_dir = tmp_path / "posters"
    poster_dir.mkdir()
    output = tmp_path / "results.json"
    args = ("--baseline", tmp_path / "base.csv", "--enriched", tmp_path / "enriched.csv",
            "--master", tmp_path / "master.csv", "--pinned", tmp_path / "pinned.csv",
            "--expected-rows", 1, "--poster-dir", poster_dir, "--output", output)
    result = run(EXTENDED, *args)
    assert result.returncode != 0 and "EA-FAKE" in result.stdout and "missing file" in result.stdout
    Image.new("RGB", (150, 200)).save(poster_dir / "ea_fake.jpg")
    result = run(EXTENDED, *args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(output.read_text(encoding="utf-8"))["coverage"]["posters"] == 1
