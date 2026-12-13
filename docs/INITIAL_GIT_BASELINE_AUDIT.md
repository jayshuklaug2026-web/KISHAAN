# KISHAAN — Initial Git Baseline & Secret Audit Report

**Document ID:** `KISHAAN-GIT-BASELINE-001`  
**Date:** 2026-12-13  
**Repository:** `C:\dev\KISHAAN`  
**Mode:** Strictly Read-Only Audit (No `git add`, `git commit`, `git push`, remote changes, or source modifications performed)

---

## 1. Executive Summary

- **Repository State:** Git initialized on branch `main` with **0 commits**, **0 tracked files**, and **0 configured remotes**.
- **Candidate Files:** **158** existing project files (becoming **159** with this report `docs/INITIAL_GIT_BASELINE_AUDIT.md`).
- **Secret Scan:** **PASS** — Zero real API keys, private certificates, `.env` files, or production credentials exist in candidate files. All credential-related patterns match intentional dev placeholders, test fixtures, or `.env.example` templates.
- **Required Files Coverage:** **PASS** — Source code, unit/integration tests, all 4 Python lockfiles, `package-lock.json`, `docs/api/openapi.json`, Docker Compose, Render blueprint, CI workflow, architecture docs, P0/P1/P2 reports, Final Audit, Infrastructure Verification, and Closure Plan are all present.
- **`.gitignore` Audit:** **PASS (Remediated)** — All 4 previously flagged gaps (`.env.*` with `!.env.example`, `*.db`/`*.sqlite`/`*.sqlite3`, `pgdata/`, and Redis `dump.rdb`/`appendonly.aof`/`appendonlydir/`) have been added to `.gitignore` and independently verified via `git check-ignore -n -v`.

---

## 2. Task 1 — Repository Inspection

- **Current Branch:** `main`
- **Configured Remotes:** None (`git remote -v` empty)
- **Tracked Files:** None (`git ls-files` empty; zero commits yet)
- **Local Git Config (`git config --local --list`):**
  - `core.repositoryformatversion=0`
  - `core.filemode=false`
  - `core.bare=false`
  - `core.logallrefupdates=true`
  - `core.symlinks=false`
  - `core.ignorecase=true`
- **Author Config:** `user.name = jayshuklaug2026-web`, `user.email = jay.shukla.ug2026@iilm.edu`
- **Line Endings (`.gitattributes`):** LF enforced for text/code/YAML (`* text=auto eol=lf`), CRLF for Windows scripts (`*.ps1`, `*.bat`, `*.cmd`), binary markers for media/PDFs.

---

## 3. Task 2 — Secret & Credential Audit

A read-only scan was executed across all `158` untracked non-ignored files (`git ls-files --others --exclude-standard`) and the repository directory tree:

| Audit Check | Result | Findings (No Secret Values Printed) |
|---|---|---|
| Cloud/API key patterns (`AKIA...`, `AIza...`, `sk-...`, `ghp_...`) | **PASS** | Only match is the literal regex pattern text inside `docs/MILESTONE_002_CLOSURE_PLAN.md:125`. |
| Private keys / certificates (`.pem`, `.key`, `.p12`, `.pfx`, `PRIVATE KEY`) | **PASS** | Zero files or matches found. |
| `.env` files in workspace | **PASS** | Only `.env.example` exists; no `.env` or `.env.local` file exists. |
| `JWT_SECRET_KEY`, `ML_INTERNAL_TOKEN`, DB/Redis URIs | **PASS** | Matches exist only in `.env.example`, `.github/workflows/ci.yml` (ephemeral CI test DB), `infra/docker-compose.dev.yml` (local dev default fallbacks), `infra/render.yaml` (`generateValue: true` / `sync: false` / `fromDatabase`), `config.py` (dev placeholders rejected in `staging`/`production`), `alembic/env.py`, docs, and unit/integration tests. |

---

## 4. Task 3 — `.gitignore` Coverage Audit

Inspected `C:\dev\KISHAAN\.gitignore` (44 lines):

