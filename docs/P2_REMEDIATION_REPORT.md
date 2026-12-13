# KISHAAN — Phase P2 Remediation Report

**Document ID:** `KISHAAN-REM-P2-001`  
**Milestone:** Milestone 002 — Phase P2: Architecture, Security Hardening, Infrastructure & Documentation  
**Date:** 2026-12-13  
**Workspace:** `C:\dev\KISHAAN`  

---

## 1. Executive Summary

All Phase **P2** tasks have been implemented and verified across the backend (`services/api`), isolated AI/ML service (`services/ml`), frontend (`apps/web`), CI workflow (`.github/workflows/ci.yml`), Docker Compose (`infra/docker-compose.dev.yml`), and documentation (`docs/`, `README.md`).

| P2 Task | Status | Summary |
|---|---|---|
| Task 1 — Frontend API Client (`api-client.ts`) | **PASS** | Defaults `credentials: "include"`, generates/propagates `X-Request-ID`, preserves RFC 9457 `ApiProblemError`, and passes 6 Vitest tests. |
| Task 2 — Security Headers & JWT `iss`/`aud` | **PASS** | Added CSP on Next.js & FastAPI, conditional HTTPS-only `Strict-Transport-Security`, `Permissions-Policy`, and strict JWT `iss`/`aud` + required-claims validation. |
| Task 3 — Clean Architecture Boundaries | **PASS** | Added consistent `domain/`, `application/`, `infrastructure/` package boundaries across all 12 API modules while preserving `properties/` and avoiding premature abstractions. |
| Task 4 — Docker Compose Parameterization | **PASS** (Syntax) / **NOT VERIFIED** (Runtime) | Parameterized `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_PORT`, `REDIS_PORT` via `.env` with safe local defaults; container startup unverified (`docker` absent locally). |
| Task 5 — CI OpenAPI Drift Check | **PASS** | Added `--check` mode to `export_openapi.py`, synced `docs/api/openapi.json`, and wired OpenAPI drift verification and locked installs into `.github/workflows/ci.yml`. |
| Task 6 — Documentation & Mypy Cleanup | **PASS** | Removed unused `mypy` overrides (`77` source files clean), created `docs/ARCHITECTURE_REFERENCE.md` and `ADR-0004`, and updated `README.md`. |
| Task 7 — Git Inspection (No Commit/Push) | **PASS** | Inspected `main` branch and working tree; zero commits/pushes executed pending explicit user approval. |

---

## 2. Modified & Created Files

### Created
- `services/api/app/modules/<11 modules>/{domain,application,infrastructure}/__init__.py` (33 package files aligning `auth`, `users`, `agricultural`, `commercial`, `enquiries`, `leases`, `payments`, `verification`, `notifications`, `ai_gateway`, `admin` with `properties`).
- `docs/ARCHITECTURE_REFERENCE.md` — reconciles root `KISHAAN_ARCHITECTURE_AND_PLANNING.md` with Section 14's `docs/` layout.
- `docs/adr/0004-deferred-decisions-and-section17-status.md` — records unresolved Section 17 decisions, deferred Render services, and deferred `next@16` upgrade.
- `docs/P2_REMEDIATION_REPORT.md` — this report.

