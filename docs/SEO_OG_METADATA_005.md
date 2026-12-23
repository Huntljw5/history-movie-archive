# SEO-OG-METADATA-005 — History & War metadata, sitemap, robots and JSON-LD (Build A)

- **Authorized by:** Jeffery (repo owner), Dec 22, 2026, 9:34 PM CT ("Yes proceed as she directed. Hold C until the 26th").
- **Review basis:** Dot's pre-implementation review `OTHER-COPILOT-QUEUE-SPEC-001-REPLY` (bridge PR #42), section A, and Jeff's shared engineering guidance (bridge PR #39).
- **Base:** branch `dev/seo-og-metadata-005`, cut from `main` at `b6241647f8c94d48b138f7d58b64a737faf4fc52`.
- **Open the Copilot PR as a DRAFT against `dev/seo-og-metadata-005`.** Never target, push to, or merge into `main`. Nothing is published.

## Current state on `main` `b624164` (inspected read-only before launch)

- `index.html` `<head>` already has: one `<title>`, meta description, canonical `https://historymoviearchive.com/`, `og:type`, `og:url`, `og:title`, `og:description`, `og:image` (`https://historymoviearchive.com/og-card.png`), `og:image:width` 1200, `og:image:height` 630, `twitter:card` `summary_large_image`, `twitter:title`, `twitter:description`, `twitter:image`.
- **No JSON-LD** (`application/ld+json`) exists. This is the clearest proven gap.
- `og-card.png` is 1200x630, matching the declared dimensions. Keep this existing approved image.
- `sitemap.xml` lists exactly one URL, `https://historymoviearchive.com/`, with no fragments. `robots.txt` allows all and names the sitemap.
- The published catalog is 270 paired films + 135 double features + 15 collections (`data.json`) plus 225 Extended Archive titles (`extended_archive.json`), 495 titles in total. The current `<title>`/description mention "270 Films, 135 Double Features & Companion Books" and do not mention the Extended Archive. Treat this as a **candidate** gap only: change the wording only if you can show from the published catalog/page that it is inaccurate or incomplete, keep the existing site branding, and explain the decision in the PR description. Do not change counts speculatively.

## Goal

Fix only proven metadata gaps, and add a small offline checker that proves the metadata contract.

## File ownership (strict)

Only these may change:
1. `index.html` — **only inside `<head>`**, and only metadata elements (`<title>`, `<meta>`, `<link rel="canonical">`, a JSON-LD `<script type="application/ld+json">`). Do not touch the inline `<style>`, any script, or anything after `</head>`.
2. `sitemap.xml`
3. `robots.txt`
4. A new checker directory `tools/metadata_check/` (checker script, its own synthetic fixtures, its own tests, and a short README).

Do **not** touch `tests/`, `tools/link_health.py`, `research/`, `playwright.config.js`, `package.json`, `package-lock.json`, `requirements-dev.txt` (owned by the separate hardening assignment, draft PR #7), nor `data.json`, `extended_archive.json`, `posters/`, `og-card.png`, `CNAME`, `.nojekyll`, `README.md`.

## Rules

- Correct only proven gaps. Keep the existing approved `og-card.png`; add no new image and no third-party script, tracker, analytics or dependency. The checker must use only the Python standard library and be fully offline.
- Do not invent schema.org properties or values: no ratings, prices, authors, dates, reviews, awards or offers. Any JSON-LD must use standard types (for example `WebSite`) and only truthful values that appear in the published page or catalog (name, URL, description).
- Do **not** put `#view=` or any `#` fragment in `sitemap.xml`. Hash fragments are not sent to the server and cannot produce per-view metadata on GitHub Pages. No sitemap entries for fragments, redirects, duplicate aliases, or URLs that do not exist as real files. Do not create new route/stub pages; if per-view metadata would need crawlable paths, describe that as a separate future proposal in the PR description only.
- Canonical, `og:url` and image URLs must be absolute `https://historymoviearchive.com/...` URLs.
- Zero catalog, JS, CSS, or layout changes. Zero publishing, merges, or GitHub Actions workflows.

## Acceptance criteria

1. `tools/metadata_check/` contains an offline raw-HTML parser check (stdlib `html.parser`) that verifies, on the committed `index.html`: exactly one `<title>`; exactly one meta description; exactly one canonical with an absolute URL; required OG tags (`og:type`, `og:url`, `og:title`, `og:description`, `og:image`) and Twitter tags (`twitter:card`, `twitter:title`, `twitter:description`, `twitter:image`) each present exactly once with non-empty content; absolute `og:url`/`og:image`/`twitter:image`; the OG image file exists in the repo and its real pixel dimensions match any declared width/height.
2. The checker parses every JSON-LD block as valid JSON and checks that `@context`/`@type` are present and that names/URLs match the page metadata. It fails on duplicate or missing required tags.
3. The checker validates `sitemap.xml` as well-formed XML in the sitemaps.org namespace, with unique absolute canonical `https://historymoviearchive.com/` URLs, no `#` fragments, and every listed path resolving to a real file in the repo.
4. The checker validates `robots.txt` syntax and that its `Sitemap:` line names the real sitemap URL.
5. The checker has synthetic fixture tests (valid case plus missing, duplicate, relative-URL, fragment-in-sitemap, invalid JSON-LD and bad robots cases), exits non-zero on failure, and never writes to the files it checks.
6. Before/after SHA-256 hashes show `data.json`, `extended_archive.json`, `og-card.png`, `posters/`, `CNAME`, `.nojekyll`, `README.md` and the `index.html` content outside `<head>` are unchanged. Record the manifest in the PR description.
7. `git diff --stat dev/seo-og-metadata-005...HEAD` shows changes only in the owned files listed above.

## Definition of done

- All acceptance criteria pass, with exact commands and results listed in the PR description, plus a list of each metadata gap found and what was changed (or deliberately left unchanged, with the reason).
- Draft PR against `dev/seo-og-metadata-005`; no merge, no deploy.
