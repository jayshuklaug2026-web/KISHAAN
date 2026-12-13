# KISHAAN — Initial Commit Manifest

**Repository:** `C:\dev\KISHAAN`  
**Branch:** `main`  
**Date:** 2026-12-13  
**Status:** Pre-Commit Manifest (No files staged, committed, or pushed)

---

## 1. Summary & Candidate Count

- **Pre-Manifest Candidate Files:** `159`
- **Total Candidate Files (including `INITIAL_COMMIT_MANIFEST.md`):** `160`
- **Currently Staged / Tracked Files:** `0` (`git ls-files` empty)
- **Configured Remotes:** `0` (`git remote -v` empty)

### Explicit Confirmations
- **All Four Python Dependency Lockfiles Included:**
  - `services/api/requirements.lock`
  - `services/api/requirements-dev.lock`
  - `services/ml/requirements.lock`
  - `services/ml/requirements-dev.lock`
  - *(Plus `apps/web/package-lock.json`)*
- **Environment Template Included:** `.env.example` is un-ignored (`!.env.example`) and included.
- **Sensitive & Generated Artifacts Excluded:** Verified no real `.env` files, local SQLite/DB files, PostgreSQL/Redis data directories, virtual environments, build caches, or secrets are included in candidate files.

---

## 2. Candidate Files Grouped by Category (160 Files)

### A. Source Code & Tests (`118` files)

#### Frontend Application & Tests (`apps/web/` — `20` files)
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
- `apps/web/tests/foundation.test.ts`

*(Note: 20 source/test files above + 8 frontend config/lockfiles in Section B = 28 files in `apps/web/`.)*

#### Backend Modular Monolith, Migrations, Scripts & Tests (`services/api/` — `89` files)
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
- `services/api/app/modules/admin/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5)
- `services/api/app/modules/agricultural/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5)
- `services/api/app/modules/ai_gateway/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5)
- `services/api/app/modules/auth/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5)
- `services/api/app/modules/commercial/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5)
- `services/api/app/modules/enquiries/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5)
- `services/api/app/modules/leases/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5)
- `services/api/app/modules/notifications/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5)
- `services/api/app/modules/payments/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5)
- `services/api/app/modules/properties/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5)
- `services/api/app/modules/users/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5)
- `services/api/app/modules/verification/{__init__.py, router.py, application/__init__.py, domain/__init__.py, infrastructure/__init__.py}` (5)
- `services/api/app/worker.py`
- `services/api/scripts/export_openapi.py`
- `services/api/tests/conftest.py`
- `services/api/tests/test_config.py`
- `services/api/tests/test_cors.py`
- `services/api/tests/test_errors.py`
- `services/api/tests/test_health.py`
- `services/api/tests/test_integration_db_redis.py`
- `services/api/tests/test_isolation.py`
- `services/api/tests/test_security_and_logging.py`

#### Isolated AI/ML Service & Tests (`services/ml/` — `9` files)
- `services/ml/app/__init__.py`
- `services/ml/app/config.py`
- `services/ml/app/main.py`
- `services/ml/app/models/__init__.py`
- `services/ml/app/nlp/__init__.py`
- `services/ml/app/pipelines/__init__.py`
- `services/ml/tests/test_ml_config.py`
- `services/ml/tests/test_ml_isolation.py`
- `services/ml/tests/test_ml_service.py`

*(Subtotal Source & Tests: `20 + 89 + 9 = 118` files.)*

---

### B. Configuration, Infrastructure & Dependency Lockfiles (`25` files)

#### Root Repo Config (`7` files)
- `.editorconfig`
- `.env.example`
- `.gitattributes`
- `.gitignore`
- `.nvmrc`
- `.python-version`
- `.github/workflows/ci.yml`

#### Infrastructure (`3` files)
- `infra/docker-compose.dev.yml`
- `infra/postgres/init-postgis.sql`
- `infra/render.yaml`

#### Frontend Config & Lockfile (`8` files)
- `apps/web/eslint.config.mjs`
- `apps/web/next.config.ts`
- `apps/web/package-lock.json`
- `apps/web/package.json`
- `apps/web/postcss.config.mjs`
- `apps/web/tailwind.config.ts`
- `apps/web/tsconfig.json`
- `apps/web/vitest.config.ts`

#### Backend & ML Config & Lockfiles (`7` files)
- `services/api/alembic.ini`
- `services/api/pyproject.toml`
- `services/api/requirements-dev.lock`
- `services/api/requirements.lock`
- `services/ml/pyproject.toml`
- `services/ml/requirements-dev.lock`
- `services/ml/requirements.lock`

*(Subtotal Configuration, Infrastructure & Lockfiles: `7 + 3 + 8 + 7 = 25` files.)*

---

### C. Documentation, Architecture, OpenAPI & Audit Reports (`17` files)
- `KISHAAN_ARCHITECTURE_AND_PLANNING.md`
- `README.md`
- `INITIAL_COMMIT_MANIFEST.md` *(this manifest)*
- `docs/ARCHITECTURE_REFERENCE.md`
- `docs/INITIAL_GIT_BASELINE_AUDIT.md`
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

*(Check total: `118 + 25 + 17 = 160` files.)*

---

## 3. Excluded Files & Directories (Reasons)

| Excluded Path / Pattern | Reason |
|---|---|
| `.venv/`, `services/ml/.venv/` | Local Python 3.12 virtual environments (machine-specific binaries/packages; reproducible via `requirements*.lock`). |
| `apps/web/node_modules/` | Installed npm packages (reproducible via `apps/web/package-lock.json`). |
| `apps/web/.next/`, `apps/web/next-env.d.ts`, `apps/web/tsconfig.tsbuildinfo` | Generated Next.js build outputs and TypeScript incremental caches. |
| `services/api/.mypy_cache/`, `.pytest_cache/`, `.ruff_cache/`, `kishaan_api.egg-info/`, `__pycache__/` | Generated Python linter/test/package metadata caches. |
| `services/ml/.mypy_cache/`, `.pytest_cache/`, `.ruff_cache/`, `kishaan_ml.egg-info/`, `__pycache__/` | Generated ML service caches and editable egg metadata. |
| `.env`, `.env.local`, `.env.*` (except `!.env.example`) | Environment secrets protected by `.gitignore` (none currently exist in repo). |
| `*.db`, `*.sqlite`, `*.sqlite3`, `pgdata/`, `dump.rdb`, `appendonly.aof`, `appendonlydir/` | Local database and Redis persistence artifacts protected by `.gitignore` (Docker Compose uses external named volumes `infra_kishaan_pgdata` and `infra_kishaan_redisdata`). |

---

## 4. Unresolved Concerns (Pre-Commit / Pre-Push)

1. **No Remote Configured Yet:** `git remote -v` is empty. After user-approved staging and `git commit`, configure `origin` and push `main` to trigger `.github/workflows/ci.yml`.
2. **Audit Reports Included Intentionally:** All Milestone 002 verification/audit reports (`docs/P0..P2`, `MILESTONE_002_*`, `INITIAL_GIT_BASELINE_AUDIT.md`, and `INITIAL_COMMIT_MANIFEST.md`) are included in the commit manifest as requested project artifacts.
3. **Zero Blocking Hygiene Concerns:** Secret scan and `.gitignore` verification both pass with zero unintended files in the 160-file manifest.
