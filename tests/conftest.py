import csv
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "research" / "validate_master.py"
EXTENDED = ROOT / "research" / "extended_archive" / "validate_extended_archive.py"
spec = importlib.util.spec_from_file_location("validate_master", MASTER)
master_validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(master_validator)
spec = importlib.util.spec_from_file_location("extended_validator", EXTENDED)
extended_validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(extended_validator)


def write_csv(path, header, rows):
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)


def run(script, *args):
    return subprocess.run([sys.executable, str(script), *map(str, args)], text=True, capture_output=True)


@pytest.fixture
def master_data(tmp_path):
    films = []
    for fid, iid, role, partner, runtime in (
        ("FAKE-1", "tt9000001", "A", "FAKE-2", "100"),
        ("FAKE-2", "tt9000002", "B", "FAKE-1", "90"),
    ):
        row = dict.fromkeys(master_validator.FILM_HEADER, "")
        row.update(film_id=fid, title="Synthetic film " + fid, imdb_id=iid,
                   release_year="2000", format="Feature Film", runtime_min=runtime,
                   era="World War II", accuracy_tier="High", perspective="Civilians",
                   intensity="Low", pair_role=role, pair_id="P-FAKE",
                   paired_film_id=partner, book_relation="Broader context",
                   primary_collection="C1", verification_status="Unverified",
                   book_isbn13="9780000000002")
        films.append(row)
    pairs = [dict.fromkeys(master_validator.PAIR_HEADER, "")]
    pairs[0].update(pair_id="P-FAKE", collection_id="C1", film_a_id="FAKE-1",
                    film_b_id="FAKE-2", pairing_type="Film and Documentary",
                    combined_runtime_min="190")
    collections = [dict.fromkeys(master_validator.COLL_HEADER, "")]
    collections[0].update(collection_id="C1", film_ids="FAKE-1;FAKE-2", pair_ids="P-FAKE")

    def save():
        for name, header, rows in (("films", master_validator.FILM_HEADER, films),
                                   ("pairs", master_validator.PAIR_HEADER, pairs),
                                   ("collections", master_validator.COLL_HEADER, collections)):
            write_csv(tmp_path / f"hw_{name}_master.csv", header, rows)

    def validate():
        return run(MASTER, "--data-dir", tmp_path, "--imdb-dir", tmp_path / "no-imdb",
                   "--films", 2, "--pairs", 1, "--collections", 1)

    save()
    return films, pairs, collections, save, validate


@pytest.fixture
def extended_data(tmp_path):
    header = extended_validator.BASELINE_COLUMNS
    base = [dict.fromkeys(header, "")]
    base[0].update(film_id="EA-FAKE", title="Synthetic extended film", release_year="2001",
                   format="Feature Film", imdb_id="tt9000003", notes="EA1-A")
    enriched = [{**base[0], "poster_url": "", "poster_source": ""}]
    master = [{"film_id": "FAKE-1", "imdb_id": "tt9000001"}]
    pinned = [{"film_id": "FAKE-2", "imdb_id": "tt9000002"}]

    def save():
        write_csv(tmp_path / "base.csv", header, base)
        write_csv(tmp_path / "enriched.csv", header + ["poster_url", "poster_source"], enriched)
        write_csv(tmp_path / "master.csv", ["film_id", "imdb_id"], master)
        write_csv(tmp_path / "pinned.csv", ["film_id", "imdb_id"], pinned)

    def validate():
        return run(EXTENDED, "--baseline", tmp_path / "base.csv", "--enriched", tmp_path / "enriched.csv",
                   "--master", tmp_path / "master.csv", "--pinned", tmp_path / "pinned.csv",
                   "--expected-rows", 1, "--poster-dir", "", "--output", "")

    save()
    return base, enriched, master, pinned, save, validate
