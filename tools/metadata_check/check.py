#!/usr/bin/env python3
"""Check the site's metadata without network access."""

import argparse
import json
import struct
import sys
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit


ORIGIN = "https://historymoviearchive.com"
NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
META = ("og:type", "og:url", "og:title", "og:description", "og:image",
        "twitter:card", "twitter:title", "twitter:description", "twitter:image")


class HeadParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_head = False
        self.in_title = False
        self.in_json = False
        self.titles = []
        self.metas = {}
        self.canonicals = []
        self.blocks = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "head":
            self.in_head = True
        if not self.in_head:
            return
        if tag == "title":
            self.titles.append("")
            self.in_title = True
        elif tag == "meta":
            for key in ("name", "property"):
                name = (attrs.get(key) or "").lower()
                if name:
                    self.metas.setdefault(name, []).append(attrs.get("content") or "")
        elif tag == "link" and "canonical" in (attrs.get("rel") or "").lower().split():
            self.canonicals.append(attrs.get("href") or "")
        elif tag == "script" and (attrs.get("type") or "").lower() == "application/ld+json":
            self.blocks.append("")
            self.in_json = True

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "script":
            self.in_json = False
        elif tag == "head":
            self.in_head = False

    def handle_data(self, data):
        if self.in_title:
            self.titles[-1] += data
        if self.in_json:
            self.blocks[-1] += data


def one(values, label, errors):
    if len(values) != 1 or not values[0].strip():
        errors.append(f"{label}: expected exactly one non-empty value")
        return ""
    return values[0].strip()


def local_url(value, label, root, errors):
    try:
        parts = urlsplit(value)
        path = unquote(parts.path)
        if (parts.scheme != "https" or parts.netloc != "historymoviearchive.com"
                or not path.startswith("/") or parts.query or parts.fragment
                or "#" in value or "\\" in path
                or any(part in (".", "..") for part in path.split("/"))):
            raise ValueError("expected an absolute, fragment-free site URL")
        file = (root / path.lstrip("/")).resolve()
        if not file.is_relative_to(root.resolve()):
            raise ValueError("path escapes repository")
        if file.is_dir():
            file = file / "index.html"
        if not file.is_file():
            raise ValueError("path does not resolve to a file")
        return file
    except (ValueError, OSError) as exc:
        errors.append(f"{label}: {exc}")
        return None


def check(root):
    root = Path(root)
    errors = []
    try:
        parser = HeadParser()
        parser.feed((root / "index.html").read_text(encoding="utf-8"))
        parser.close()
        title = one(parser.titles, "title", errors)
        description = one(parser.metas.get("description", []), "description", errors)
        canonical = one(parser.canonicals, "canonical", errors)
        local_url(canonical, "canonical", root, errors)
        values = {name: one(parser.metas.get(name, []), name, errors) for name in META}
        for name in ("og:url", "og:image", "twitter:image"):
            local_url(values[name], name, root, errors)
        if canonical and values["og:url"] != canonical:
            errors.append("og:url: does not match canonical")

        image = local_url(values["og:image"], "og:image", root, errors)
        if image:
            header = image.read_bytes()[:24]
            if (len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n"
                    or header[8:16] != b"\x00\x00\x00\rIHDR"):
                errors.append("og:image: invalid PNG header")
            else:
                width, height = struct.unpack(">II", header[16:24])
                for name, actual in (("og:image:width", width), ("og:image:height", height)):
                    declared = parser.metas.get(name, [])
                    if declared:
                        value = one(declared, name, errors)
                        if not value.isascii() or not value.isdecimal() or int(value) != actual:
                            errors.append(f"{name}: does not match PNG dimensions")

        if not parser.blocks:
            errors.append("JSON-LD: missing block")
        for block in parser.blocks:
            try:
                data = json.loads(block)
                if not isinstance(data, dict):
                    raise ValueError("expected an object")
                for key in ("@context", "@type"):
                    if not isinstance(data.get(key), str) or not data[key].strip():
                        errors.append(f"JSON-LD: missing {key}")
                if data.get("name") != title or data.get("url") != canonical:
                    errors.append("JSON-LD: name or URL does not match page metadata")
                if "description" in data and data["description"] != description:
                    errors.append("JSON-LD: description does not match page metadata")
            except (ValueError, TypeError) as exc:
                errors.append(f"JSON-LD: {exc}")

        sitemap = ET.parse(root / "sitemap.xml").getroot()
        if sitemap.tag != NS + "urlset":
            errors.append("sitemap: expected urlset in sitemaps.org namespace")
        entries = sitemap.findall(NS + "url")
        locations = []
        if not entries or len(entries) != len(sitemap):
            errors.append("sitemap: expected URL entries")
        for entry in entries:
            loc = one([(el.text or "").strip() for el in entry.findall(NS + "loc")],
                      "sitemap loc", errors)
            locations.append(loc)
            local_url(loc, "sitemap loc", root, errors)
            if loc != canonical:
                errors.append("sitemap loc: does not match page canonical")
        if len(set(locations)) != len(locations):
            errors.append("sitemap: duplicate URLs")

        robots = (root / "robots.txt").read_text(encoding="utf-8")
        sitemaps = []
        has_agent = False
        for number, line in enumerate(robots.splitlines(), 1):
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            if ":" not in line:
                errors.append(f"robots line {number}: missing colon")
                continue
            directive, value = (part.strip() for part in line.split(":", 1))
            directive = directive.lower()
            if directive == "user-agent":
                has_agent = has_agent or bool(value)
                if not value:
                    errors.append(f"robots line {number}: empty user-agent")
            elif directive == "sitemap":
                sitemaps.append(value)
            elif directive in ("allow", "disallow"):
                if not has_agent or (value and not value.startswith("/")):
                    errors.append(f"robots line {number}: invalid rule")
            else:
                errors.append(f"robots line {number}: unsupported directive")
        if not has_agent:
            errors.append("robots: missing user-agent")
        if sitemaps != [ORIGIN + "/sitemap.xml"]:
            errors.append("robots: expected exactly one real sitemap URL")
        local_url(ORIGIN + "/sitemap.xml", "robots sitemap", root, errors)
    except (OSError, UnicodeError, ET.ParseError) as exc:
        errors.append(str(exc))
    return errors


def main():
    argument_parser = argparse.ArgumentParser(description=__doc__)
    argument_parser.add_argument("root", nargs="?", type=Path,
                                 default=Path(__file__).resolve().parents[2])
    args = argument_parser.parse_args()
    errors = check(args.root)
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print("PASS: metadata, JSON-LD, sitemap, and robots")
    return 0


if __name__ == "__main__":
    sys.exit(main())
