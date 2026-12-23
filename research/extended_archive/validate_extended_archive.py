#!/usr/bin/env python3
"""Validate the enriched Extended Archive against its baseline and the master."""
import argparse
import collections
import csv
import hashlib
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
BASE = os.path.join(HERE, "History_War_Extended_Archive_Batch1.csv")
ENR = os.path.join(HERE, "History_War_Extended_Archive_Batch1_enriched.csv")
MASTER = os.path.join(ROOT, "data", "hw_films_master.csv")
PINNED = os.path.join(HERE, "pinned_c1_c15_master_snapshot.csv")
RATINGS = {"", "G", "PG", "PG-13", "R", "NC-17", "TV-G", "TV-PG", "TV-14", "TV-MA", "Not Rated", "Approved"}
BASELINE_COLUMNS = ("film_id,title,original_title,release_year,format,director,runtime_min,country,language,"
                    "content_rating,imdb_rating,imdb_id,era,conflict,historical_event,year_depicted_start,"
                    "year_depicted_end,perspective,intensity,accuracy_tier,what_it_gets_right,what_it_invents,"
                    "accuracy_source,why_watch,book_title,book_author,book_year,book_isbn13,notes").split(",")
ENRICHED_SCHEMAS = (
    BASELINE_COLUMNS + ["poster_url", "poster_source"],
    BASELINE_COLUMNS + ["poster_url", "poster_source", "trailer_url", "trailer_channel"],
)


def slug(fid):
    return re.sub(r"[^a-z0-9]+", "_", fid.strip().lower()).strip("_")


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.reader(fh, strict=True)
        try:
            header = next(reader)
            rows = []
            for row in reader:
                if len(row) != len(header):
                    raise ValueError(f"{path}: row {reader.line_num}: field count {len(row)}, expected {len(header)}")
                rows.append(dict(zip(header, row)))
        except csv.Error as exc:
            raise ValueError(f"{path}: row {reader.line_num}: CSV quoting: {exc}") from exc
        except StopIteration:
            raise ValueError(f"{path}: row 1: missing header")
    return header, rows


