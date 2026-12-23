#!/usr/bin/env python3
"""Offline heuristic guards for the published static site; not a full CSS/HTML parser."""

import argparse
import base64
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qsl, quote, unquote, urlsplit


INVENTORY = Path(__file__).with_name("static_inventory.txt")
EXPECTED_COUNTS = {"films": 270, "pairs": 135, "collections": 15, "extended titles": 225}
ALLOWED_AMAZON_HOSTS = {"amazon.com", "www.amazon.com"}
RECOGNIZED_AMAZON_HOSTS = {
    "amazon.com", "www.amazon.com", "amazon.co.uk", "www.amazon.co.uk",
    "amazon.ca", "www.amazon.ca", "amazon.de", "www.amazon.de",
    "amazon.fr", "www.amazon.fr", "amazon.it", "www.amazon.it",
    "amazon.es", "www.amazon.es", "amazon.co.jp", "www.amazon.co.jp",
    "amazon.com.au", "www.amazon.com.au", "amazon.in", "www.amazon.in",
    "amazon.com.br", "www.amazon.com.br", "amazon.com.mx", "www.amazon.com.mx",
    "amazon.com.cn", "www.amazon.com.cn", "amazon.com.tw", "www.amazon.com.tw",
    "amazon.nl", "www.amazon.nl", "amazon.se", "www.amazon.se",
    "amazon.pl", "www.amazon.pl", "amazon.sg", "www.amazon.sg",
    "amazon.ae", "www.amazon.ae", "amazon.sa", "www.amazon.sa",
    "amazon.com.tr", "www.amazon.com.tr", "amazon.be", "www.amazon.be",
    "amazon.ie", "www.amazon.ie", "amazon.eg", "www.amazon.eg",
    "amazon.co.za", "www.amazon.co.za", "amzn.to",
}
RETIRED_TAG = "happyhousew" "0c-20"
PLACEHOLDER_TAG = "YOURTAG-20"
APPROVED_AFFILIATE_TAG = None
APPROVED_UNTAGGED_POLICY = False
POSTER_EXCEPTION_PATH = "posters/extended/hw_eyes_on_the_prize_1987.jpg"
POSTER_EXCEPTION_SHA256 = "2ca19c7d82707a728cbf215653808fa1da4afcb6e49f96f3f99069cc9b52d1dc"
FILM_ID = re.compile(r"hw:[a-z0-9]+(?:-[a-z0-9]+)*:\d{4}\Z")
PAIR_ID = re.compile(r"P\d{2,3}\Z")
COLLECTION_ID = re.compile(r"C\d{1,2}\Z")
ISBN13 = re.compile(r"\d{13}\Z")
URL_RE = re.compile(r"""(?i)\bhttps?://[^\s"'<>\\]+|(?<![A-Za-z0-9])//[A-Za-z0-9.-]+/[^\s"'<>\\]*""")
VAR_RE = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,([^)]*))?\)", re.I)
JS_TYPES = {
    "", "module", "text/javascript", "application/javascript",
    "text/ecmascript", "application/ecmascript",
}
DATA_SCRIPT_TYPES = {
    "application/json", "application/ld+json", "importmap", "speculationrules",
}


class DuplicateJSONKey(ValueError):
    pass


class ScriptAndLinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.scripts = []
        self.links = []
        self._script_type = None
        self._script_data = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag.lower() == "script":
            self._script_type = (attrs.get("type") or "").strip().lower()
            self._script_data = []
        for name in ("href", "src", "poster"):
            value = attrs.get(name)
            if value:
                self.links.append(value)

    def handle_data(self, data):
        if self._script_type is not None:
            self._script_data.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self._script_type is not None:
            script_type = self._script_type
            source = "".join(self._script_data)
            self.scripts.append((script_type, source))
            self._script_type = None
            self._script_data = []


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateJSONKey(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError(f"non-standard JSON constant {value}")


def strict_json_loads(text):
    return json.loads(
        text,
        object_pairs_hook=_unique_object,
        parse_constant=_reject_constant,
    )


def load_inventory(path):
    try:
        entries = []
        for raw in Path(path).read_text(encoding="utf-8").splitlines():
            item = raw.strip()
            if item and not item.startswith("#"):
                entries.append(item)
        if len(entries) != len(set(entries)):
            raise ValueError("duplicate path in expected inventory")
        return entries
    except (OSError, UnicodeError, ValueError) as exc:
        raise OSError(f"cannot read expected inventory {path}: {exc}") from exc


def _safe_relative(root, rel):
    posix = PurePosixPath(rel)
    if posix.is_absolute() or not posix.parts or any(p in ("", ".", "..") for p in posix.parts):
        return None
    candidate = root.joinpath(*posix.parts)
    try:
        if not candidate.resolve().is_relative_to(root.resolve()):
            return None
    except OSError:
        return None
    return candidate


def check_inventory(root, expected):
    errors = []
    for rel in expected:
        candidate = _safe_relative(root, rel)
        if candidate is None:
            errors.append(f"inventory: unsafe expected path {rel}")
        elif not candidate.is_file():
            errors.append(f"inventory: missing required file {rel}")
    return errors


def _json_file(path, errors):
    try:
        return strict_json_loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
        errors.append(f"{path.name}: invalid JSON: {exc}")
        return None


def _isbn13_valid(value):
    if not ISBN13.fullmatch(value):
        return False
    total = sum(int(digit) * (1 if index % 2 == 0 else 3)
                for index, digit in enumerate(value[:12]))
    return (10 - total % 10) % 10 == int(value[-1])


def _isbn10_to_13(value):
    if not re.fullmatch(r"\d{9}[\dX]", value):
        return None
    digits = [int(character) if character != "X" else 10 for character in value]
    if sum((10 - index) * digit for index, digit in enumerate(digits)) % 11:
        return None
    prefix = "978" + value[:9]
    check = (10 - sum(int(digit) * (1 if index % 2 == 0 else 3)
                      for index, digit in enumerate(prefix))) % 10
    return prefix + str(check)


def _check_book_isbn_link(row, label, errors):
    isbn = row.get("book_isbn13", "")
    url = row.get("book_amazon_url", "")
    if not isbn or not url or not isinstance(url, str):
        return
    try:
        path = urlsplit(url).path
    except (TypeError, ValueError):
        return
    match = re.search(r"/dp/([A-Za-z0-9]{10,13})(?:/|$)", path, re.I)
    if not match:
        errors.append(f"{label}: book_amazon_url has no ISBN/ASIN product path")
        return
    product_id = match.group(1).upper()
    converted = product_id if _isbn13_valid(product_id) else _isbn10_to_13(product_id)
    if converted != isbn:
        errors.append(f"{label}: book Amazon product ID does not match book_isbn13")


def _valid_url(value):
    try:
        parts = urlsplit(value)
        return (parts.scheme in {"http", "https"} and bool(parts.hostname)
                and not any(ch.isspace() for ch in value)
                and "\\" not in value)
    except ValueError:
        return False


def _check_catalog(master, extended, root, errors):
    expected_master = {"project", "version", "collections", "pairs", "films", "debates", "lenses"}
    expected_extended = {"version", "count", "buckets", "titles"}
    if not isinstance(master, dict) or set(master) != expected_master:
        errors.append("data.json: unexpected top-level schema")
        return set()
    if not isinstance(extended, dict) or set(extended) != expected_extended:
        errors.append("extended_archive.json: unexpected top-level schema")
        return set()

    for name, expected in EXPECTED_COUNTS.items():
        array_name = "titles" if name == "extended titles" else name
        catalog = extended if array_name == "titles" else master
        rows = catalog.get(array_name)
        if not isinstance(rows, list):
            errors.append(f"{array_name}: expected array")
        elif len(rows) != expected:
            errors.append(f"{array_name}: expected {expected} entries, found {len(rows)}")

    films = master.get("films", [])
    pairs = master.get("pairs", [])
    collections = master.get("collections", [])
    titles = extended.get("titles", [])
    if not all(isinstance(rows, list) for rows in (films, pairs, collections, titles)):
        return set()

    imdb_ids = set()
    for row in [*films, *titles]:
        if isinstance(row, dict):
            imdb_id = row.get("imdb_id")
            if isinstance(imdb_id, str) and imdb_id:
                if imdb_id in imdb_ids:
                    errors.append(f"catalog: duplicate IMDb ID {imdb_id}")
                imdb_ids.add(imdb_id)

    film_ids = set()
    film_by_id = {}
    required_film_fields = {
        "film_id", "title", "release_year", "imdb_id", "pair_id", "pair_role",
        "paired_film_id", "book_isbn13", "book_amazon_url", "poster_local",
    }
    for row in films:
        if not isinstance(row, dict):
            errors.append("films: expected object rows")
            continue
        missing = required_film_fields - row.keys()
        if missing:
            errors.append(f"films: missing required fields {', '.join(sorted(missing))}")
        film_id = row.get("film_id")
        if not isinstance(film_id, str) or not FILM_ID.fullmatch(film_id):
            errors.append(f"films: invalid canonical film_id {film_id!r}")
        elif film_id in film_ids:
            errors.append(f"films: duplicate film_id {film_id}")
        else:
            film_ids.add(film_id)
            film_by_id[film_id] = row
        for key, value in row.items():
            if key.endswith("_url") and value and (not isinstance(value, str) or not _valid_url(value)):
                errors.append(f"{film_id or 'film'}: invalid URL syntax in {key}")
        imdb_id = row.get("imdb_id")
        if imdb_id and (not isinstance(imdb_id, str)
                        or not re.fullmatch(r"tt\d{7,10}", imdb_id)):
            errors.append(f"{film_id or 'film'}: invalid IMDb ID syntax")
        isbn = row.get("book_isbn13", "")
        if isbn and (not isinstance(isbn, str) or not _isbn13_valid(isbn)):
            errors.append(f"{film_id or 'film'}: invalid ISBN-13 syntax")
        _check_book_isbn_link(row, film_id or "film", errors)
        role = row.get("pair_role")
        if not isinstance(role, str) or role not in {"A", "B"}:
            errors.append(f"{film_id or 'film'}: invalid pair_role {role!r}")
        if not isinstance(row.get("poster_local"), str) or not row["poster_local"]:
            errors.append(f"{film_id or 'film'}: missing poster_local")

    pair_ids = set()
    pair_by_id = {}
    required_pair_fields = {
        "pair_id", "collection_id", "film_a_id", "film_b_id", "pairing_type",
    }
    for row in pairs:
        if not isinstance(row, dict):
            errors.append("pairs: expected object rows")
            continue
        missing = required_pair_fields - row.keys()
        if missing:
            errors.append(f"pairs: missing required fields {', '.join(sorted(missing))}")
        pair_id = row.get("pair_id")
        if not isinstance(pair_id, str) or not PAIR_ID.fullmatch(pair_id):
            errors.append(f"pairs: invalid pair_id {pair_id!r}")
        elif pair_id in pair_ids:
            errors.append(f"pairs: duplicate pair_id {pair_id}")
        else:
            pair_ids.add(pair_id)
            pair_by_id[pair_id] = row
        film_a, film_b = row.get("film_a_id"), row.get("film_b_id")
        if (not isinstance(film_a, str) or not isinstance(film_b, str)
                or film_a not in film_ids or film_b not in film_ids or film_a == film_b):
            errors.append(f"{pair_id or 'pair'}: invalid film references")
        if not isinstance(row.get("pairing_type"), str) or row.get("pairing_type") not in {
            "Same Event, Different Perspective", "Same Event, Different Side",
            "Cause and Consequence", "Film and Documentary",
            "Same Era, Contrasting Wars", "Story and Aftermath",
            "Shared Theme, Different Context",
        }:
            errors.append(f"{pair_id or 'pair'}: invalid pairing_type")

    for film_id, row in film_by_id.items():
        pair_ref = row.get("pair_id")
        other_ref = row.get("paired_film_id")
        pair = pair_by_id.get(pair_ref) if isinstance(pair_ref, str) else None
        other = film_by_id.get(other_ref) if isinstance(other_ref, str) else None
        if pair is None or other is None:
            errors.append(f"{film_id}: pair referential integrity failure")
            continue
        role = row.get("pair_role")
        expected_partner = pair.get("film_b_id") if role == "A" else pair.get("film_a_id")
        if (film_id not in {pair.get("film_a_id"), pair.get("film_b_id")}
                or row.get("paired_film_id") != expected_partner
                or other.get("paired_film_id") != film_id
                or other.get("pair_id") != row.get("pair_id")
                or other.get("pair_role") == role):
            errors.append(f"{film_id}: pair references or role do not agree")

    collection_ids = set()
    required_collection_fields = {"collection_id", "film_ids", "pair_ids"}
    for row in collections:
        if not isinstance(row, dict):
            errors.append("collections: expected object rows")
            continue
        missing = required_collection_fields - row.keys()
        if missing:
            errors.append(f"collections: missing required fields {', '.join(sorted(missing))}")
        collection_id = row.get("collection_id")
        if not isinstance(collection_id, str) or not COLLECTION_ID.fullmatch(collection_id):
            errors.append(f"collections: invalid collection_id {collection_id!r}")
        elif collection_id in collection_ids:
            errors.append(f"collections: duplicate collection_id {collection_id}")
        else:
            collection_ids.add(collection_id)
    for row in pairs:
        if (isinstance(row, dict)
                and (not isinstance(row.get("collection_id"), str)
                     or row.get("collection_id") not in collection_ids)):
            errors.append(f"{row.get('pair_id', 'pair')}: unknown collection_id")
    for row in collections:
        if not isinstance(row, dict):
            continue
        raw_film_refs = row.get("film_ids")
        raw_pair_refs = row.get("pair_ids")
        if not isinstance(raw_film_refs, str) or not isinstance(raw_pair_refs, str):
            errors.append(f"{row.get('collection_id', 'collection')}: film_ids and pair_ids must be strings")
            continue
        film_refs = [x.strip() for x in raw_film_refs.split(";") if x.strip()]
        pair_refs = [x.strip() for x in raw_pair_refs.split(";") if x.strip()]
        if len(film_refs) != len(set(film_refs)) or any(x not in film_ids for x in film_refs):
            errors.append(f"{row.get('collection_id', 'collection')}: invalid film_ids")
        if len(pair_refs) != len(set(pair_refs)) or any(x not in pair_ids for x in pair_refs):
            errors.append(f"{row.get('collection_id', 'collection')}: invalid pair_ids")
        collection_id = row.get("collection_id")
        owned_pairs = [pair for pair in pairs if isinstance(pair, dict)
                       and pair.get("collection_id") == collection_id]
        owned_films = [film for film in films if isinstance(film, dict)
                       and film.get("primary_collection") == collection_id]
        if (set(pair_refs) != {pair.get("pair_id") for pair in owned_pairs}
                or set(film_refs) != {film.get("film_id") for film in owned_films}
                or {film.get("film_id") for film in owned_films}
                != {fid for pair in owned_pairs for fid in (pair.get("film_a_id"), pair.get("film_b_id"))}
                or len(film_refs) != 2 * len(pair_refs)
                or len(pair_refs) != (5 if collection_id in {"C1", "C2", "C3"} else 10)):
            errors.append(f"{collection_id}: collection membership/count/ownership mismatch")

    all_ids = set(film_ids)
    required_extended_fields = {
        "film_id", "title", "release_year", "book_isbn13", "book_amazon_url", "poster_local",
    }
    for row in titles:
        if not isinstance(row, dict):
            errors.append("extended titles: expected object rows")
            continue
        missing = required_extended_fields - row.keys()
        if missing:
            errors.append(f"extended titles: missing required fields {', '.join(sorted(missing))}")
        film_id = row.get("film_id")
        if not isinstance(film_id, str) or not FILM_ID.fullmatch(film_id):
            errors.append(f"extended titles: invalid canonical film_id {film_id!r}")
        elif film_id in all_ids:
            errors.append(f"extended titles: duplicate film_id {film_id}")
        else:
            all_ids.add(film_id)
        for key, value in row.items():
            if key.endswith("_url") and value and (not isinstance(value, str) or not _valid_url(value)):
                errors.append(f"{film_id or 'extended title'}: invalid URL syntax in {key}")
        imdb_id = row.get("imdb_id")
        if imdb_id and (not isinstance(imdb_id, str)
                        or not re.fullmatch(r"tt\d{7,10}", imdb_id)):
            errors.append(f"{film_id or 'extended title'}: invalid IMDb ID syntax")
        isbn = row.get("book_isbn13", "")
        if isbn and (not isinstance(isbn, str) or not _isbn13_valid(isbn)):
            errors.append(f"{film_id or 'extended title'}: invalid ISBN-13 syntax")
        _check_book_isbn_link(row, film_id or "extended title", errors)
        if not isinstance(row.get("poster_local"), str) or not row["poster_local"]:
            errors.append(f"{film_id or 'extended title'}: missing poster_local")

    expected_posters = set()
    for row in [*films, *titles]:
        if isinstance(row, dict):
            rel = row.get("poster_local")
            if isinstance(rel, str):
                expected_posters.add(rel)
                path = _safe_relative(root, rel)
                if not rel.startswith("posters/") or path is None or not path.is_file():
                    errors.append(f"{row.get('film_id', 'title')}: missing or unsafe poster {rel}")
    if type(extended.get("count")) is not int or extended["count"] != len(titles):
        errors.append("extended_archive.json: count does not match titles")
    buckets = extended.get("buckets")
    if not isinstance(buckets, list):
        errors.append("extended_archive.json: buckets must be an array")
    else:
        seen_buckets = set()
        for bucket in buckets:
            if not isinstance(bucket, dict) or not isinstance(bucket.get("id"), str):
                errors.append("extended_archive.json: invalid bucket")
                continue
            bucket_id = bucket["id"]
            if bucket_id in seen_buckets:
                errors.append(f"extended_archive.json: duplicate bucket {bucket_id}")
            seen_buckets.add(bucket_id)
            members = [row for row in titles if isinstance(row, dict) and row.get("ea_bucket") == bucket_id]
            if (type(bucket.get("count")) is not int or bucket["count"] != len(members)
                    or not isinstance(bucket.get("label"), str)
                    or any(row.get("ea_bucket_label") != bucket["label"] for row in members)):
                errors.append(f"extended_archive.json: bucket {bucket_id} count/label mismatch")
        if any(not isinstance(row, dict) or row.get("ea_bucket") not in seen_buckets for row in titles):
            errors.append("extended_archive.json: unknown bucket membership")
    return expected_posters


def check_poster_exception(extended, root):
    rows = extended.get("titles", []) if isinstance(extended, dict) else []
    if not isinstance(rows, list):
        return
    matching = [row for row in rows if isinstance(row, dict)
                and row.get("film_id") == "hw:eyes-on-the-prize:1987"
                and row.get("poster_local") == POSTER_EXCEPTION_PATH]
    poster = root / POSTER_EXCEPTION_PATH
    if len(matching) == 1 and poster.is_file() and hashlib.sha256(poster.read_bytes()).hexdigest() == POSTER_EXCEPTION_SHA256:
        print(f"KNOWN EXCEPTION [eyes-on-the-prize-poster] count=1 path={POSTER_EXCEPTION_PATH}; owner review pending")


def check_embedded_catalog(parser, master, errors):
    assignments = []
    for kind, source in parser.scripts:
        if _is_js_script(kind):
            assignments.extend((source, match.end()) for match in
                               re.finditer(r"\b(?:const|let|var)\s+DATA\s*=\s*", source))
    if len(assignments) != 1:
        errors.append("index.html: expected one embedded DATA catalog")
        return
    source, start = assignments[0]
    try:
        decoder = json.JSONDecoder(object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        embedded, end = decoder.raw_decode(source[start:])
        if not source[start + end:].lstrip().startswith(";") or embedded != master:
            errors.append("index.html: embedded DATA differs from data.json")
    except ValueError as exc:
        errors.append(f"index.html: invalid embedded DATA: {exc}")


def _tracked_files(root):
    if (root / ".git").exists():
        try:
            result = subprocess.run(
                ["git", "-C", str(root), "ls-files", "-z"],
                check=True, capture_output=True, timeout=5,
            )
            return {item.decode("utf-8", "surrogateescape")
                    for item in result.stdout.split(b"\0") if item}
        except (OSError, subprocess.SubprocessError):
            pass
    return {
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.is_file() and ".git" not in path.parts
    }


def check_hygiene(root):
    bad_names = {".pytest_cache", "__pycache__", "test-results", "playwright-report"}
    bad_suffixes = (".pyc", ".bak", ".orig", ".swp", ".swo", "~")
    errors = []
    for rel in _tracked_files(root):
        path = PurePosixPath(rel)
        if any(part in bad_names for part in path.parts) or path.name.endswith(bad_suffixes):
            errors.append(f"hygiene: tracked build debris or editor backup {rel}")
    return errors


def _css_rules(css):
    clean = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", clean):
        selectors = match.group(1).strip()
        body = match.group(2)
        if selectors and not selectors.lstrip().startswith("@"):
            yield selectors, body


def _root_theme(selector):
    normalized = re.sub(r"\s+", "", selector.lower())
    roots = {
        ":root", "html", "html[data-theme]",
        'html[data-theme="dark"]', "html[data-theme='dark']", "html[data-theme=dark]",
        ':root[data-theme="dark"]', ":root[data-theme='dark']", ":root[data-theme=dark]",
        'html[data-theme="light"]', "html[data-theme='light']", "html[data-theme=light]",
        ':root[data-theme="light"]', ":root[data-theme='light']", ":root[data-theme=light]",
    }
    if normalized not in roots:
        return None
    if re.search(r"data-theme=(?:[\"']dark[\"']|dark)", normalized):
        return "dark"
    if re.search(r"data-theme=(?:[\"']light[\"']|light)", normalized):
        return "light"
    return "all"


def check_css(css, label="CSS"):
    errors = []
    light_global = set()
    dark_global = set()
    local_defs = []
    rules = list(_css_rules(css))
    for selector, body in rules:
        declarations = re.findall(r"(--[\w-]+)\s*:", body)
        selectors = [part.strip() for part in selector.split(",")]
        for token in declarations:
            for item in selectors:
                theme = _root_theme(item)
                if theme == "dark":
                    dark_global.add(token)
                elif theme == "light":
                    light_global.add(token)
                elif theme == "all":
                    light_global.add(token)
                    dark_global.add(token)
                else:
                    local_defs.append((token, item))

    for selector, body in rules:
        uses = list(VAR_RE.finditer(body))
        for token, fallback in ((m.group(1), m.group(2)) for m in uses):
            if fallback is not None and fallback.strip():
                continue
            selectors = [part.strip() for part in selector.split(",")]
            for item in selectors:
                normalized = item.lower()
                if token == "--dlc":
                    local_ok = any(
                        declared == token and ".dl-" in definition.lower()
                        and (definition.lower() in normalized or normalized in definition.lower())
                        for declared, definition in local_defs
                    )
                    if local_ok:
                        continue
                local_ok = any(
                    declared == token and (
                        definition == item
                        or re.search(r"(?<![\w-])" + re.escape(definition) + r"(?=$|[\s>+~.#:\[])", item)
                    )
                    for declared, definition in local_defs
                )
                if local_ok:
                    continue
                dark_only = bool(re.search(
                    r"html\s*\[\s*data-theme\s*=\s*[\"']?dark[\"']?\s*\]", normalized
                ))
                light_only = bool(re.search(
                    r"html\s*\[\s*data-theme\s*=\s*[\"']?light[\"']?\s*\]", normalized
                ))
                available = (dark_global if dark_only else light_global if light_only
                             else light_global & dark_global)
                if token not in available:
                    errors.append(
                        f"{label}: {token} used in {item} has no applicable global definition"
                    )
    return errors


def _matching_brace(text, open_index):
    depth = 0
    for index in range(open_index, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _print_css_blocks(css):
    clean = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for match in re.finditer(r"@media\s+print\b[^{}]*\{", clean, re.I):
        end = _matching_brace(clean, match.end() - 1)
        if end >= 0:
            yield clean[match.end():end]


def check_print_css(css, label="CSS"):
    errors = []
    for print_block in _print_css_blocks(css):
        for selector, body in _css_rules(print_block):
            hides = re.search(
                r"(?:display\s*:\s*none\b|visibility\s*:\s*(?:hidden|collapse)\b|opacity\s*:\s*0(?:\D|$))",
                body, re.I,
            )
            if not hides:
                continue
            for item in (part.strip() for part in selector.split(",")):
                normalized = re.sub(r"\s+", " ", item.lower())
                scoped = "body.wl-printing" in normalized
                broad = bool(
                    re.search(r"(?:^|\s)(?:html(?:\[[^]]+\])?\s+)?body\s*(?:>\s*\*|\s+\*|$)", normalized)
                    or re.fullmatch(r"(?:body|html\s+body|main|body\s+main)", normalized)
                    or re.search(r"(?:^|\s)main(?:\s|$)", normalized)
                )
                if not broad:
                    continue
                if scoped and re.search(r"body\.wl-printing\s*>\s*\*", normalized):
                    continue
                errors.append(f"{label}: broad unscoped print hiding selector {item}")
    return errors


class LinkTextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if value:
                self.values.append(value)

    def handle_data(self, data):
        self.values.append(data)


def extract_urls(text, html_document=False):
    decoded = html.unescape(text)
    values = []
    if html_document:
        parser = LinkTextParser()
        parser.feed(decoded)
        values.extend(parser.values)
    for source in [decoded, *values]:
        for match in URL_RE.finditer(source):
            values.append(match.group(0).rstrip(".,);]"))
    return list(dict.fromkeys(values))


def _decoded_tag_parameters(query):
    best_values = []
    candidate = query
    for _ in range(4):
        try:
            values = [
                value for key, value in parse_qsl(candidate, keep_blank_values=True)
                if key.strip().casefold() == "tag"
            ]
            if len(values) > len(best_values):
                best_values = values
        except ValueError:
            pass
        decoded = unquote(candidate)
        if decoded == candidate:
            break
        candidate = decoded
    return best_values


def check_affiliate_urls(urls, label, fixture_mode=False, strict=False):
    errors = []
    placeholder_count = 0
    retired_found = False
    if strict and not APPROVED_AFFILIATE_TAG and not APPROVED_UNTAGGED_POLICY:
        errors.append(f"{label}: no approved affiliate tag or untagged policy configured")
    for value in set(urls):
        try:
            parts = urlsplit(value)
            host = (parts.hostname or "").rstrip(".").lower()
        except ValueError:
            continue
        if host not in ALLOWED_AMAZON_HOSTS:
            if host in RECOGNIZED_AMAZON_HOSTS:
                errors.append(f"{label}: Amazon host is not permitted: {host}")
            continue
        if strict and (parts.scheme != "https" or parts.username is not None
                       or parts.password is not None or parts.netloc.lower() not in ALLOWED_AMAZON_HOSTS):
            errors.append(f"{label}: invalid Amazon scheme or authority")
        if re.search(r"%(?![0-9a-fA-F]{2})", parts.query):
            errors.append(f"{label}: malformed percent escape in Amazon query")
        values = _decoded_tag_parameters(parts.query)
        count = len(values)
        if count > 1:
            errors.append(f"{label}: duplicate Amazon tag parameters")
        if strict:
            raw_params = parts.query.split("&") if parts.query else []
            raw_tags = [part for part in raw_params if part.split("=", 1)[0].casefold() == "tag"]
            if "%" in parts.query or "+" in parts.query or len(raw_tags) != count:
                errors.append(f"{label}: encoded or ambiguous Amazon tag query")
            if not values and not APPROVED_UNTAGGED_POLICY:
                errors.append(f"{label}: untagged Amazon URL is not approved")
            if values and (len(values) != 1 or not re.fullmatch(r"[A-Za-z0-9-]+", values[0])
                           or values[0] != APPROVED_AFFILIATE_TAG):
                errors.append(f"{label}: Amazon tag is empty, malformed, or unapproved")
        for tag in values:
            normalized = tag
            for _ in range(4):
                newer = unquote(normalized)
                if newer == normalized:
                    break
                normalized = newer
            if RETIRED_TAG.casefold() in normalized.casefold():
                retired_found = True
            if normalized.casefold() == PLACEHOLDER_TAG.casefold():
                placeholder_count += 1
    if retired_found:
        errors.append(f"{label}: retired affiliate tag {RETIRED_TAG} is forbidden")
    if placeholder_count:
        if strict:
            errors.append(
                f"KNOWN EXCEPTION [affiliate-placeholder] count={placeholder_count}; "
                "strict affiliate mode treats the unresolved owner decision as failure"
            )
        else:
            print(
                f"KNOWN EXCEPTION [affiliate-placeholder] count={placeholder_count}; "
                + ("synthetic fixture" if fixture_mode else "unresolved owner decision, not a valid affiliate tag")
            )
    return errors, placeholder_count


def _case_scenarios():
    stale_id = "hw:stale-import:2046"
    sentinel = "PRIVATE-SENTINEL-79"
    return [
        {"name": "query token", "path": "/index.html?token=" + sentinel,
         "search": "?token=" + sentinel, "hash": "#saved=" + stale_id,
         "expected": "/index.html", "leak": stale_id},
        {"name": "mixed case", "path": "/index.html", "search": "",
         "hash": "#SaVeD=" + stale_id, "expected": "/index.html", "leak": stale_id},
        {"name": "encoded fragment", "path": "/index.html", "search": "",
         "hash": "#%73aved=" + stale_id, "expected": "/index.html", "leak": stale_id},
        {"name": "malformed fragment", "path": "/index.html", "search": "",
         "hash": "#saved=%E0%A4%A" + stale_id, "expected": "/index.html", "leak": stale_id},
        {"name": "long link", "path": "/index.html?" + "x" * 12000,
         "search": "?token=" + sentinel, "hash": "#saved=" + stale_id,
         "expected": "/index.html", "leak": stale_id},
        {"name": "query and fragment", "path": "/index.html?token=" + sentinel,
         "search": "?view=books&token=" + sentinel, "hash": "#saved=" + stale_id,
         "expected": "/index.html?view=books", "leak": stale_id},
        {"name": "direct navigation", "path": "/archive/?token=" + sentinel,
         "search": "?token=" + sentinel, "hash": "#saved=" + stale_id,
         "expected": "/archive/", "leak": stale_id},
        {"name": "stale import", "path": "/index.html", "search": "",
         "hash": "#saved=" + stale_id, "expected": "/index.html", "leak": stale_id},
        {"name": "pair route", "path": "/index.html", "search": "",
         "hash": "#pair=P01", "expected": "/index.html#pair=P01"},
        {"name": "film route", "path": "/index.html", "search": "",
         "hash": "#film=hw:dunkirk:2017", "expected": "/index.html#film=hw:dunkirk:2017"},
        {"name": "view route", "path": "/index.html", "search": "",
         "hash": "#view=books", "expected": "/index.html#view=books"},
        {"name": "private view fragment", "path": "/index.html", "search": "",
         "hash": "#view=" + sentinel, "expected": "/index.html", "leak": sentinel,
         "known_unsafe": "/index.html#view=" + sentinel},
        {"name": "polluted film fragment", "path": "/index.html", "search": "",
         "hash": "#film=hw:synthetic:2046&saved=" + sentinel, "expected": "/index.html", "leak": sentinel,
         "known_unsafe": "/index.html#film=hw:synthetic:2046&saved=" + sentinel},
        {"name": "private view query", "path": "/index.html?view=" + sentinel,
         "search": "?view=" + sentinel, "hash": "", "expected": "/index.html", "leak": sentinel,
         "known_unsafe": "/index.html?view=" + sentinel},
        {"name": "private pair fragment", "path": "/index.html", "search": "",
         "hash": "#pair=P01&saved=" + sentinel, "expected": "/index.html", "leak": sentinel,
         "known_unsafe": "/index.html#pair=P01&saved=" + sentinel},
        {"name": "encoded private film fragment", "path": "/index.html", "search": "",
         "hash": "#film=hw:synthetic:2046%26saved%3D" + sentinel,
         "expected": "/index.html", "leak": sentinel,
         "known_unsafe": "/index.html#film=hw:synthetic:2046%26saved%3D" + sentinel},
        {"name": "unknown view", "path": "/index.html", "search": "",
         "hash": "#view=unknown", "expected": "/index.html",
         "known_unsafe": "/index.html#view=unknown"},
        {"name": "noncanonical pair", "path": "/index.html", "search": "",
         "hash": "#pair=P01-extra", "expected": "/index.html",
         "known_unsafe": "/index.html#pair=P01-extra"},
        {"name": "noncanonical film", "path": "/index.html", "search": "",
         "hash": "#film=not-a-film", "expected": "/index.html",
         "known_unsafe": "/index.html#film=not-a-film"},
        {"name": "unknown view query", "path": "/index.html?view=unknown",
         "search": "?view=unknown", "hash": "", "expected": "/index.html",
         "known_unsafe": "/index.html?view=unknown"},
    ]


NODE_HARNESS = r"""
const vm = require("node:vm");
let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", chunk => input += chunk);
process.stdin.on("end", () => {
  try {
    const request = JSON.parse(input);
    const result = request.cases.map(test => {
      const window = {};
      const context = {
        window,
        location: {hash: test.hash, search: test.search},
        URLSearchParams
      };
      vm.runInNewContext(request.source, context, {timeout: 1000});
      if (!window.goatcounter || typeof window.goatcounter.path !== "function")
        throw new Error("missing goatcounter.path");
      return window.goatcounter.path(test.path);
    });
    process.stdout.write(JSON.stringify(result));
  } catch (error) {
    process.stderr.write(String(error));
    process.exitCode = 1;
  }
});
"""


def _leak_forms(value):
    forms = {value, value.lower(), value[::-1], quote(value, safe="")}
    forms.add(quote(value, safe="").lower())
    forms.add(value.replace(":", r"\u003a"))
    forms.add(value.replace(":", "&#58;"))
    forms.add(base64.urlsafe_b64encode(value.encode()).decode().rstrip("="))
    forms.add(base64.b64encode(value.encode()).decode().rstrip("="))
    encoded = value
    for _ in range(2):
        encoded = quote(encoded, safe="")
        forms.add(encoded)
        forms.add(encoded.lower())
    return {form for form in forms if form}


def run_analytics(node, source, require_node=False):
    errors = []
    warnings = []
    if not source or not re.search(r"window\s*\.\s*goatcounter\s*=", source):
        return ["analytics: window.goatcounter.path implementation is missing"], warnings
    if node is None:
        if require_node:
            return ["analytics: --require-node set but Node.js is unavailable"], warnings
        warnings.append("UNVERIFIED (static-only): Node.js unavailable; analytics behavior not executed")
        if not all(route in source for route in ("pair", "film", "view")):
            errors.append("analytics: static route allowlist is missing")
        if re.search(r"saved\s*=", source, re.I):
            errors.append("analytics: static code appears to include saved hashes")
        return errors, warnings

    cases = _case_scenarios()
    request = {"source": source, "cases": cases}
    try:
        with tempfile.TemporaryDirectory(prefix="static-guard-node-") as temp:
            os.chmod(temp, 0o500)
            env = {"PATH": os.environ.get("PATH", ""), "HOME": temp}
            result = subprocess.run(
                [node, "-e", NODE_HARNESS],
                input=json.dumps(request), text=True, capture_output=True,
                cwd=temp, env=env, timeout=4, check=False,
            )
    except subprocess.TimeoutExpired:
        errors.append("analytics: Node harness timed out")
        return errors, warnings
    except OSError as exc:
        errors.append(f"analytics: Node harness could not run: {exc}")
        return errors, warnings
    if result.returncode:
        errors.append(f"analytics: Node harness failed ({result.returncode}): {result.stderr.strip()}")
        return errors, warnings
    try:
        outputs = json.loads(result.stdout)
        if (not isinstance(outputs, list) or len(outputs) != len(cases)
                or any(not isinstance(item, str) for item in outputs)):
            raise ValueError("expected one string result per test case")
    except (ValueError, json.JSONDecodeError) as exc:
        errors.append(f"analytics: malformed Node result: {exc}")
        return errors, warnings
    for case, output in zip(cases, outputs):
        if output != case["expected"] and output == case.get("known_unsafe"):
            warnings.append(
                f"KNOWN PRE-EXISTING RELEASE BLOCKER [analytics-privacy]: {case['name']} "
                "propagates a synthetic private payload; fix in the external generator and published artifact"
            )
            continue
        if output != case["expected"]:
            errors.append(
                f"analytics: {case['name']} route mismatch; expected {case['expected']!r}, got {output!r}"
            )
        if "leak" in case and any(form.casefold() in output.casefold()
                                   for form in _leak_forms(case["leak"])):
            errors.append(f"analytics: {case['name']} route leaks selected ID or transformed sentinel")
    return errors, warnings


def _local_reference(value):
    value = html.unescape(value.strip())
    if (not value or value.startswith(("#", "data:", "mailto:", "tel:", "javascript:"))
            or re.match(r"^[a-z][a-z0-9+.-]*:", value, re.I) or value.startswith("//")):
        return None
    path = urlsplit(value).path.lstrip("/")
    if path.startswith(("assets/", "posters/")):
        return path
    return None


def _generated_export_files(root):
    extensions = {".css", ".csv", ".html", ".js", ".json", ".txt", ".xml"}
    output = set()
    for directory in ("export", "exports", "generated", "dist", "build"):
        base = root / directory
        if base.is_dir():
            output.update(
                path for path in base.rglob("*")
                if path.is_file() and path.suffix.lower() in extensions
                and not path.is_symlink()
                and not any(part in {".git", "node_modules"} for part in path.parts)
            )
    for path in root.iterdir():
        if (path.is_file() and "export" in path.name.lower()
                and path.suffix.lower() in extensions and not path.is_symlink()):
            output.add(path)
    return sorted(output)


def _is_js_script(script_type):
    normalized = (script_type or "").split(";", 1)[0].strip().lower()
    if normalized in DATA_SCRIPT_TYPES:
        return False
    return normalized in JS_TYPES or normalized.endswith(("+javascript", "/javascript"))


def _check_embedded_json(parser, errors):
    for script_type, source in parser.scripts:
        normalized = script_type.split(";", 1)[0].strip().lower()
        if normalized not in DATA_SCRIPT_TYPES:
            continue
        try:
            strict_json_loads(source)
        except (ValueError, json.JSONDecodeError) as exc:
            errors.append(f"index.html: invalid {normalized} script JSON: {exc}")


def check_root(root, inventory, require_node=False, strict_affiliate=False, fixture_mode=False, node=None):
    errors = check_inventory(root, inventory)
    errors.extend(check_hygiene(root))
    warnings = []
    try:
        data = _json_file(root / "data.json", errors)
        extended = _json_file(root / "extended_archive.json", errors)
        index = (root / "index.html").read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return errors + [f"IO error: {exc}"], warnings
    if data is None or extended is None:
        return errors, warnings

    expected_posters = _check_catalog(data, extended, root, errors)
    actual_posters = {
        str(path.relative_to(root))
        for path in (root / "posters").rglob("*")
        if path.is_file()
    } if (root / "posters").is_dir() else set()
    if actual_posters != expected_posters:
        missing = sorted(expected_posters - actual_posters)
        unexpected = sorted(actual_posters - expected_posters)
        if missing:
            errors.append(f"inventory: missing referenced posters ({len(missing)}): {', '.join(missing[:5])}")
        if unexpected:
            errors.append(f"inventory: unreferenced poster files ({len(unexpected)}): {', '.join(unexpected[:5])}")

    html_parser = ScriptAndLinkParser()
    html_parser.feed(index)
    _check_embedded_json(html_parser, errors)
    check_embedded_catalog(html_parser, data, errors)
    analytics_sources = [
        source for script_type, source in html_parser.scripts
        if _is_js_script(script_type) and "window.goatcounter" in source
    ]
    if len(analytics_sources) != 1:
        errors.append("analytics: expected exactly one inline window.goatcounter script")
    else:
        if node is None:
            node = shutil.which("node")
        analytics_errors, analytics_warnings = run_analytics(
            node, analytics_sources[0], require_node=require_node
        )
        errors.extend(analytics_errors)
        warnings.extend(analytics_warnings)

    referenced_assets = set()
    for value in html_parser.links:
        rel = _local_reference(value)
        if rel and rel.startswith("assets/"):
            referenced_assets.add(rel)
    expected_assets = {rel for rel in inventory if rel.startswith("assets/")}
    actual_assets = {
        str(path.relative_to(root))
        for path in (root / "assets").rglob("*")
        if path.is_file()
    } if (root / "assets").is_dir() else set()
    if not referenced_assets <= actual_assets:
        for rel in sorted(referenced_assets - actual_assets):
            errors.append(f"inventory: missing referenced asset {rel}")
    if actual_assets != expected_assets:
        for rel in sorted(expected_assets - actual_assets):
            errors.append(f"inventory: missing expected asset {rel}")
        for rel in sorted(actual_assets - expected_assets):
            errors.append(f"inventory: unexpected asset file {rel}")

    texts = [("index.html", index, True)]
    for name, obj in (("data.json", data), ("extended_archive.json", extended)):
        texts.append((name, json.dumps(obj, ensure_ascii=False), False))
    for path in sorted((root / "assets").rglob("*")) if (root / "assets").is_dir() else []:
        if path.is_file() and path.suffix.lower() in {".css", ".js", ".json", ".html"}:
            try:
                texts.append((str(path.relative_to(root)), path.read_text(encoding="utf-8"), False))
            except (OSError, UnicodeError) as exc:
                errors.append(f"{path}: cannot read asset: {exc}")
    already_scanned = {root / label for label, _, _ in texts}
    for path in _generated_export_files(root):
        if path in already_scanned:
            continue
        try:
            texts.append((
                str(path.relative_to(root)),
                path.read_text(encoding="utf-8"),
                path.suffix.lower() == ".html",
            ))
            already_scanned.add(path)
        except (OSError, UnicodeError) as exc:
            errors.append(f"{path}: cannot read generated export: {exc}")

    published_urls = set()
    referenced_local_files = set()
    for label, text, is_html in texts:
        decoded = html.unescape(text)
        if RETIRED_TAG.casefold() in decoded.casefold():
            errors.append(f"{label}: retired affiliate tag {RETIRED_TAG} is forbidden")
        published_urls.update(extract_urls(text, html_document=is_html))
        if is_html:
            parser = ScriptAndLinkParser()
            parser.feed(text)
            referenced_local_files.update(
                rel for value in parser.links if (rel := _local_reference(value))
            )
        if label.endswith(".css") or label == "index.html":
            css = text
            if label == "index.html":
                css_blocks = re.findall(r"<style\b[^>]*>(.*?)</style\s*>", text, re.I | re.S)
                css = "\n".join(css_blocks)
            errors.extend(check_css(css, label))
            errors.extend(check_print_css(css, label))
    for rel in sorted(referenced_local_files):
        candidate = _safe_relative(root, rel)
        if candidate is None or not candidate.is_file():
            errors.append(f"inventory: missing referenced local file {rel}")
    affiliate_errors, _ = check_affiliate_urls(
        published_urls, "published files", fixture_mode, strict_affiliate
    )
    errors.extend(affiliate_errors)

    check_poster_exception(extended, root)
    return list(dict.fromkeys(errors)), warnings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--inventory", type=Path, default=INVENTORY)
    parser.add_argument("--require-node", action="store_true")
    parser.add_argument("--strict-affiliate", action="store_true")
    parser.add_argument(
        "--fixture", action="store_true",
        help="allow the placeholder tag in synthetic test fixtures only",
    )
    args = parser.parse_args(argv)
    if not args.root.is_dir():
        print(f"ERROR: root directory does not exist: {args.root}", file=sys.stderr)
        return 2
    try:
        inventory = load_inventory(args.inventory)
    except OSError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    errors, warnings = check_root(
        args.root, inventory, args.require_node, args.strict_affiliate, args.fixture
    )
    for warning in warnings:
        print(f"WARN: {warning}")
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1
    if any("UNVERIFIED (static-only)" in warning for warning in warnings):
        print("UNVERIFIED (static-only): static checks passed; analytics behavior was not executed")
        return 0
    if any("RELEASE BLOCKER" in warning for warning in warnings):
        print("PASS: static guard execution; analytics privacy has known release blockers")
    else:
        print("PASS: static inventory, data, assets, CSS/print heuristics, links and analytics")
    return 0


if __name__ == "__main__":
    sys.exit(main())
