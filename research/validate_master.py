#!/usr/bin/env python3
"""Full mechanical validator for the 270-film / 135-pair / 15-collection master dataset (150-film version saved as validate_master_150_pre_round4.py)."""
import argparse, csv, gzip, os, re, sys
from collections import Counter

ROOT = "/workspace/history-war-movie-guide"
DATA = os.path.join(ROOT, "data")
IMDB_DIR = "/workspace/christmas_movies/v37"
BASICS = os.path.join(IMDB_DIR, "title.basics.tsv.gz")
RATINGS = os.path.join(IMDB_DIR, "title.ratings.tsv.gz")

FILM_HEADER = "film_id,title,original_title,release_year,format,director,runtime_min,country,language,content_rating,imdb_rating,imdb_id,era,conflict,historical_event,year_depicted_start,year_depicted_end,primary_collection,perspective,intensity,accuracy_tier,what_it_gets_right,what_it_invents,accuracy_source,disputed_note,pair_id,pair_role,paired_film_id,why_watch,book_title,book_author,book_year,book_isbn13,book_relation,book_film_divergence,book_amazon_url,amazon_bluray_url,poster_url,poster_source,trailer_url,trailer_channel,stream_free,stream_paid,rent_buy,watch_url,streaming_checked_date,verification_status,source_models,notes".split(",")
PAIR_HEADER = "pair_id,pair_title,collection_id,film_a_id,film_b_id,shared_event_or_theme,pairing_type,pairing_question,why_they_pair,combined_runtime_min,notes".split(",")
COLL_HEADER = "collection_id,collection_name,tagline,description,film_ids,pair_ids,anchor_dates".split(",")

