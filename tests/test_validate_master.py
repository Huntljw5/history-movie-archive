import gzip

import pytest

from conftest import MASTER, run


def test_clean_blanks_and_deterministic_output(master_data):
    *_, validate = master_data
    first, second = validate(), validate()
    assert first.returncode == 0, first.stdout + first.stderr
    assert first.stdout == second.stdout
    assert "Errors: 0" in first.stdout


@pytest.mark.parametrize(("table", "index", "field", "value", "row"), [
    (0, 1, "film_id", "FAKE-1", "FAKE-1"),
    (0, 1, "imdb_id", "tt9000001", "FAKE-2"),
    (0, 0, "paired_film_id", "UNKNOWN", "FAKE-1"),
    (0, 0, "paired_film_id", "FAKE-1", "FAKE-1"),
    (0, 0, "pair_id", "UNKNOWN", "FAKE-1"),
    (1, 0, "combined_runtime_min", "189", "P-FAKE"),
    (1, 0, "pairing_type", "Fake", "P-FAKE"),
    (2, 0, "film_ids", "FAKE-1;UNKNOWN", "C1"),
    (2, 0, "film_ids", "FAKE-1;FAKE-2;FAKE-1", "C1"),
    (2, 0, "pair_ids", "", "C1"),
    (0, 0, "book_amazon_url", "https://example.test/?tag=happyhousew0c-20", "FAKE-1"),
    (0, 0, "content_rating", "Unrated", "FAKE-1"),
    (0, 0, "imdb_rating", "Unrated", "FAKE-1"),
    (0, 0, "book_isbn13", "123", "FAKE-1"),
    (0, 0, "book_isbn13", "978000000000x", "FAKE-1"),
    (0, 0, "book_isbn13", "9780000000003", "FAKE-1"),
])
def test_invalid_rows_name_field_and_row(master_data, table, index, field, value, row):
    *tables, save, validate = master_data
    tables[table][index][field] = value
    save()
    result = validate()
    assert result.returncode != 0
    assert row in result.stdout and field in result.stdout, result.stdout


@pytest.mark.parametrize("bad_row", ['"unterminated', 'one,two,three'])
def test_malformed_csv_reports_row_and_field(master_data, tmp_path, bad_row):
    *_, validate = master_data
    with (tmp_path / "hw_films_master.csv").open("a", encoding="utf-8") as fh:
        fh.write(bad_row + "\n")
    result = validate()
    assert result.returncode != 0
    assert "row 4" in result.stdout and ("field count" in result.stdout or "quoting" in result.stdout)


def test_imdb_dump_cross_check(master_data, tmp_path):
    with gzip.open(tmp_path / "title.basics.tsv.gz", "wt", encoding="utf-8") as fh:
        fh.write("tconst\ttype\ttitle\toriginal\tadult\tyear\n")
        fh.write("tt9000001\tmovie\tFake\tFake\t0\t2000\n")
        fh.write("tt9000002\tmovie\tFake\tFake\t0\t2000\n")
    with gzip.open(tmp_path / "title.ratings.tsv.gz", "wt", encoding="utf-8") as fh:
        fh.write("tconst\trating\tvotes\ntt9000001\t7.0\t1\n")
    args = ("--data-dir", tmp_path, "--imdb-dir", tmp_path, "--films", 2, "--pairs", 1, "--collections", 1)
    assert run(MASTER, *args).returncode == 0
    with gzip.open(tmp_path / "title.basics.tsv.gz", "wt", encoding="utf-8") as fh:
        fh.write("tconst\ttype\ttitle\toriginal\tadult\tyear\n")
        fh.write("tt9000001\tmovie\tFake\tFake\t0\t2010\n")
    result = run(MASTER, *args)
    assert result.returncode != 0
    assert "FAKE-1: year" in result.stdout and "FAKE-2: IMDb ID" in result.stdout


def test_escaped_quotes_and_multiline(master_data):
    films, _, _, save, validate = master_data
    films[0]["notes"] = 'Synthetic "quote"\nsecond line'
    save()
    result = validate()
    assert result.returncode == 0, result.stdout
    assert "IMDb dumps absent; cross-check skipped" in result.stdout


@pytest.mark.parametrize(("option", "value", "message"), [
    ("--films", 3, "Expected 3 films, got 2"),
    ("--pairs", 2, "Expected 2 pairs, got 1"),
    ("--collections", 2, "Expected 2 collections, got 1"),
])
def test_individual_expected_counts(master_data, tmp_path, option, value, message):
    result = run(MASTER, "--data-dir", tmp_path, "--imdb-dir", tmp_path / "no-imdb",
                 "--films", 2, "--pairs", 1, "--collections", 1, option, value)
    assert result.returncode != 0 and message in result.stdout
    assert result.stdout == run(MASTER, "--data-dir", tmp_path, "--imdb-dir", tmp_path / "no-imdb",
                                "--films", 2, "--pairs", 1, "--collections", 1, option, value).stdout


def test_pair_rows_cannot_cross_wire_or_reuse_members(master_data, tmp_path):
    films, pairs, collections, save, _ = master_data
    for row, fid, iid, partner in ((films[0], "FAKE-3", "tt9000003", "FAKE-4"),
                                    (films[1], "FAKE-4", "tt9000004", "FAKE-3")):
        films.append({**row, "film_id": fid, "imdb_id": iid, "paired_film_id": partner,
                      "pair_id": "P-FAKE-2"})
    pairs.append({**pairs[0], "pair_id": "P-FAKE-2", "film_a_id": "FAKE-3", "film_b_id": "FAKE-4"})
    collections[0].update(film_ids="FAKE-1;FAKE-2;FAKE-3;FAKE-4", pair_ids="P-FAKE;P-FAKE-2")
    save()
    args = ("--data-dir", tmp_path, "--imdb-dir", tmp_path / "no-imdb",
            "--films", 4, "--pairs", 2, "--collections", 1)
    assert run(MASTER, *args).returncode == 0
    pairs[0]["film_b_id"], pairs[1]["film_b_id"] = pairs[1]["film_b_id"], pairs[0]["film_b_id"]
    save()
    result = run(MASTER, *args)
    assert result.returncode != 0 and result.stdout.count("pair_id or paired_film_id mismatch") == 2
    pairs[1]["film_b_id"] = pairs[0]["film_b_id"]
    save()
    result = run(MASTER, *args)
    assert result.returncode != 0 and "film_id FAKE-4 used 2 times" in result.stdout
    pairs[1]["pair_id"] = pairs[0]["pair_id"]
    save()
    assert "Duplicate pair_id" in run(MASTER, *args).stdout
