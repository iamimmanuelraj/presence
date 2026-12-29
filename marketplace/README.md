# Presence on Frappe's marketplaces

Presence has a place in two lists. Neither reads this folder by itself, and neither notices a new release by itself.

- **[frappe/marketplace](https://github.com/frappe/marketplace)** is a registry on GitHub. A pull request there adds an app or a release. `apps-entry.json` in this folder is the entry of Presence in its `apps.json`.
- **[Frappe Cloud Marketplace](https://frappecloud.com/marketplace)** has its listing in the Frappe Cloud dashboard. Frappe reviews each version that is submitted there.

## After each release

1. Open a pull request on frappe/marketplace that adds the release to `apps/presence.json`, for example with the registry's `tools/add_release.py`. Its check installs the release on a real bench.
2. In the Frappe Cloud dashboard, open Presence under Marketplace and submit the new release of `version-16` for review.

## What both lists need from this repository

- The repository is public, and the released commit is on `version-16`.
- `pyproject.toml` declares the version, taken from `presence/__init__.py`, and `[tool.bench.frappe-dependencies]`.
- The logo is in `presence/public/images/`, as a square SVG and a 512 px PNG. `logo_url` in `apps-entry.json` points at the raw PNG on GitHub.
- CI runs the Semgrep rules of the frappe/marketplace check on every pull request.