### Modified
- `apps/web/src/lib/api-client.ts` — added `generateRequestId()`, `X-Request-ID` propagation, default `credentials: "include"`, and `responseRequestId` fallback on error payloads.
- `apps/web/tests/foundation.test.ts` — expanded Vitest suite from 2 to 6 tests covering `credentials`, `X-Request-ID`, `ApiProblemError`, and non-JSON fallback.
- `apps/web/next.config.ts` — added `Content-Security-Policy`, `Permissions-Policy`, and production-only `Strict-Transport-Security`.
- `services/api/app/core/config.py` — added `jwt_issuer` (`kishaan-api`) and `jwt_audience` (`kishaan-clients`).
- `services/api/app/core/security.py` — enforces `iss`, `aud`, and required claims (`exp`, `iat`, `sub`, `iss`, `aud`, `type`) in `create_access_token` and `decode_access_token`.
- `services/api/app/core/middleware.py` — adds strict API `Content-Security-Policy` (excluding `/docs`, `/redoc`, `/openapi.json`) and HTTPS-production `Strict-Transport-Security`.
- `services/api/tests/test_health.py` & `services/api/tests/test_security_and_logging.py` — added CSP, HTTPS-only HSTS, and JWT `iss`/`aud` rejection tests.
- `services/api/pyproject.toml` — removed unused `[[tool.mypy.overrides]]` for `geoalchemy2.*` and `shapely.*`.
- `services/api/scripts/export_openapi.py` & `docs/api/openapi.json` — implemented `--check` drift comparison and refreshed `docs/api/openapi.json`.
- `.github/workflows/ci.yml` — switched `api-ci` and `ml-ci` to locked `requirements-dev.lock` installs and added `python scripts/export_openapi.py --check`.
- `infra/docker-compose.dev.yml` & `.env.example` — parameterized PostgreSQL and Redis credentials/ports via `.env` with local defaults.
- `README.md` — documented OpenAPI drift commands, Compose `.env` usage, and `docs/ARCHITECTURE_REFERENCE.md`.

---

## 3. Security Improvements

1. **Browser & Transport Hardening:**
   - Next.js emits `Content-Security-Policy` (`default-src 'self'`, `'unsafe-eval'` stripped in production, `connect-src` scoped to `'self'` + `NEXT_PUBLIC_API_BASE_URL` origin, `frame-ancestors 'none'`, `base-uri 'self'`, `form-action 'self'`), `Permissions-Policy`, and production `Strict-Transport-Security`.
   - FastAPI emits `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; base-uri 'none'` on API endpoints and `Strict-Transport-Security: max-age=31536000; includeSubDomains` when `APP_ENV=production` over HTTPS.
2. **JWT Validation Hardening:** `decode_access_token()` rejects tokens lacking or mismatching `iss` (`kishaan-api`) or `aud` (`kishaan-clients`).
3. **End-to-End Correlation & Cookie Auth Readiness:** `apiFetch()` automatically generates/propagates `X-Request-ID` and sends `credentials: "include"` for upcoming `HttpOnly` refresh token cookies.

---

## 4. Test Commands & Actual Observed Results

| Check | Command | Observed Output | Status |
|---|---|---|---|
| Compose & CI YAML syntax | `.\.venv\Scripts\python.exe -c "import yaml, pathlib; ..."` | `compose_services: ['postgres', 'redis']`, `ci_jobs: ['api-ci', 'ml-ci', 'web-ci']` | **PASS** |
| OpenAPI export & drift check | `python scripts/export_openapi.py` + `python scripts/export_openapi.py --check` | `OpenAPI schema is up to date (no drift).` | **PASS** |
| API Ruff lint | `..\..\.venv\Scripts\ruff.exe check app tests scripts` | `All checks passed!` | **PASS** |
| API Mypy strict check | `..\..\.venv\Scripts\mypy.exe app` | `Success: no issues found in 77 source files` (zero unused-section notes) | **PASS** |
| API unit tests (SQLite isolated) | `..\..\.venv\Scripts\pytest.exe -m "not integration" -v` | **42 passed, 3 deselected in 1.30s** | **PASS** |
| API integration tests (Live DB/Redis) | `pytest -m integration -v` (requires running Postgres+PostGIS & Redis) | Not re-run live; earlier offline check failed cleanly (`exit 1`) | **NOT VERIFIED** |
| ML Ruff, Mypy & tests | `ruff check app tests`, `mypy app`, `pytest -v` in `services\ml\.venv` | `All checks passed!`, `6 source files` clean, **16 passed in 1.30s** | **PASS** |
| Python dependency checks | `pip check` in `.venv` and `services\ml\.venv` | `No broken requirements found.` (both) | **PASS** |
| Frontend lint | `cd apps/web; npm run lint` | `No ESLint warnings or errors` | **PASS** |
| Frontend TypeScript | `cd apps/web; npm run typecheck` | Exit `0` | **PASS** |
| Frontend unit tests | `cd apps/web; npm test` | **6 passed (6)** (`vitest v5.1.2`) | **PASS** |
| Frontend production build | `cd apps/web; npm run build` | Compiled and generated 9 routes cleanly | **PASS** |
| NPM security audit | `cd apps/web; npm audit` | 2 remaining vulnerabilities (`next` -> `postcss`); 0 critical | **WARNING** |