def output_aliases_posters(output, poster_dir):
    output_path = os.path.abspath(output)
    poster_path = os.path.abspath(poster_dir)
    for destination, root in ((output_path, poster_path),
                              (os.path.realpath(output_path), os.path.realpath(poster_path))):
        if os.path.commonpath((destination, root)) == root:
            return True
    if os.path.exists(output):
        def raise_walk_error(error):
            raise error

        for root, _, files in os.walk(poster_path, onerror=raise_walk_error):
            for name in files:
                path = os.path.join(root, name)
                if os.path.exists(path) and os.path.samefile(output, path):
                    return True
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default=BASE)
    parser.add_argument("--enriched", default=ENR)
    parser.add_argument("--master", default=MASTER)
    parser.add_argument("--pinned", default=PINNED)
    parser.add_argument("--expected-rows", type=int, default=225)
    parser.add_argument("--poster-dir", default=os.path.join(HERE, "posters"),
                        help="poster directory; pass an empty string to skip poster checks")
    parser.add_argument("--output", default=os.path.join(HERE, "validation_enriched_results.json"),
                        help="output JSON path; pass an empty string to skip writing")
    args = parser.parse_args(argv)
    try:
        if args.output:
            if args.poster_dir and output_aliases_posters(args.output, args.poster_dir):
                print("ERROR: output aliases poster directory or poster file")
                return 1
            for path in (args.baseline, args.enriched, args.master, args.pinned):
                if (os.path.realpath(args.output) == os.path.realpath(path) or
                        (os.path.exists(args.output) and os.path.exists(path) and
                         os.path.samefile(args.output, path))):
                    print(f"ERROR: output aliases input: {path}")
                    return 1
        bcols, base = read_csv(args.baseline)
        ecols, enr = read_csv(args.enriched)
        mcols, master = read_csv(args.master)
        pcols, pinned = read_csv(args.pinned)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1
    errors, warnings = [], []
    required = {"film_id", "imdb_id", "director", "country", "language", "content_rating",
                "imdb_rating", "notes", "format", "title", "release_year"}
    for label, cols, needed in (("baseline", bcols, required), ("enriched", ecols, required | {"poster_url", "poster_source"}),
                                ("master", mcols, {"film_id", "imdb_id"}), ("pinned", pcols, {"film_id", "imdb_id"})):
        if not needed <= set(cols):
            errors.append(f"{label}: missing fields {sorted(needed - set(cols))}")
    if errors:
        for error in errors:
            print("ERROR:", error)
        return 1
    if len(enr) != args.expected_rows:
        errors.append(f"rows={len(enr)} != {args.expected_rows}")
    if bcols != BASELINE_COLUMNS or ecols not in ENRICHED_SCHEMAS:
        errors.append(f"unexpected columns: {len(ecols)}")
    for key in ("film_id", "imdb_id"):
        duplicates = [x for x, count in collections.Counter(r[key] for r in enr).items() if count > 1]
        for value in duplicates:
            ids = [r["film_id"] for r in enr if r[key] == value]
            errors.append(f"duplicate {key} {value}: film_id {ids}")
    if [r["film_id"] for r in enr] != [r["film_id"] for r in base]:
        errors.append("film_id order/set differs from baseline")
    # Columns that may be enriched from blank -> filled. A non-blank baseline value may never be
    # overwritten or cleared. accuracy_source and the companion-book columns were added 2026-12-23
    # (Round 1 / Round 4 Extended Archive parity enrichment).
    fill = {"director", "country", "language", "content_rating", "imdb_rating",
            "accuracy_source", "book_title", "book_author", "book_year", "book_isbn13"}
    for b, e in zip(base, enr):
        for col in bcols:
            if col not in e:
                continue
            if col in fill:
                if b[col] and b[col] != e[col]:
                    errors.append(f'{b["film_id"]}: baseline {col} overwritten')
            elif b[col] != e[col]:
                errors.append(f'{b["film_id"]}: column {col} changed')
    mids = {r["imdb_id"] for r in master + pinned}
    mfids = {r["film_id"] for r in master + pinned}
    ov_id = [r["imdb_id"] for r in enr if r["imdb_id"] in mids]
    ov_f = [r["film_id"] for r in enr if r["film_id"] in mfids]
    for row in enr:
        for key, values in (("film_id", mfids), ("imdb_id", mids)):
            if row[key] in values:
                errors.append(f'{row["film_id"]}: {key} {row[key]} overlap with master')
        for col, value in row.items():
            if value.strip().lower() == "unrated":
                errors.append(f'{row["film_id"]}: "Unrated" in {col}')
            if "happyhousew0c" in value:
                errors.append(f'{row["film_id"]}: forbidden tag happyhousew0c in {col}')
        if row["content_rating"] not in RATINGS:
            errors.append(f'{row["film_id"]}: invalid content_rating {row["content_rating"]!r}')
        if row["imdb_rating"] and not re.fullmatch(r"\d\.\d", row["imdb_rating"]):
            errors.append(f'{row["film_id"]}: invalid imdb_rating {row["imdb_rating"]!r}')
    if len(master) != 270:
        warnings.append(f"master has {len(master)} rows")
    posters_ok, poster_issues = 0, []
    if args.poster_dir:
        from PIL import Image
        for row in enr:
            path = os.path.join(args.poster_dir, slug(row["film_id"]) + ".jpg")
            if row["poster_url"]:
                if not os.path.exists(path):
                    poster_issues.append((row["film_id"], "missing file"))
                    continue
                try:
                    with Image.open(path) as image:
                        image.verify()
                    with Image.open(path) as image:
                        width, height = image.size
                        if image.format != "JPEG":
                            poster_issues.append((row["film_id"], "not JPEG"))
                        elif width < 150:
                            poster_issues.append((row["film_id"], f"narrow {width}"))
                        elif height <= width:
                            poster_issues.append((row["film_id"], f"not portrait {width}x{height}"))
                        else:
                            posters_ok += 1
                except Exception as exc:
                    poster_issues.append((row["film_id"], str(exc)))
                if row["poster_source"] not in ("Wikipedia", "Wikidata", "IMDb", "TMDB"):
                    poster_issues.append((row["film_id"], "bad poster_source"))
            elif os.path.exists(path):
                poster_issues.append((row["film_id"], "file exists but poster_url blank"))
        if poster_issues:
            errors.append(f"poster issues: {poster_issues}")
        try:
            extra = sorted(f for f in os.listdir(args.poster_dir) if f.endswith(".jpg") and
                           f not in {slug(r["film_id"]) + ".jpg" for r in enr})
            if extra:
                warnings.append(f"unexpected poster files: {extra}")
        except OSError as exc:
            errors.append(f"poster directory: {exc}")
    cov = {k: sum(1 for r in enr if r[k].strip()) for k in ("director", "country", "language", "imdb_rating", "content_rating")}
    cov["posters"] = posters_ok
    buckets = collections.Counter(match.group(0) for r in enr if (match := re.search(r"EA1-[A-G]", r["notes"])))
    res = {"rows": len(enr), "columns": len(ecols), "master_rows": len(master),
           "overlap_imdb": len(ov_id), "overlap_film_id": len(ov_f),
           "duplicate_film_id": len(enr) - len({r["film_id"] for r in enr}),
           "duplicate_imdb_id": len(enr) - len({r["imdb_id"] for r in enr}),
           "unrated_cells": sum(1 for r in enr if any(v.strip().lower() == "unrated" for v in r.values())),
           "coverage": cov, "poster_sources": dict(collections.Counter(r["poster_source"] or "(blank)" for r in enr)),
           "content_rating_values": dict(collections.Counter(r["content_rating"] or "(blank)" for r in enr)),
           "era_buckets": dict(sorted(buckets.items())), "formats": dict(collections.Counter(r["format"] for r in enr)),
           "gaps": {k: [f"{r['title']} ({r['release_year']})" for r in enr if not r[k].strip()]
                    for k in ("director", "country", "language", "imdb_rating", "content_rating")},
           "poster_gaps": [f"{r['title']} ({r['release_year']})" for r in enr if not r["poster_url"]],
           "baseline_sha256": hashlib.sha256(open(args.baseline, "rb").read()).hexdigest(),
           "errors": errors, "warnings": warnings}
    if args.output:
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False,
                                             dir=os.path.dirname(os.path.abspath(args.output))) as fh:
                tmp = fh.name
                json.dump(res, fh, indent=1, ensure_ascii=False)
            os.replace(tmp, args.output)
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
    print(json.dumps({k: v for k, v in res.items() if k != "gaps"}, indent=1, ensure_ascii=False))
    print("gaps", json.dumps({k: v for k, v in res["gaps"].items() if k != "content_rating"}, ensure_ascii=False))
    print("ERRORS", len(errors), "WARNINGS", len(warnings))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
