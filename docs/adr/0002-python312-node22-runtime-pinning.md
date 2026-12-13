# ADR-0002: Explicit Runtime Pinning (Python 3.12 LTS & Node.js 22 LTS)

- **Status:** Accepted
- **Date:** 2026-12-13
- **Reference:** `KISHAAN_ARCHITECTURE_AND_PLANNING.md` (Sections 3.1, 16, 17)

## Context
The Windows workstation includes newer global Python versions (3.14/3.15), which risk missing prebuilt C-extension wheels for geospatial and ML packages (`geoalchemy2`, `shapely`, `scikit-learn`, `xgboost`, `transformers`).

## Decision
1. Pin Python to **3.12.10** across `.python-version`, `pyproject.toml` (`>=3.12,<3.13`), CI workflows, and Render service configuration.
2. On Windows, explicitly create and manage virtual environments using `py -3.12 -m venv .venv` and never invoke the unpinned global `python` alias outside `.venv`.
3. Pin Node.js to **22 LTS** across `.nvmrc`, `apps/web/package.json` (`engines.node`), CI workflows, and Render.

## Consequences
- Predictable binary wheel availability on Windows dev and Linux Render containers.
- Zero accidental environment drift between host, CI, and Render deployments.
