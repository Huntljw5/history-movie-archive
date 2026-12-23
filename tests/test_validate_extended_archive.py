import importlib.util
import json

import pytest
from PIL import Image

from conftest import EXTENDED, extended_validator, run, write_csv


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


@pytest.mark.parametrize("alias", ["exact", "symlink", "hardlink", "new", "nested", "tree_symlink"])
def test_output_cannot_alias_posters(extended_data, tmp_path, alias):
    _, enriched, _, _, save, _ = extended_data
    enriched[0].update(poster_url="https://example.test/fake.jpg", poster_source="Wikipedia")
    save()
    poster_dir = tmp_path / "posters"
    poster_dir.mkdir()
    poster = poster_dir / "ea_fake.jpg"
    Image.new("RGB", (150, 200)).save(poster)
    before = poster.read_bytes()
    output = poster if alias == "exact" else tmp_path / "alias"
    if alias == "symlink":
        output.symlink_to(poster)
    elif alias == "hardlink":
        output.hardlink_to(poster)
    elif alias == "new":
        output = poster_dir / "report.json"
    elif alias == "nested":
        output = poster_dir / "nested" / "report.json"
    elif alias == "tree_symlink":
        output.symlink_to(poster_dir, target_is_directory=True)
        output = output / "report.json"
    result = run(EXTENDED, "--baseline", tmp_path / "base.csv", "--enriched", tmp_path / "enriched.csv",
                 "--master", tmp_path / "master.csv", "--pinned", tmp_path / "pinned.csv",
                 "--expected-rows", 1, "--poster-dir", poster_dir, "--output", output)
    assert result.returncode != 0 and "output aliases poster" in result.stdout
    assert poster.read_bytes() == before


def test_report_outside_poster_tree_is_allowed(extended_data, tmp_path):
    _, enriched, _, _, save, _ = extended_data
    enriched[0].update(poster_url="https://example.test/fake.jpg", poster_source="Wikipedia")
    save()
    poster_dir = tmp_path / "posters"
    poster_dir.mkdir()
    poster = poster_dir / "ea_fake.jpg"
    Image.new("RGB", (150, 200)).save(poster)
    before = poster.read_bytes()
    output = tmp_path / "report.json"
    result = run(EXTENDED, "--baseline", tmp_path / "base.csv", "--enriched", tmp_path / "enriched.csv",
                 "--master", tmp_path / "master.csv", "--pinned", tmp_path / "pinned.csv",
                 "--expected-rows", 1, "--poster-dir", poster_dir, "--output", output)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(output.read_text())["coverage"]["posters"] == 1
    assert poster.read_bytes() == before


@pytest.mark.parametrize("input_name", ["base.csv", "enriched.csv", "master.csv", "pinned.csv"])
@pytest.mark.parametrize("alias", ["exact", "symlink", "hardlink"])
def test_output_cannot_alias_input(extended_data, tmp_path, input_name, alias):
    target = tmp_path / input_name
    before = target.read_bytes()
    output = target if alias == "exact" else tmp_path / "alias"
    if alias == "symlink":
        output.symlink_to(target)
    elif alias == "hardlink":
        output.hardlink_to(target)
    result = run(EXTENDED, "--baseline", tmp_path / "base.csv", "--enriched", tmp_path / "enriched.csv",
                 "--master", tmp_path / "master.csv", "--pinned", tmp_path / "pinned.csv",
                 "--poster-dir", "", "--output", output)
    assert result.returncode != 0 and "output aliases input" in result.stdout
    assert target.read_bytes() == before


@pytest.mark.parametrize(("extension", "valid"), [
    (["poster_url", "poster_source"], True),
    (["poster_url", "poster_source", "trailer_url", "trailer_channel"], True),
    (["poster_url", "poster_source", "unknown"], False),
    (["poster_source", "poster_url"], False),
])
def test_known_extended_schemas(extended_data, tmp_path, extension, valid):
    _, enriched, _, _, _, validate = extended_data
    rows = [{**enriched[0], **dict.fromkeys(extension, "")}]
    write_csv(tmp_path / "enriched.csv", extended_validator.BASELINE_COLUMNS + extension, rows)
    result = validate()
    assert (result.returncode == 0) == valid, result.stdout
    if not valid:
        assert "unexpected columns" in result.stdout


@pytest.mark.parametrize("field", ["accuracy_source", "book_title", "book_author", "book_year", "book_isbn13"])
def test_blank_to_filled_enrichment_is_allowed(extended_data, field):
    base, enriched, _, _, save, validate = extended_data
    base[0][field] = ""
    enriched[0][field] = "https://example.test/source" if field == "accuracy_source" else "Filled value"
    save()
    result = validate()
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("field", ["accuracy_source", "book_title", "book_author", "book_year", "book_isbn13"])
@pytest.mark.parametrize("new_value", ["Changed value", ""])
def test_nonblank_baseline_enrichment_cannot_be_overwritten(extended_data, field, new_value):
    base, enriched, _, _, save, validate = extended_data
    base[0][field] = "Original baseline value"
    enriched[0][field] = new_value
    save()
    result = validate()
    assert result.returncode != 0
    assert f"baseline {field} overwritten" in result.stdout


def test_non_enrichment_column_change_still_rejected(extended_data):
    base, enriched, _, _, save, validate = extended_data
    enriched[0]["why_watch"] = "Changed editorial text"
    save()
    result = validate()
    assert result.returncode != 0
    assert "column why_watch changed" in result.stdout
