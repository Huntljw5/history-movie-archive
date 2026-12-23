import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from check import check


ORIGIN = "https://historymoviearchive.com"
SCRIPT = Path(__file__).with_name("check.py")
TITLE = "Example title"
DESCRIPTION = "Example description"
BLOCK = json.dumps({"@context": "https://schema.org", "@type": "WebSite",
                    "name": TITLE, "url": ORIGIN + "/", "description": DESCRIPTION})
HTML = f"""<!doctype html><html><head>
<title>{TITLE}</title>
<meta name="description" content="{DESCRIPTION}">
<link rel="canonical" href="{ORIGIN}/">
<meta property="og:type" content="website">
<meta property="og:url" content="{ORIGIN}/">
<meta property="og:title" content="{TITLE}">
<meta property="og:description" content="{DESCRIPTION}">
<meta property="og:image" content="{ORIGIN}/image.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{TITLE}">
<meta name="twitter:description" content="{DESCRIPTION}">
<meta name="twitter:image" content="{ORIGIN}/image.png">
<script type="application/ld+json">{BLOCK}</script>
</head><body></body></html>"""
SITEMAP = f"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>{ORIGIN}/</loc></url></urlset>"""
ROBOTS = f"User-agent: *\nAllow: /\nSitemap: {ORIGIN}/sitemap.xml\n"


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.write("index.html", HTML)
        self.write("sitemap.xml", SITEMAP)
        self.write("robots.txt", ROBOTS)
        (self.root / "image.png").write_bytes(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 1200, 630))

    def write(self, name, content):
        (self.root / name).write_text(content, encoding="utf-8")

    def assert_error(self, message):
        self.assertTrue(any(message in error for error in check(self.root)),
                        check(self.root))

    def test_valid_and_read_only(self):
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        self.assertEqual(check(self.root), [])
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.root.iterdir()})
        result = subprocess.run([sys.executable, str(SCRIPT), str(self.root)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_and_duplicate_tags(self):
        tags = {
            "title": f"<title>{TITLE}</title>",
            "description": f'<meta name="description" content="{DESCRIPTION}">',
            "canonical": f'<link rel="canonical" href="{ORIGIN}/">',
            "og:type": '<meta property="og:type" content="website">',
            "og:url": f'<meta property="og:url" content="{ORIGIN}/">',
            "og:title": f'<meta property="og:title" content="{TITLE}">',
            "og:description": f'<meta property="og:description" content="{DESCRIPTION}">',
            "og:image": f'<meta property="og:image" content="{ORIGIN}/image.png">',
            "twitter:card": '<meta name="twitter:card" content="summary_large_image">',
            "twitter:title": f'<meta name="twitter:title" content="{TITLE}">',
            "twitter:description": f'<meta name="twitter:description" content="{DESCRIPTION}">',
            "twitter:image": f'<meta name="twitter:image" content="{ORIGIN}/image.png">',
        }
        for name, tag in tags.items():
            for replacement in ("", tag + tag):
                with self.subTest(name=name, replacement=replacement):
                    self.write("index.html", HTML.replace(tag, replacement))
                    self.assert_error(f"{name}: expected exactly one")

    def test_relative_url_and_cli_failure(self):
        self.write("index.html", HTML.replace(f'href="{ORIGIN}/"', 'href="/"'))
        self.assert_error("canonical:")
        result = subprocess.run([sys.executable, str(SCRIPT), str(self.root)],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FAIL:", result.stderr)

    def test_image_dimensions_and_missing_image(self):
        self.write("index.html", HTML.replace('content="630"', 'content="631"'))
        self.assert_error("og:image:height")
        (self.root / "image.png").unlink()
        self.assert_error("path does not resolve to a file")

    def test_sitemap_fragment_duplicate_and_namespace(self):
        for content, message in (
            (SITEMAP.replace(f"{ORIGIN}/", f"{ORIGIN}/#view=films"), "sitemap loc:"),
            (SITEMAP.replace("</urlset>", f"<url><loc>{ORIGIN}/</loc></url></urlset>"), "duplicate URLs"),
            (SITEMAP.replace("http://www.sitemaps.org/schemas/sitemap/0.9", "wrong"), "namespace"),
        ):
            with self.subTest(message=message):
                self.write("sitemap.xml", content)
                self.assert_error(message)

    def test_invalid_missing_and_mismatched_json_ld(self):
        for replacement in ("{invalid", "", json.dumps({"@type": "WebSite", "name": "wrong"})):
            with self.subTest(replacement=replacement):
                self.write("index.html", HTML.replace(BLOCK, replacement))
                self.assert_error("JSON-LD:")
        self.write("index.html", HTML.replace("</head>",
                   '<script type="application/ld+json">{bad}</script></head>'))
        self.assert_error("JSON-LD:")

    def test_bad_robots(self):
        for content in ("User-agent *\n", "User-agent: *\nSitemap: /sitemap.xml\n",
                        "Disallow: /private\n" + ROBOTS):
            with self.subTest(content=content):
                self.write("robots.txt", content)
                self.assert_error("robots")


if __name__ == "__main__":
    unittest.main()
