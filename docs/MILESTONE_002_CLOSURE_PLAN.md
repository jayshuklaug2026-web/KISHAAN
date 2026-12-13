# KISHAAN — Milestone 002 Closure Plan

**Document ID:** `KISHAAN-PLAN-M002-CLOSURE`  
**Date:** 2026-12-13  
**Repository:** `C:\dev\KISHAAN`  
**Baseline Status:** **CONDITIONAL PASS** (per `docs/MILESTONE_002_FINAL_INDEPENDENT_AUDIT.md`)  
**Mode:** Read-Only Planning Document (No code, dependencies, Docker, or Git state modified)

---

## 1. Executive Summary

Milestone 002 achieved a **CONDITIONAL PASS** in the Final Independent Audit: all code-level architecture, Python `3.12.10` environment isolation, deterministic lockfiles, security controls, OpenAPI drift checks, and unit/build checks passed, while **live infrastructure integrations** (Docker, PostgreSQL, PostGIS, Redis, and GitHub Actions CI execution) remain **NOT VERIFIED** because Docker and local database services are absent on `C:\dev\KISHAAN`.

This closure plan provides a concrete, prioritized path to close every remaining warning, environmental limitation, and Git/CI prerequisite before **Milestone 003** begins—clearly distinguishing **environmental/operational prerequisites** from **deferred code/dependency upgrades** (there are **zero** code-level test failures).

---

## 2. Remaining Issues & Environmental Limitations Inventory

| ID | Category | Finding from Audit & Pre-Plan Inspection | Failure vs. Environment Limitation |
|---|---|---|---|
| `M2-01` | Live DB / PostGIS / Redis | `docker`, `psql`, and `redis-cli` absent on workstation; `pytest -m integration` failed with `ConnectionRefusedError` / `503`. | **Environmental Limitation** (no running local services). |
| `M2-02` | Git & Remote CI | `main` branch has 0 commits and no remote configured; `.github/workflows/ci.yml` has not run on GitHub Actions yet. | **Operational Prerequisite** (awaiting commit/push approval). |
| `M2-03` | Security (CSP) | `apps/web/next.config.ts` includes `'unsafe-inline'` in `script-src` and `style-src`. | **Architectural Trade-off** (required by static App Router hydration). |
| `M2-04` | NPM Advisories | `next@15.5.29` pins `postcss@8.4.31` (1 high, 1 moderate advisory). | **Upstream Constraint** (`15.5.29` is final `15.x` release). |
| `M2-05` | SQLAlchemy UoW | `get_db_session()` relies on `AsyncSession.__aexit__` rollback rather than explicit `try/except/rollback` UoW helper. | **Deferred Enhancement** (Milestone 003 prerequisite when writes begin). |
| `M2-06` | JWT Asymmetric Signing | `services/api` currently uses `HS256` without `kid` rotation; `next.config.ts` omits `object-src 'none'`. | **Hardening Backlog** (pre-launch / Milestone 003+ auth). |
| `M2-07` | Stakeholder Decisions | Section 17 decisions (Object storage S3 vs R2, MVP target states, SMS/DLT provider) unresolved in `ADR-0004`. | **External Stakeholder Dependency** for Milestone 003. |

---

## 3. Security Remediation Recommendations (Task 1 — CSP `'unsafe-inline'`)

### Direct Inspection Findings (`apps/web/.next/server/app/*.html`)
Inspection of the compiled Next.js `15.5.29` production build confirmed that **every prerendered page emits inline `<script>` tags** (React Server Component flight/hydration chunks) and `_not-found.html` emits an inline `<style>` tag:
- `index.html`: `10` inline `<script>` tags, `0` `<style>` tags
- `admin.html`, `agri.html`, `commercial.html`: `9` inline `<script>` tags each
- `dashboard.html`: `7` inline `<script>` tags
- `_not-found.html`: `6` inline `<script>` tags, `1` inline `<style>` tag

### Root Cause & Breakage Risk
1. **Why `'unsafe-inline'` is currently required:** `apps/web/next.config.ts` emits static HTTP headers at server startup. Static prerendered Next.js pages cannot embed per-request cryptographic nonces into inline hydration `<script>` elements.
2. **What breaks if `'unsafe-inline'` is removed naively:** Browsers will block all 6–10 Next.js hydration `<script>` payloads per route, breaking React hydration, client-side routing (`<Link>`), interactive forms, and error-boundary styling.
3. **Is nonce-based CSP practical?** Yes, via Next.js `src/middleware.ts` generating a CSPRNG `nonce` per request and forwarding `x-nonce`—**however**, it forces every covered route into **dynamic SSR per request** (disabling static CDN caching and increasing Render `kishaan-web` CPU/latency), and MapLibre GL / UI libraries in Milestone 004 may still require `style-src 'unsafe-inline'` or `worker-src blob:`.