| Category | Current `.gitignore` Coverage | Status | Notes / Recommendation |
|---|---|---|---|
| Python virtual environments | `.venv/`, `venv/` | **PASS** | Actively ignores root `.venv/` and `services/ml/.venv/`. |
| Node modules | `node_modules/` | **PASS** | Actively ignores `apps/web/node_modules/`. |
| `.env` files | `.env`, `.env.local`, `.env.*`, `!.env.example` | **PASS** | Verified `.env.example` stays trackable (`!.env.example`) while `.env.production`, `.env.staging`, and `.env.local` are ignored. |
| SQLite databases | `*.db`, `*.sqlite`, `*.sqlite3`, `*.sqlite3-journal` | **PASS** | Verified `local.db`, `test.sqlite`, `data/app.sqlite3` are ignored. |
| PostgreSQL data | `pgdata/`, `postgres_data/` | **PASS** | Verified `pgdata/PG_VERSION` and `infra/pgdata/base` are ignored. |
| Redis persistence files | `dump.rdb`, `appendonly.aof`, `appendonlydir/` | **PASS** | Verified `dump.rdb`, `appendonly.aof`, and `appendonlydir/appendonly.aof` are ignored. |
| Python cache | `__pycache__/`, `*.py[cod]`, `*$py.class`, `*.egg-info/`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/` | **PASS** | All Python caches and `.egg-info/` folders actively ignored. |
| Next.js build artifacts | `.next/`, `out/`, `*.tsbuildinfo`, `next-env.d.ts`, `coverage/`, `playwright-report/`, `test-results/` | **PASS** | Actively ignores `.next/`, `next-env.d.ts`, `tsconfig.tsbuildinfo`. |
| Temporary logs | `*.log`, `logs/` | **PASS** | Covered. |
| IDE / OS files | `.DS_Store`, `Thumbs.db`, `Desktop.ini`, `.idea/`, `.vscode/*` (`!extensions.json`, `!settings.json`) | **PASS** | Covered. |

---

## 5. Task 4 — Required Project Files Checklist

All 13 required file groups are present in the untracked candidate set:
1. **Source code:** `apps/web/src/**`, `services/api/app/**`, `services/api/alembic/**`, `services/api/scripts/export_openapi.py`, `services/ml/app/**` — **PASS**
2. **Tests:** `apps/web/tests/foundation.test.ts`, `services/api/tests/*.py` (8 files), `services/ml/tests/*.py` (3 files) — **PASS**
3. **Python lockfiles:** `services/api/requirements.lock`, `services/api/requirements-dev.lock`, `services/ml/requirements.lock`, `services/ml/requirements-dev.lock` — **PASS**
4. **NPM lockfile:** `apps/web/package-lock.json` — **PASS**
5. **OpenAPI schema:** `docs/api/openapi.json` — **PASS**
6. **Docker Compose config:** `infra/docker-compose.dev.yml`, `infra/postgres/init-postgis.sql` — **PASS**
7. **Render blueprint:** `infra/render.yaml` — **PASS**
8. **CI workflow:** `.github/workflows/ci.yml` — **PASS**
9. **Architecture docs:** `KISHAAN_ARCHITECTURE_AND_PLANNING.md`, `docs/ARCHITECTURE_REFERENCE.md`, `docs/adr/0001..0004`, `README.md` — **PASS**
10. **P0/P1/P2 remediation reports:** `docs/P0_INDEPENDENT_VERIFICATION_REPORT.md`, `docs/P1_REMEDIATION_REPORT.md`, `docs/P2_REMEDIATION_REPORT.md` — **PASS**
11. **Final independent audit:** `docs/MILESTONE_002_FINAL_INDEPENDENT_AUDIT.md` — **PASS**
12. **Infrastructure verification report:** `docs/MILESTONE_002_INFRASTRUCTURE_VERIFICATION.md` — **PASS**
13. **Closure plan:** `docs/MILESTONE_002_CLOSURE_PLAN.md` — **PASS**

---

## 6. Task 5 — Exact List of Proposed Files & Exclusions

### A. Exact List of Proposed Files to Include (159 Files Total)

#### Root & CI/Infra (11 files)
- `.editorconfig`
- `.env.example`
- `.gitattributes`
- `.github/workflows/ci.yml`
- `.gitignore`
- `.nvmrc`
- `.python-version`
- `KISHAAN_ARCHITECTURE_AND_PLANNING.md`
- `README.md`
- `infra/docker-compose.dev.yml`
- `infra/postgres/init-postgis.sql`
- `infra/render.yaml` *(12 files total across Root/CI/Infra)*

#### Documentation & OpenAPI (`docs/` — 14 files)
- `docs/ARCHITECTURE_REFERENCE.md`
- `docs/INITIAL_GIT_BASELINE_AUDIT.md` *(this report)*
- `docs/MILESTONE_002_CLOSURE_PLAN.md`
- `docs/MILESTONE_002_FINAL_INDEPENDENT_AUDIT.md`
- `docs/MILESTONE_002_INFRASTRUCTURE_VERIFICATION.md`
- `docs/P0_INDEPENDENT_VERIFICATION_REPORT.md`
- `docs/P1_REMEDIATION_REPORT.md`
- `docs/P2_REMEDIATION_REPORT.md`
- `docs/adr/0001-dual-marketplace-modular-monolith.md`
- `docs/adr/0002-python312-node22-runtime-pinning.md`
- `docs/adr/0003-decoupled-ml-and-no-fake-ai-policy.md`
- `docs/adr/0004-deferred-decisions-and-section17-status.md`
- `docs/api/.gitkeep`
- `docs/api/openapi.json`

#### Frontend (`apps/web/` — 28 files)
- `apps/web/eslint.config.mjs`
- `apps/web/next.config.ts`
- `apps/web/package-lock.json`
- `apps/web/package.json`
- `apps/web/postcss.config.mjs`
- `apps/web/src/app/(admin)/admin/page.tsx`
- `apps/web/src/app/(agri)/agri/page.tsx`
- `apps/web/src/app/(commercial)/commercial/page.tsx`
- `apps/web/src/app/(dashboard)/dashboard/page.tsx`
- `apps/web/src/app/(public)/page.tsx`
- `apps/web/src/app/api/health/route.ts`
- `apps/web/src/app/globals.css`
- `apps/web/src/app/layout.tsx`
- `apps/web/src/components/Footer.tsx`
- `apps/web/src/components/MarketplaceCard.tsx`
- `apps/web/src/components/Navbar.tsx`
- `apps/web/src/features/agri/index.ts`
- `apps/web/src/features/commercial/index.ts`
- `apps/web/src/features/leases/index.ts`
- `apps/web/src/lib/api-client.ts`
- `apps/web/src/lib/env.ts`
- `apps/web/src/lib/i18n.ts`
- `apps/web/src/messages/en.json`
- `apps/web/src/messages/hi.json`
- `apps/web/tailwind.config.ts`
- `apps/web/tests/foundation.test.ts`
- `apps/web/tsconfig.json`
- `apps/web/vitest.config.ts`

#### Backend Modular Monolith (`services/api/` — 93 files)
- `services/api/alembic.ini`
- `services/api/alembic/env.py`
- `services/api/alembic/script.py.mako`
- `services/api/alembic/versions/20261213_0001_enable_postgis_baseline.py`
- `services/api/app/__init__.py`
- `services/api/app/api/__init__.py`
- `services/api/app/api/v1/__init__.py`
- `services/api/app/api/v1/health.py`
- `services/api/app/api/v1/router.py`
- `services/api/app/core/__init__.py`
- `services/api/app/core/config.py`
- `services/api/app/core/database.py`
- `services/api/app/core/errors.py`
- `services/api/app/core/logging.py`
- `services/api/app/core/middleware.py`
- `services/api/app/core/redis.py`
- `services/api/app/core/security.py`
- `services/api/app/main.py`
- `services/api/app/modules/__init__.py`
- `services/api/app/modules/_scaffold.py`
- `services/api/app/modules/admin/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5 files)
- `services/api/app/modules/agricultural/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5 files)
- `services/api/app/modules/ai_gateway/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5 files)
- `services/api/app/modules/auth/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5 files)
- `services/api/app/modules/commercial/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5 files)
- `services/api/app/modules/enquiries/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5 files)
- `services/api/app/modules/leases/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5 files)
- `services/api/app/modules/notifications/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5 files)
- `services/api/app/modules/payments/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5 files)
- `services/api/app/modules/properties/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5 files)
- `services/api/app/modules/users/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5 files)
- `services/api/app/modules/verification/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5 files)
- `services/api/app/worker.py`
- `services/api/pyproject.toml`
- `services/api/requirements-dev.lock`
- `services/api/requirements.lock`
- `services/api/scripts/export_openapi.py`
- `services/api/tests/conftest.py`
- `services/api/tests/test_config.py`
- `services/api/tests/test_cors.py`
- `services/api/tests/test_errors.py`
- `services/api/tests/test_health.py`
- `services/api/tests/test_integration_db_redis.py`
- `services/api/tests/test_isolation.py`
- `services/api/tests/test_security_and_logging.py`

#### Isolated AI/ML Service (`services/ml/` — 12 files)
- `services/ml/app/__init__.py`
- `services/ml/app/config.py`
- `services/ml/app/main.py`
- `services/ml/app/models/__init__.py`
- `services/ml/app/nlp/__init__.py`
- `services/ml/app/pipelines/__init__.py`
- `services/ml/pyproject.toml`
- `services/ml/requirements-dev.lock`
- `services/ml/requirements.lock`
- `services/ml/tests/test_ml_config.py`
- `services/ml/tests/test_ml_isolation.py`
- `services/ml/tests/test_ml_service.py`

---

### B. Exact List of Excluded / Ignored Directories & Artifacts

Verified excluded by `.gitignore` (`git ls-files --others --ignored --exclude-standard --directory`):
- `.venv/`
- `services/ml/.venv/`
- `apps/web/node_modules/`
- `apps/web/.next/`
- `apps/web/next-env.d.ts`
- `apps/web/tsconfig.tsbuildinfo`
- `services/api/.mypy_cache/`, `services/api/.pytest_cache/`, `services/api/.ruff_cache/`, `services/api/kishaan_api.egg-info/`
- `services/ml/.mypy_cache/`, `services/ml/.pytest_cache/`, `services/ml/.ruff_cache/`, `services/ml/kishaan_ml.egg-info/`
- All `__pycache__/` directories across `services/api/` and `services/ml/` (59 directories observed).
- Docker named volumes (`infra_kishaan_pgdata`, `infra_kishaan_redisdata`) reside inside Docker Engine storage outside the repo directory.

---

## 7. Recommended Initial Commit Plan (For User Approval)

1. **`.gitignore` Remediation Applied:** Added `.env.*` (with `!.env.example`), `*.db`, `*.sqlite`, `*.sqlite3`, `*.sqlite3-journal`, `pgdata/`, `postgres_data/`, `dump.rdb`, `appendonly.aof`, and `appendonlydir/` to `.gitignore`.
2. **Staging Strategy (Manual Review First):**
   ```powershell
   git add --dry-run .
   git add .
   git status --short
   ```
   Verify the staged count matches the expected `159` files and contains zero `.venv/`, `node_modules/`, `.next/`, or `.env` files.
3. **Proposed Initial Commit Message:**
   ```text
   chore(foundation): establish KISHAAN Milestone 002 monorepo baseline
   ```
4. **Remaining Risks:**
   - **No remote configured yet:** After committing locally, configure `origin` and push `main` to trigger `.github/workflows/ci.yml` on GitHub Actions, then enable branch protection on `main`.

---

## 8. Post-Remediation Verification Evidence (`.gitignore` Update)

- **Command:** `git check-ignore -n -v .env.example .env.production .env.staging .env.local local.db test.sqlite data/app.sqlite3 pgdata/PG_VERSION infra/pgdata/base dump.rdb appendonly.aof appendonlydir/appendonly.aof .venv/ services/ml/.venv/ apps/web/node_modules/ apps/web/.next/ services/api/requirements.lock services/api/requirements-dev.lock services/ml/requirements.lock services/ml/requirements-dev.lock apps/web/package-lock.json docs/api/openapi.json infra/postgres/init-postgis.sql`
- **Observed Results (`exit 0`):**
  - `.env.example` -> `.gitignore:31:!.env.example` (trackable)
  - `.env.production`, `.env.staging`, `.env.local` -> `.gitignore:30:.env.*` (ignored)
  - `local.db`, `test.sqlite`, `data/app.sqlite3` -> `.gitignore:34-36` (ignored)
  - `pgdata/PG_VERSION`, `infra/pgdata/base` -> `.gitignore:38:pgdata/` (ignored)
  - `dump.rdb`, `appendonly.aof`, `appendonlydir/appendonly.aof` -> `.gitignore:40-42` (ignored)
  - `.venv/`, `services/ml/.venv/`, `apps/web/node_modules/`, `apps/web/.next/` -> ignored
  - All 4 Python lockfiles, `apps/web/package-lock.json`, `docs/api/openapi.json`, and `infra/postgres/init-postgis.sql` -> `::` (not ignored / trackable)
- **Candidate Count & Secret Scan:** `(git ls-files --others --exclude-standard).Count` = `159`; `git status --short` shows 0 staged files; fresh `Select-String` secret scan found zero real secrets.

---

**`.gitignore` remediation and baseline verification complete. Stopped with zero Git staging/commits and awaiting explicit approval.**
