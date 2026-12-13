# KISHAAN

**Tagline:** *Green India, Clean India.*  
**Product:** India's AI-Powered Land Intelligence & Utilisation Marketplace.

KISHAAN unifies two specialized land marketplaces—**Agricultural Land** and **Commercial & Industrial Land**—on a shared geospatial, verification, enquiry, lease, and AI/ML intelligence core.

Primary architecture reference: [`KISHAAN_ARCHITECTURE_AND_PLANNING.md`](./KISHAAN_ARCHITECTURE_AND_PLANNING.md) (reconciled in [`docs/ARCHITECTURE_REFERENCE.md`](./docs/ARCHITECTURE_REFERENCE.md)).

---

## Monorepo Layout

```text
KISHAAN/
├── .github/workflows/       # CI/CD pipelines (API, ML, Web)
├── docs/
│   ├── ARCHITECTURE_REFERENCE.md
│   ├── adr/                 # Architecture Decision Records
│   └── api/                 # OpenAPI contract exports (openapi.json)
├── apps/
│   └── web/                 # Next.js (App Router) + React + TypeScript + Tailwind CSS
├── services/
│   ├── api/                 # Python 3.12 + FastAPI Modular Monolith + SQLAlchemy 2 + Alembic
│   └── ml/                  # Isolated Python 3.12 AI/ML & Multilingual NLP Service
├── infra/
│   ├── docker-compose.dev.yml
│   ├── postgres/            # Local PostGIS bootstrap SQL
│   └── render.yaml          # Render Blueprint (Web, API, Postgres, Key Value; Worker/ML deferred)
└── KISHAAN_ARCHITECTURE_AND_PLANNING.md
```

---

## Verified Local Runtime Requirements

- **Python:** `3.12.10` (invoke explicitly via `py -3.12` on Windows)
- **Node.js:** `v22.x` (`v22.21.1` verified)
- **Git:** `2.56+`
- **Database (for full integration/migrations):** PostgreSQL 15/16+ with PostGIS & Redis (see `infra/docker-compose.dev.yml` or a cloud PostgreSQL + PostGIS instance)

> **Important Windows Python Rule:** Always use `py -3.12` rather than the global `python` alias when creating virtual environments or invoking Python outside an activated `.venv`.

---

## Quick Start (Local Development)

### 1. Environment Configuration
```powershell
Copy-Item .env.example .env
```

### 2. Python 3.12 Virtual Environment & Backend API (`services/api`)
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r services/api/requirements-dev.lock --no-deps
pip install --no-deps -e services/api
```

Run backend checks, OpenAPI drift verification, and tests (inside root `.venv`):
```powershell
cd services/api
ruff check app tests
mypy app
python scripts/export_openapi.py --check
pytest -m "not integration" -v
uvicorn app.main:app --reload --port 8000
```

Regenerate `docs/api/openapi.json` after intentional API schema changes:
```powershell
cd services/api
python scripts/export_openapi.py
```

Run integration tests (requires running PostgreSQL + PostGIS and Redis, e.g., via Docker):
```powershell
cd services/api
$env:DATABASE_URL="postgresql+asyncpg://kishaan:kishaan_dev_password@localhost:5432/kishaan"
$env:REDIS_URL="redis://localhost:6379/0"
alembic upgrade head
pytest -m integration -v
```

### 3. Isolated AI/ML Service (`services/ml`)
> **Isolation Rule (ADR-0003):** `services/ml` MUST use its own dedicated Python 3.12 virtual environment (`services/ml\.venv`). **Never** install `services/ml` into the root API `.venv` (doing so violates dependency isolation and collides on the `app` package name).

From the repository root (`C:\dev\KISHAAN`) in a fresh PowerShell session (with root `.venv` deactivated):
```powershell
py -3.12 -m venv services\ml\.venv
.\services\ml\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r services\ml\requirements-dev.lock --no-deps
pip install --no-deps -e services\ml
cd services\ml
ruff check app tests
mypy app
pytest -v
uvicorn app.main:app --reload --port 8001
```

### 4. Next.js Frontend (`apps/web`)
```powershell
cd apps/web
npm install
npm run lint
npm run typecheck
npm test
npm run dev
```

### 5. Local PostgreSQL + PostGIS & Redis (via Docker)
Reads `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_PORT`, and `REDIS_PORT` from root `.env` (or uses safe local dev defaults):
```powershell
docker compose --env-file .env -f infra/docker-compose.dev.yml up -d
```

---

## Render Deployment Architecture

`infra/render.yaml` defines the Milestone 002 topology:
- `kishaan-web` — Next.js public web server
- `kishaan-api` — FastAPI Modular Monolith (with Alembic `preDeployCommand`)
- `kishaan-db` — Managed PostgreSQL (with PostGIS enabled)
- `kishaan-redis` — Managed Key Value (`type: keyvalue`)
- `kishaan-shared-env` — Shared Render `envVarGroups` (`APP_ENV`, `LOG_LEVEL`, `JWT_SECRET_KEY`, `ML_INTERNAL_TOKEN`)
- `kishaan-worker` & `kishaan-ml` — Deferred in commented blueprint blocks until Phases 4/5 and Milestone 006.