### Recommended Safe Solution (Two-Stage)
- **Stage 1 (Immediate — Milestone 002/003 Baseline):** Keep `'unsafe-inline'` in `apps/web/next.config.ts` (preserving `'unsafe-eval'` stripped in production), add `object-src 'none'` to block plugin/Flash/PDF script execution, and enforce an ESLint ban on `dangerouslySetInnerHTML` and `eval()`.
- **Stage 2 (Milestone 003+ Auth Routes):** Introduce Next.js `src/middleware.ts` nonce-based `script-src 'self' 'nonce-<random>' 'strict-dynamic'` on dynamic authenticated route groups (`/dashboard/*`, `/admin/*`), while keeping public SEO/landing pages fast and static (or enabling nonces globally once SSR load is benchmarked on Render).

---

## 4. NPM Vulnerability Remediation Recommendations (Task 2)

### Verified Advisory Analysis (`apps/web`)
Direct registry inspection verified:
- `npm view "next@>=15.5.29 <16.0.0" version` -> **`15.5.29`** (latest and final `15.x` release; no patched `15.x` version exists).
- `npm view next@15.5.29 dependencies.postcss` -> **`8.4.31`** (bundled privately at `node_modules/next/node_modules/postcss@8.4.31`, while top-level `postcss` is already `8.5.35`).

| Package | Severity | Dependency Chain | Advisories | Fix Available | Safe Non-Breaking Upgrade? |
|---|---|---|---|---|---|
| `postcss` (`<=8.5.22`) | **High** | `next@15.5.29 -> postcss@8.4.31` | `GHSA-6g55-p6wh-862q` (arbitrary file read via `sourceMappingURL`), `GHSA-fxqj-rqcc-2cmp`, `GHSA-r28c-9q8g-f849` | `next@16.5.1` (`npm audit fix --force`) | **No** (no patched `15.x` exists; `overrides` risks breaking Next.js internal CSS pipeline). |
| `next` (`9.3.4-canary.0 – 16.3.0-preview.10`) | **Moderate** | Direct (`next@15.5.29`) via `postcss` | `GHSA-qx2v-qp2m-jg93` (XSS via unescaped `</style>` in CSS stringify) + transitive `postcss` | `next@16.5.1` | **No** (`15 -> 16` is a major breaking upgrade; removes `next lint`). |

### Exploitability & Recommended Action
- **Runtime Exploitability in KISHAAN:** Low / non-exploitable in Milestone 002 because Next.js runs `postcss` at build time on trusted local stylesheets, not on untrusted user-supplied CSS at runtime.
- **Recommendation (**ACCEPTABLE DEFERRED** for Milestone 002):** Do **not** run `npm audit fix --force` or force-override `next`'s internal `postcss`. Schedule a dedicated **Next.js 16 Migration** task (upgrading `next@^16.5.1`, `eslint-config-next@^16.x`, and migrating `next lint` to ESLint CLI via `@next/codemod`) prior to Milestone 004 / public beta.

---

## 5. Live Infrastructure Verification Plan (Task 3)

### Prerequisites (Choose Option A or Option B)
- **Option A (Local Workstation):** Install **Docker Desktop for Windows** (WSL2 backend) so `docker compose` can boot `postgis/postgis:16-3.4` and `redis:7-alpine`.
- **Option B (GitHub Actions CI):** Push the initial commit on `main` to a GitHub repository so `.github/workflows/ci.yml` (`api-ci`) executes against official `postgis/postgis:16-3.4` and `redis:7-alpine` service containers.