ENUMS = {
    "format": {"Feature Film", "Miniseries", "Documentary"},
    "era": {"Ancient World", "Medieval", "Early Modern (1500–1750)", "Revolutionary Era (1750–1815)", "19th Century",
            "World War I", "Interwar", "World War II", "Cold War", "Post-Cold War", "War on Terror & 21st Century"},
    "accuracy_tier": {"High", "Mostly Accurate", "Dramatized", "Loosely Inspired", "Alternate History"},
    "perspective": {"Soldiers / Combat", "Command / Leadership", "Politics / Home Front", "Civilians",
                    "Espionage / Intelligence", "Multiple Perspectives", "Documentary Account"},
    "intensity": {"Low", "Moderate", "High", "Extreme"},
    "pair_role": {"A", "B"},
    "book_relation": {"Source material", "Historical account of the event", "Biography of a depicted person", "Broader context"},
    "primary_collection": {"C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "C9", "C10", "C11", "C12", "C13", "C14", "C15"},
    "content_rating": {"", "G", "PG", "PG-13", "R", "NC-17", "TV-G", "TV-PG", "TV-14", "TV-MA", "Not Rated", "Approved"},
    "verification_status": {"Unverified", "Cross-checked", "Verified", "Needs Jeffery"},
}
PAIRING_TYPES = {
    "Same Event, Different Perspective", "Same Event, Different Side", "Cause and Consequence",
    "Film and Documentary", "Same Era, Contrasting Wars", "Story and Aftermath",
    "Shared Theme, Different Context"
}


def isbn13_ok(s):
    if not re.fullmatch(r"[0-9]{13}", s):
        return False
    tot = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(s[:12]))
    return (10 - tot % 10) % 10 == int(s[12])


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f, strict=True)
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=DATA)
    parser.add_argument("--imdb-dir", default=IMDB_DIR)
    parser.add_argument("--films", type=int, default=270, help="expected film count")
    parser.add_argument("--pairs", type=int, default=135, help="expected pair count")
    parser.add_argument("--collections", type=int, default=15, help="expected collection count")
    args = parser.parse_args(argv)
    errors = []
    warnings = []

    try:
        fhdr, films = read_csv(os.path.join(args.data_dir, "hw_films_master.csv"))
        phdr, pairs = read_csv(os.path.join(args.data_dir, "hw_pairs_master.csv"))
        chdr, colls = read_csv(os.path.join(args.data_dir, "hw_collections_master.csv"))
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1

    if fhdr != FILM_HEADER:
        errors.append("Film header mismatch")
    if phdr != PAIR_HEADER:
        errors.append("Pair header mismatch")
    if chdr != COLL_HEADER:
        errors.append("Collection header mismatch")
    if errors:
        for error in errors:
            print("ERROR:", error)
        return 1

    for label, rows, expected in (("films", films, args.films), ("pairs", pairs, args.pairs), ("collections", colls, args.collections)):
        if len(rows) != expected:
            errors.append(f"Expected {expected} {label}, got {len(rows)}")

    # Check zero occurrences of happyhousew0c-20 across all data files
    for rows, key in ((films, "film_id"), (pairs, "pair_id"), (colls, "collection_id")):
        for row in rows:
            for field, value in row.items():
                if "happyhousew0c" in value:
                    errors.append(f"{row[key]}: forbidden tag happyhousew0c in {field}")
    json_path = os.path.join(args.data_dir, "hw_master.json")
    if os.path.exists(json_path):
        with open(json_path, encoding="utf-8") as fh:
            if "happyhousew0c" in fh.read():
                errors.append("hw_master.json: forbidden tag happyhousew0c")

    # Uniqueness
    fids = [f["film_id"] for f in films]
    iids = [f["imdb_id"] for f in films]
    pids = [p["pair_id"] for p in pairs]
    cids = [c["collection_id"] for c in colls]
    for label, vals, rows, row_key in (("film_id", fids, films, "film_id"),
                                        ("imdb_id", iids, films, "film_id"),
                                        ("pair_id", pids, pairs, "pair_id"),
                                        ("collection_id", cids, colls, "collection_id")):
        dups = [k for k, v in Counter(vals).items() if v > 1]
        for value in dups:
            locations = [f"row {i} ({row_key}={row[row_key]})" for i, row in enumerate(rows, 2) if row[label] == value]
            errors.append(f"Duplicate {label} {value}: {', '.join(locations)}")

    # Load local IMDb basics & ratings
    id_set = set(iids)
    imdb_basics = {}
    basics = os.path.join(args.imdb_dir, "title.basics.tsv.gz")
    ratings = os.path.join(args.imdb_dir, "title.ratings.tsv.gz")
    check_imdb = os.path.exists(basics) and os.path.exists(ratings)
    if check_imdb:
        with gzip.open(basics, "rt", encoding="utf-8") as fh:
            fh.readline()
            for line in fh:
                p = line.rstrip("\n").split("\t")
                if p[0] in id_set:
                    imdb_basics[p[0]] = p
        imdb_ratings = {}
        with gzip.open(ratings, "rt", encoding="utf-8") as fh:
            fh.readline()
            for line in fh:
                p = line.rstrip("\n").split("\t")
                if p[0] in id_set:
                    imdb_ratings[p[0]] = p[1]
    elif os.path.exists(basics) or os.path.exists(ratings):
        errors.append("IMDb dumps: both title.basics.tsv.gz and title.ratings.tsv.gz are required")
    else:
        warnings.append("IMDb dumps absent; cross-check skipped")

    fmap = {f["film_id"]: f for f in films}
    pmap = {p["pair_id"]: p for p in pairs}

    for f in films:
        fid = f["film_id"]
        iid = f["imdb_id"]
        if check_imdb and iid not in imdb_basics:
            errors.append(f"{fid}: IMDb ID {iid} not found in local title.basics.tsv.gz")
        elif check_imdb:
            b = imdb_basics[iid]
            try:
                yr = int(f["release_year"])
                byr = int(b[5])
                if abs(yr - byr) > 1:
                    errors.append(f"{fid}: year {yr} vs IMDb {byr}")
            except Exception:
                errors.append(f"{fid}: invalid release_year {f['release_year']}")

        for col, allowed in ENUMS.items():
            if f[col] not in allowed:
                errors.append(f"{fid}: invalid {col}={f[col]!r}")
        if f["imdb_rating"].strip().lower() == "unrated":
            errors.append(f"{fid}: invalid imdb_rating={f['imdb_rating']!r}")

        if f["original_title"].strip() and f["original_title"].strip() == f["title"].strip():
            warnings.append(f"{fid}: original_title duplicates title")

        if not isbn13_ok(f["book_isbn13"]):
            errors.append(f"{fid}: invalid book_isbn13={f['book_isbn13']!r}")

        amz = f["book_amazon_url"].strip()
        if amz:
            if not re.fullmatch(r"https://www\.amazon\.com/dp/[0-9]{9}[0-9X]\?tag=YOURTAG-20", amz):
                errors.append(f"{fid}: invalid book_amazon_url={amz!r}")
        elif f["book_isbn13"].startswith("978"):
            warnings.append(f"{fid}: blank book_amazon_url despite 978 ISBN")

        # Check pair link
        if f["pair_id"] not in pmap:
            errors.append(f"{fid}: unknown pair_id {f['pair_id']}")
        if f["paired_film_id"] not in fmap:
            errors.append(f"{fid}: unknown paired_film_id {f['paired_film_id']}")
        else:
            other = fmap[f["paired_film_id"]]
            if other["paired_film_id"] != fid or other["pair_id"] != f["pair_id"]:
                errors.append(f"{fid}: non-reciprocal paired_film_id {f['paired_film_id']}")

    pair_members = Counter(member for p in pairs for member in (p["film_a_id"], p["film_b_id"]))
    for member, count in pair_members.items():
        if count > 1:
            errors.append(f"film_id {member} used {count} times in pair rows")
    for p in pairs:
        pid = p["pair_id"]
        if p["pairing_type"] not in PAIRING_TYPES:
            errors.append(f"{pid}: invalid pairing_type={p['pairing_type']!r}")
        fa = fmap.get(p["film_a_id"])
        fb = fmap.get(p["film_b_id"])
        if not fa or not fb:
            errors.append(f"{pid}: missing film_a or film_b")
        else:
            if fa["pair_role"] != "A" or fb["pair_role"] != "B":
                errors.append(f"{pid}: pair_role mismatch ({fa['pair_role']}/{fb['pair_role']})")
            if (fa["pair_id"] != pid or fb["pair_id"] != pid or
                    fa["paired_film_id"] != p["film_b_id"] or
                    fb["paired_film_id"] != p["film_a_id"]):
                errors.append(f"{pid}: pair_id or paired_film_id mismatch with pair members")
            try:
                rt_sum = int(fa["runtime_min"]) + int(fb["runtime_min"])
                if int(p["combined_runtime_min"]) != rt_sum:
                    errors.append(f"{pid}: combined_runtime_min={p['combined_runtime_min']} != {rt_sum}")
            except Exception:
                errors.append(f"{pid}: runtime parse error")

    # Collection membership
    seen_cf, seen_cp = set(), set()
    for c in colls:
        cf = [x.strip() for x in c["film_ids"].split(";") if x.strip()]
        cp = [x.strip() for x in c["pair_ids"].split(";") if x.strip()]
        for field, values in (("film_ids", cf), ("pair_ids", cp)):
            for value, count in Counter(values).items():
                if count > 1:
                    errors.append(f"{c['collection_id']}: duplicate {field} member {value}")
        for x in cf:
            if x not in fmap:
                errors.append(f"{c['collection_id']}: film_ids contains unknown film_id {x}")
            elif fmap[x]["primary_collection"] != c["collection_id"]:
                errors.append(f"{c['collection_id']}: film_ids includes {x} from another primary_collection")
            seen_cf.add(x)
        for x in cp:
            if x not in pmap:
                errors.append(f"{c['collection_id']}: pair_ids contains unknown pair_id {x}")
            elif pmap[x]["collection_id"] != c["collection_id"]:
                errors.append(f"{c['collection_id']}: pair_ids includes {x} from another collection_id")
            seen_cp.add(x)
        for f in films:
            if f["primary_collection"] == c["collection_id"] and f["film_id"] not in cf:
                errors.append(f"{c['collection_id']}: film_ids missing {f['film_id']}")
        for p in pairs:
            if p["collection_id"] == c["collection_id"] and p["pair_id"] not in cp:
                errors.append(f"{c['collection_id']}: pair_ids missing {p['pair_id']}")
    for f in films:
        if f["primary_collection"] not in cids:
            errors.append(f"{f['film_id']}: unknown primary_collection {f['primary_collection']}")
    for p in pairs:
        if p["collection_id"] not in cids:
            errors.append(f"{p['pair_id']}: unknown collection_id {p['collection_id']}")
    if len(seen_cf) != args.films:
        errors.append(f"Collections film_ids cover {len(seen_cf)} films, expected {args.films}")
    if len(seen_cp) != args.pairs:
        errors.append(f"Collections pair_ids cover {len(seen_cp)} pairs, expected {args.pairs}")

    posters = sum(1 for f in films if f["poster_url"].strip())
    trailers = sum(1 for f in films if f["trailer_url"].strip())
    amazon = sum(1 for f in films if f["book_amazon_url"].strip())

    print(f"VALIDATION SUMMARY: {len(films)} films, {len(pairs)} pairs, {len(colls)} collections")
    print(f"  Errors: {len(errors)} | Warnings: {len(warnings)}")
    print(f"  Coverage: Posters={posters}/{args.films}, Trailers={trailers}/{args.films}, Amazon={amazon}/{args.films}")
    for e in errors:
        print("  ERROR:", e)
    for w in warnings:
        print("  WARN:", w)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
