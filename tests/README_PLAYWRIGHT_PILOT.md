# Pilot #3 — Playwright desktop + 390px mobile regression suite

This suite exercises the existing static site at desktop (1280×800) and mobile (390×844)
viewports. It covers Double Features, Collections, All Films, Timeline, Reading List, and
Extended Archive.

## Setup and commands

Requirements: Node.js/npm, Python 3, and Playwright's Chromium browser.

```sh
npm ci
npx playwright install chromium
npm test
```

Run one viewport with `npm run test:desktop` or `npm run test:mobile`. Playwright starts
`python3 -m http.server` locally for each run. Tests abort requests to other origins, use an
isolated browser context per test, and verify that same-origin images load.

## Validation results

- Desktop (1280×800): 5 passed, 0 failed.
- Mobile (390×844): 5 passed, 0 failed.
- Existing site defects observed: none.

## Scope

Tests and test setup only. Do not change `index.html`, live site assets, catalog data,
GitHub Actions, `main`, or the prior pilot branches. No merges or deploys.