---

## 5. Remaining Vulnerabilities & Deferred Decisions

- **Remaining NPM Vulnerabilities (`WARNING` / `DEFERRED`):**
  - `postcss <= 8.5.22` (nested at `node_modules/next/node_modules/postcss@8.4.31`, 1 high) and `next` (`15.5.29`, 1 moderate) remain because remediation requires `next@16.5.1` (a major version upgrade removing `next lint` and introducing Next 16 breaking changes). Risk in Milestone 002 is build-time CSS processing only.
- **Unresolved Architecture Decisions (`DEFERRED`):**
  - All 10 stakeholder items from `KISHAAN_ARCHITECTURE_AND_PLANNING.md` Section 17, plus deferred Render `kishaan-worker`/`kishaan-ml` activation, are formally tracked in [ADR-0004](file:///C:/dev/KISHAAN/docs/adr/0004-deferred-decisions-and-section17-status.md).

---

## 6. Infrastructure Limitations (`NOT VERIFIED`)

- **Local Docker / PostgreSQL+PostGIS / Redis:** Neither `docker` nor `psql` is installed on this Windows host. Therefore, `infra/docker-compose.dev.yml` container startup, `alembic upgrade head` against live PostgreSQL+PostGIS, and live passing of `pytest -m integration` remain **NOT VERIFIED** locally and must be verified in GitHub Actions `api-ci` or on a Docker-enabled workstation.
- **Render Deployment:** `infra/render.yaml` has been validated syntactically (`PyYAML`), not deployed to Render.

---

## 7. Git Status & Proposed Initial Commit Scope (Not Executed)

- **Branch:** `main` (zero commits yet; no remote configured; nothing committed or pushed).
- **Proposed Initial Commit Contents (pending user approval):**
  - Root: `.editorconfig`, `.env.example`, `.gitattributes`, `.gitignore`, `.nvmrc`, `.python-version`, `KISHAAN_ARCHITECTURE_AND_PLANNING.md`, `README.md`
  - CI & Infra: `.github/workflows/ci.yml`, `infra/docker-compose.dev.yml`, `infra/postgres/init-postgis.sql`, `infra/render.yaml`
  - Docs: `docs/ARCHITECTURE_REFERENCE.md`, `docs/adr/0001..0004`, `docs/api/openapi.json`, `docs/P0_INDEPENDENT_VERIFICATION_REPORT.md`, `docs/P1_REMEDIATION_REPORT.md`, `docs/P2_REMEDIATION_REPORT.md`
  - Services & Web: `apps/web/`, `services/api/`, `services/ml/` (`.venv/`, `services/ml/.venv/`, `node_modules/`, `.next/`, and caches excluded by `.gitignore`).

---

## 8. Final Milestone 002 Readiness Assessment

| Readiness Dimension | Assessment |
|---|---|
| Local Code, Tests, Types, Build & Security Baseline | **PASS** (API 42/42 unit tests, ML 16/16 tests, Web 6/6 tests + production build, strict mypy/TS, lockfiles, CSP/HSTS/CORS/JWT `iss`+`aud`) |
| Live PostgreSQL+PostGIS, Redis & Docker Integration | **NOT VERIFIED** locally (ready for CI/Docker execution) |
| Milestone 002 Foundation Stability | **READY FOR INDEPENDENT REVIEW & INITIAL COMMIT APPROVAL** |

**Stopped after Phase P2. Awaiting independent review and approval before any Git commit or Milestone 003 work.**