### Reproducible Local Verification Sequence (Windows PowerShell 5.1)
```powershell
# 1. Create local .env from template (never commit .env)
Copy-Item .env.example .env

# 2. Boot PostgreSQL+PostGIS and Redis containers
docker compose --env-file .env -f infra/docker-compose.dev.yml up -d
docker compose -f infra/docker-compose.dev.yml ps

# 3. Verify PostGIS extension and Redis PING directly inside containers
docker exec kishaan-postgres psql -U kishaan -d kishaan -c "SELECT PostGIS_Version();"
docker exec kishaan-redis redis-cli ping

# 4. Run Alembic baseline migration against live PostgreSQL+PostGIS
cd C:\dev\KISHAAN\services\api
$env:DATABASE_URL="postgresql+asyncpg://kishaan:kishaan_dev_password@localhost:5432/kishaan"
$env:REDIS_URL="redis://localhost:6379/0"
..\..\.venv\Scripts\alembic.exe upgrade head

# 5. Run live PostgreSQL + PostGIS + Redis integration tests (must PASS, 0 mocked)
..\..\.venv\Scripts\pytest.exe -m integration -v

# 6. Optional live HTTP probe check
Start-Process -NoNewWindow ..\..\.venv\Scripts\uvicorn.exe -ArgumentList "app.main:app --port 8000"
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

**Expected Verification Evidence:**
- `alembic upgrade head` exits `0` and applies `20261213_0001`.
- `pytest -m integration -v` reports **3 passed** (`test_postgres_postgis_connectivity_and_alembic_baseline`, `test_redis_connectivity_independently`, `test_readiness_endpoint_against_live_postgres_and_redis`).
- `GET /health/ready` returns HTTP `200` with `status: "ready"`, `checks.database` starting with `postgresql+postgis:`, and `checks.redis == "redis:ok"`.

---

## 6. Safe Initial Git Baseline Plan (Task 4)

### Current Verified State
- **Branch:** `main` (0 commits, no remote).
- **Author Config:** `user.name = jayshuklaug2026-web`, `user.email = jay.shukla.ug2026@iilm.edu`.
- **Untracked Files Ready to Stage (`git ls-files --others --exclude-standard`):** All source, config, lockfiles (`services/api/requirements*.lock`, `services/ml/requirements*.lock`, `apps/web/package-lock.json`), `docs/api/openapi.json`, CI, infra, ADRs, and reports.
- **Confirmed Excluded by `.gitignore`:** `.venv/`, `services/ml/.venv/`, `apps/web/node_modules/`, `apps/web/.next/`, `apps/web/next-env.d.ts`, `*.tsbuildinfo`, `.env`, `*.db`/`*.sqlite`, `__pycache__/`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`.

### Pre-Commit Verification & Initial Commit Sequence (Run Only After Explicit Approval)
```powershell
# 1. Verify no excluded directories or .env/.db files are staged
git add --dry-run .

# 2. Scan staged candidate files for accidental real secrets before committing
Select-String -Path (git ls-files --others --exclude-standard) -Pattern "AKIA[0-9A-Z]{16}|BEGIN RSA PRIVATE KEY|ghp_[A-Za-z0-9]{36}"

# 3. Stage and verify exact staged list
git add .
git status --short

# 4. Create signed/clean initial commit
git commit -m "chore(foundation): initialize KISHAAN Milestone 002 monorepo"

# 5. Configure remote and push main (when GitHub repo URL is provided)
git remote add origin <GITHUB_REPO_URL>
git push -u origin main
```
- **GitHub Branch Protection (Post-Push):** Protect `main` requiring PR reviews and passing `api-ci`, `ml-ci`, and `web-ci` status checks before merging.

---

## 7. Prioritized Final Action Plan (Task 5)

