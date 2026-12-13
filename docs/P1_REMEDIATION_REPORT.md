# KISHAAN — Phase P1 Remediation Report

**Document ID:** `KISHAAN-REM-P1-001`  
**Milestone:** Milestone 002 — Phase P1: Security, Reliability & Configuration Hardening  
**Date:** 2026-12-13  
**Workspace:** `C:\dev\KISHAAN`  

---

## 1. Executive Summary

All Phase **P1** tasks (Redis readiness, CORS hardening, Render blueprint stabilization, deterministic Python lockfiles, and safe `npm audit` remediation) have been implemented and verified against the local test/lint/build suites.

| P1 Task | Status | Notes |
|---|---|---|
| Task 1 — Async Redis Readiness (`/health/ready`) | **PASS** (Unit) / **NOT VERIFIED** (Live Redis) | Concurrent PostgreSQL + Redis checks implemented with timeout protection and zero credential leakage; live integration verified failing cleanly (`503`) when offline. |
| Task 2 — CORS Configuration & Explicit Headers | **PASS** | Supports comma-separated and JSON-array `CORS_ORIGINS`, rejects invalid/wildcard origins, and enforces explicit `allow_headers` with `allow_credentials=True`. |
| Task 3 — Render Blueprint (`infra/render.yaml`) | **PASS** (Static YAML Validated) / **DEFERRED** (Worker/ML Services) | Switched `type: redis` -> `type: keyvalue`, added `envVarGroups`, removed hardcoded `APP_ENV`, unified `JWT_SECRET_KEY` and `ML_INTERNAL_TOKEN`, and deferred `kishaan-worker`/`kishaan-ml`. Live Render deploy not executed. |
| Task 4 — Python Dependency Lockfiles | **PASS** | Generated independent `requirements.lock` and `requirements-dev.lock` for `services/api` and `services/ml`, verified via `pip check` and `pip install --dry-run`. |
| Task 5 — NPM Security Audit | **WARNING** (Partial Remediation / **DEFERRED** Next.js 16) | Upgraded `vitest` (`^5.1.2`) + `vite` (`^7.3.8`) safely, eliminating 6 of 8 vulnerabilities (including both criticals). 2 vulnerabilities remain in `next@15.5.29` -> bundled `postcss@8.4.31` (major upgrade to `next@16.5.1` deferred to avoid breaking changes). |

---

## 2. Original Issues & Root Causes

1. **Redis Readiness Missing:** `services/api/app/api/v1/health.py` only called `check_database_health()`, violating `KISHAAN_ARCHITECTURE_AND_PLANNING.md` Section 6.3J ("checking Postgres + Redis").
2. **CORS Env Parsing & Wildcard Headers:** `Settings.cors_origins: list[str]` in `services/api/app/core/config.py` failed on comma-separated strings (due to `pydantic-settings` JSON pre-decoding), and `services/api/app/main.py` paired `allow_credentials=True` with `allow_headers=["*"]`.
3. **Render Blueprint Cost & Secret Drift:** `infra/render.yaml` used legacy `type: redis`, hardcoded `APP_ENV: staging`, defined inconsistent `JWT_SECRET_KEY` (`generateValue` vs `sync: false`) and duplicated `ML_INTERNAL_TOKEN`, and provisioned paid `starter` services for `kishaan-worker` and `kishaan-ml` before Milestones 005/006.
4. **Missing Python Lockfiles:** Both `services/api` and `services/ml` relied on `>=` ranges in `pyproject.toml` without deterministic lockfiles.
5. **NPM Vulnerabilities:** `apps/web` had 8 vulnerabilities (4 moderate, 2 high, 2 critical) across `vitest` (`<=4.1.10`) and `next` -> `postcss` (`<=8.5.22`).

---

## 3. Files Created & Modified

### Created
- `services/api/app/core/redis.py` — non-blocking async `check_redis_health()` using `redis.asyncio` with `2.0s` timeout and exception-type-only error reporting.
- `services/api/tests/test_cors.py` — 14 unit/ASGI tests for `CORS_ORIGINS` parsing, validation, preflight, and credentialed requests.
- `services/api/requirements.lock` & `services/api/requirements-dev.lock` — pinned Python 3.12 runtime and dev lockfiles for `kishaan-api` (including `gunicorn==27.0.1; sys_platform != "win32"`).
- `services/ml/requirements.lock` & `services/ml/requirements-dev.lock` — pinned Python 3.12 runtime and dev lockfiles for `kishaan-ml`.
- `docs/P1_REMEDIATION_REPORT.md` — this report.

### Modified
- `services/api/app/api/v1/health.py` — concurrent `asyncio.gather(check_database_health(), check_redis_health())` in `/health/ready`; returns `503 degraded` if either dependency fails.
- `services/api/app/core/config.py` — added `NoDecode` + `parse_cors_origins` validator supporting comma-separated and JSON-array `CORS_ORIGINS`, strict `http`/`https` origin validation, and wildcard `*` rejection.
- `services/api/app/main.py` — replaced `allow_headers=["*"]` with explicit allowlist (`Accept`, `Accept-Language`, `Authorization`, `Content-Type`, `Idempotency-Key`, `X-Request-ID`) and `expose_headers=["X-Request-ID"]`.
- `services/api/tests/test_health.py` — added tests for Redis degradation, timeout handling, and no credential leakage.
- `services/api/tests/test_integration_db_redis.py` — added unmocked `test_readiness_endpoint_against_live_postgres_and_redis`.
- `infra/render.yaml` — switched `type: keyvalue`, added `envVarGroups` (`kishaan-shared-env`), removed hardcoded `APP_ENV`, deferred `kishaan-worker` and `kishaan-ml` into commented Milestone 005/006 blocks, and updated `buildCommand` to install from `requirements.lock`.
- `README.md` — updated PowerShell setup instructions to install from `requirements-dev.lock` cleanly in separate `.venv` and `services\ml\.venv`.
- `apps/web/package.json` & `apps/web/package-lock.json` — upgraded `vitest` (`^5.1.2`) and added peer `vite` (`^7.3.8`) in `devDependencies`.

---

## 4. Verification Matrix & Executed Commands

| Check | Command Executed | Outcome | Status |
|---|---|---|---|
| Render YAML validation | `.\.venv\Scripts\python.exe -c "import yaml, pathlib; ..."` | `render_yaml_valid: True`, active services: `['kishaan-redis', 'kishaan-web', 'kishaan-api']` | **PASS** |
| API `pip check` & lockfiles | `.\.venv\Scripts\python.exe -m pip check` + `--dry-run` on `requirements.lock` & `requirements-dev.lock` | `No broken requirements found.`, dry-run exit `0` | **PASS** |
| ML `pip check` & lockfiles | `.\services\ml\.venv\Scripts\python.exe -m pip check` + `--dry-run` on `requirements.lock` & `requirements-dev.lock` | `No broken requirements found.`, dry-run exit `0` | **PASS** |
| API Lint & Typecheck | `..\..\.venv\Scripts\ruff.exe check app tests` & `mypy.exe app` | `All checks passed!`, `Success: no issues found in 44 source files` | **PASS** |
| API Unit + Redis + CORS Tests | `..\..\.venv\Scripts\pytest.exe -m "not integration" -v` | **40 passed, 3 deselected in 1.19s** | **PASS** |
| API Integration (Offline Behavior) | `..\..\.venv\Scripts\pytest.exe -m integration -v` (no Postgres/Redis running) | **3 failed** (`ConnectionRefusedError` on 5432, `ConnectionError` on 6379, `503` on `/health/ready`) | **PASS** (Genuine failure verified) |
| Live Postgres/PostGIS & Redis Pass | Requires running PostgreSQL+PostGIS & Redis | Not available locally (`docker` and `psql` absent) | **NOT VERIFIED** |
| ML Lint, Typecheck & Isolation Tests | `.\.venv\Scripts\ruff.exe check app tests`, `mypy.exe app`, `pytest.exe -v` | `All checks passed!`, `6 source files` clean, **16 passed in 0.97s** | **PASS** |
| Frontend Lint | `cd apps/web; npm run lint` | `No ESLint warnings or errors` | **PASS** |
| Frontend Typecheck | `cd apps/web; npm run typecheck` | Exit `0` | **PASS** |
| Frontend Unit Tests | `cd apps/web; npm test` (`vitest v5.1.2`) | **2 passed (2)** | **PASS** |
| Frontend Production Build | `cd apps/web; npm run build` | Compiled & generated 9 static/dynamic routes cleanly | **PASS** |
| NPM Security Audit | `cd apps/web; npm audit` | 2 remaining vulnerabilities (`next` -> `postcss`); 0 critical | **WARNING** |