| ID | Issue | Priority | Proposed Solution | Risk | Verification |
|---|---|---|---|---|---|
| `M2-02` | Initial Git commit & remote CI bootstrap | **BLOCKER** | Review staged file list, scan for secrets, commit Milestone 002 on `main`, add GitHub remote, push to trigger `.github/workflows/ci.yml`. | Low (must verify `.env` & `.venv` remain excluded via `git add --dry-run .`). | `git status`, GitHub Actions `api-ci`, `ml-ci`, `web-ci` all green. |
| `M2-01` | Live PostgreSQL, PostGIS, Redis & Docker unverified | **BLOCKER** (Environmental) | Verify via GitHub Actions `api-ci` PostGIS+Redis containers and/or install Docker Desktop locally and run `docker compose` + `alembic upgrade head` + `pytest -m integration`. | Medium if skipped (PostGIS SQL/migrations could fail later in Milestone 003). | `pytest -m integration -v` (**3 passed**), `alembic upgrade head` exit `0`, `/health/ready` `200`. |
| `M2-07` | Stakeholder sign-off on Milestone 003 Section 17 items | **EXTERNAL DEPENDENCY** | Obtain human sign-off on Object Storage (AWS S3 `ap-south-1` vs R2), 2–3 initial MVP Indian states, and SMS/OTP DLT provider. | Blocks Milestone 003 storage, `land_measurements` seed, and OTP delivery. | Recorded decision update in `docs/adr/`. |
| `M2-05` | Explicit SQLAlchemy UoW / rollback wrapper | **HIGH** | Implement explicit `try / yield / except: rollback` context or Unit-of-Work helper in `database.py` at the start of Milestone 003. | Low (prevents partial-session leaks once write endpoints are added). | Unit/integration transaction rollback test in `pytest`. |
| `M2-03` | Next.js CSP `'unsafe-inline'` + missing `object-src 'none'` | **MEDIUM** | Add `object-src 'none'` immediately in Milestone 003; implement `src/middleware.ts` per-request nonce CSP on authenticated routes (`/dashboard`, `/admin`). | Medium if misconfigured (can block Next.js hydration or MapLibre GL workers). | Browser console zero CSP errors + `playwright` smoke check + response header test. |
| `M2-04` | Remaining 2 `postcss` advisories in `next@15.5.29` | **ACCEPTABLE DEFERRED** | Keep `next@15.5.29` for Milestone 002/003; schedule dedicated Next.js 16 migration (`next@^16.5.1` + ESLint CLI migration) before Milestone 004/beta. | Low at runtime (build-time CSS only); Next 16 upgrade carries breaking changes. | `npm audit` = 0 vulnerabilities, `npm run lint`, `npm test`, `npm run build` pass post-migration. |
| `M2-06` | `HS256` JWT signing & shared `app` package name | **ACCEPTABLE DEFERRED** | Add `kid`/RS256 support in Milestone 003 auth implementation; keep strict separate `.venv` / `services/ml/.venv` isolation (or namespace packages later if needed). | Low while separate venvs and CI isolation tests remain enforced. | `test_isolation.py`, `test_ml_isolation.py`, JWT key-rotation tests. |

---

## 8. Recommended Execution Sequence & Estimated Complexity

1. **Step 1 — Git Baseline & CI Verification** *(Complexity: Low — ~15 mins)*: Approve and run initial commit + push to GitHub so `api-ci`, `ml-ci`, and `web-ci` verify live PostGIS 3.4, Redis 7, Alembic baseline, OpenAPI drift, and Next.js build in clean Linux containers.
2. **Step 2 — Local Docker Dev Stack (Optional for Local DB Dev)** *(Complexity: Low — ~20 mins)*: Install Docker Desktop on Windows and run `infra/docker-compose.dev.yml` + `alembic upgrade head` + `pytest -m integration`.
3. **Step 3 — Section 17 Stakeholder Sign-Off** *(Complexity: Non-technical / Decision Gate)*: Confirm S3/R2, 2–3 MVP states, and SMS/OTP vendor.
4. **Step 4 — Pre-Milestone 003 Quick Hardening** *(Complexity: Low — ~30 mins)*: Add `object-src 'none'` to `next.config.ts` and explicit rollback/UoW session handling in `database.py` as the opening task of Milestone 003.
5. **Step 5 — Dedicated Next.js 16 + Nonce CSP Upgrade** *(Complexity: Medium — ~2–4 hours)*: Execute in its own isolated PR between Milestones 003 and 004.

---

## 9. Acceptance Criteria to Upgrade Milestone 002 from `CONDITIONAL PASS` to Unconditional `PASS`

Milestone 002 is unconditionally closed when **all** of the following are observed:
1. Initial commit created on `main` with zero `.env`, `.venv`, `node_modules`, or `.db` artifacts committed.
2. `.github/workflows/ci.yml` (`api-ci`, `ml-ci`, `web-ci`) passes completely on GitHub Actions, including:
   - `alembic upgrade head` against live `postgis/postgis:16-3.4`
   - `pytest -m integration -v` (**3/3 passed** against live PostGIS and Redis)
   - `python scripts/export_openapi.py --check` (exit `0`)
3. Stakeholder sign-off recorded for Milestone 003 external dependencies (`M2-07`), and `M2-03` / `M2-04` explicitly accepted as tracked backlog items.

---

**Closure plan complete. Stopped and awaiting your explicit approval before executing any Git commit, push, or Milestone 003 work.**