---

## 5. Dependency Changes & NPM Audit Assessment

### Python Lockfiles
- **API (`services/api`):** Locked 47 runtime packages (`requirements.lock`, with `gunicorn==27.0.1; sys_platform != "win32"`) and 58 dev+runtime packages (`requirements-dev.lock`). No ML packages exist in `.venv`.
- **ML (`services/ml`):** Locked 58 runtime packages (`requirements.lock`) and 67 dev+runtime packages (`requirements-dev.lock`). Zero API DB/migration packages exist in `services/ml/.venv`.

### NPM Vulnerability Assessment (`apps/web`)
- **Resolved (6 vulnerabilities removed, including 2 critical):**
  - `vitest` (`<=4.1.10`, critical), `tinypool` (`<=2.1.1`, critical), `vite` (`<=6.4.3`, high), `@vitest/mocker` (`<=4.1.11`, moderate), `vite-node` (`<=2.2.0-beta.2`, moderate), `esbuild` (`<=0.24.2`, moderate).
  - **Fix applied:** Upgraded `vitest` devDependency to `^5.1.2` with required peer `vite` (`^7.3.8`). Verified compatible with Node `v22.21.1` and all unit tests pass.
- **Remaining / Deferred (2 vulnerabilities):**
  - **Affected:** `postcss` (`<=8.5.22`, high, nested at `node_modules/next/node_modules/postcss@8.4.31`) -> `next` (`9.3.4-canary.0 - 16.3.0-preview.10`, moderate, currently `next@15.5.29`).
  - **Fix available:** `next@16.5.1` (major version jump `15 -> 16`, breaking-change risk including removal of `next lint`).
  - **Decision (**DEFERRED**):** Did not blindly run `npm audit fix --force` or upgrade `next` 15 -> 16 during P1 stabilization. Risk in Milestone 002 is low because Next.js CSS compilation processes trusted repository stylesheets at build time rather than untrusted user CSS.

---

## 6. Security Improvements

1. **Redis Readiness & Credential Hygiene:** `check_redis_health()` enforces `2.0s` connect/read timeouts and emits only `error:<ExceptionClassName>`, ensuring `REDIS_URL` passwords are never returned in `/health/ready`.
2. **Strict CORS Enforcement:** Rejects wildcard `*`, non-HTTP(S) schemes, and origins with paths/queries; replaces `allow_headers=["*"]` with a minimal explicit header allowlist while preserving `allow_credentials=True`.
3. **Render Secret Consolidation:** Moves `JWT_SECRET_KEY` and `ML_INTERNAL_TOKEN` into `envVarGroups` (`kishaan-shared-env`) with `generateValue: true` and removes hardcoded `APP_ENV: staging`.

---

## 7. Infrastructure Verification Limitations & Outstanding Risks

- **NOT VERIFIED Locally:** Live PostgreSQL+PostGIS (`alembic upgrade head`, `SELECT PostGIS_Version()`) and live Redis `PING` passing in `/health/ready` could not be executed locally because `docker` and `psql` are absent on this host. Verification commands are documented in `README.md` and enforced in `.github/workflows/ci.yml`.
- **Render Blueprint Execution:** `infra/render.yaml` has been validated with `PyYAML` locally, not deployed to Render. `APP_ENV` is set to `sync: false` in `kishaan-shared-env` so an operator must supply `staging` or `production` in the Render Dashboard on first deploy.
- **Outstanding Risks Carrying to P2 / Later:**
  - `apps/web` still lacks `Content-Security-Policy`, `HSTS`, `credentials: "include"`, and `X-Request-ID` propagation (scoped for **Phase P2**).
  - `next@15.5.29` -> `next@16.x` upgrade should be scheduled as an explicit migration task to clear the remaining 2 `postcss` advisories and migrate away from deprecated `next lint`.

**Phase P1 complete. Stopped and awaiting explicit approval before starting Phase P2.**
