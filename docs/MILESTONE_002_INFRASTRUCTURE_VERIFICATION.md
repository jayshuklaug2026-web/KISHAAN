# KISHAAN — Milestone 002 Live Infrastructure Verification Report

**Document ID:** `KISHAAN-INFRA-M002-001`  
**Date:** 2026-12-13  
**Workspace:** `C:\dev\KISHAAN`  
**Scope:** Milestone 002 Live PostgreSQL, PostGIS, Redis, Alembic, FastAPI Health & Integration Test Verification  

---

## 1. Executive Summary

All Milestone 002 live infrastructure integrations previously marked **NOT VERIFIED** in `docs/MILESTONE_002_FINAL_INDEPENDENT_AUDIT.md` have now been executed and verified against live Docker containers (`postgis/postgis:16-3.4` and `redis:7-alpine`):

- **Docker Compose Stack:** `PASS` (`kishaan-postgres` and `kishaan-redis` running and `healthy`)
- **PostgreSQL 16.4 & PostGIS 3.4.3 (`pgcrypto 1.3`):** `PASS`
- **Redis 7 (`PING -> PONG`):** `PASS`
- **Alembic Migration (`20261213_0001`):** `PASS`
- **Live FastAPI `/health/live` & `/health/ready` (`uvicorn`):** `PASS`
- **Integration Tests (`pytest -m integration -v`):** `PASS` (**3 passed**)
- **Full Backend Suite (`pytest -v`, Unit + Integration):** `PASS` (**45 passed**)

---

## 2. Docker Status & Configuration Validation

- **Docker Engine:** `Client=29.10.1`, `Server=29.10.1` (`OS=linux/amd64`)
- **Docker Compose:** `docker compose -f infra/docker-compose.dev.yml config --quiet` exited `0`.
- **Pre-Flight Checks:**
  - Ports `5432`, `6379`, and `8000` had zero existing bindings/conflicts (`Get-NetTCPConnection` returned empty).
  - Compose started cleanly with `--env-file .env.example` (no `.env` file created or secrets exposed).
  - Persistent named volumes `infra_kishaan_pgdata` and `infra_kishaan_redisdata` were created and preserved intact.

---

## 3. Resource Assessment (`1.917 GiB` Docker Memory)

- **Host Docker Resources (`docker info`):** `CPUs=8`, `MemTotal=2058289152` bytes (~`1.917 GiB`).
- **Observed Live Container Utilization (`docker stats --no-stream`):**
  - `kishaan-postgres` (`postgis/postgis:16-3.4`): `32.4 MiB / 1.917 GiB` (`1.65%`), `10.66%` CPU, `6` PIDs
  - `kishaan-redis` (`redis:7-alpine`): `9.559 MiB / 1.917 GiB` (`0.49%`), `1.07%` CPU, `6` PIDs
  - **Combined Usage:** `~42 MiB` (`2.14%` of available Docker memory).
- **Assessment (`PASS`):** `1.917 GiB` is ample for Milestone 002 PostgreSQL+PostGIS and Redis dev/test workloads. For later milestones involving large PostGIS spatial datasets or containerized ML inference (`services/ml`), increasing Docker Desktop memory limit to `4–8 GiB` is recommended.

---

## 4. Container Status

```text
NAME               IMAGE                    COMMAND                  SERVICE    STATUS                   PORTS
kishaan-postgres   postgis/postgis:16-3.4   "docker-entrypoint.s…"   postgres   Up 2 minutes (healthy)   0.0.0.0:5432->5432/tcp, [::]:5432->5432/tcp
kishaan-redis      redis:7-alpine           "docker-entrypoint.s…"   redis      Up 2 minutes (healthy)   0.0.0.0:6379->6379/tcp, [::]:6379->6379/tcp
```

---

## 5. PostgreSQL & PostGIS Results

- **Connectivity (`docker exec kishaan-postgres psql -U kishaan -d kishaan -c "SELECT current_database(), current_user, version();"`):**
  - Database: `kishaan`, User: `kishaan`
  - Engine: `PostgreSQL 16.4 (Debian 16.4-1.pgdg110+2) on x86_64-pc-linux-gnu, compiled by gcc (Debian 10.2.1-6) 10.2.1 20210110, 64-bit`
- **PostGIS (`SELECT PostGIS_Version();`):**
  - `3.4 USE_GEOS=1 USE_PROJ=1 USE_STATS=1`
- **Installed Extensions (`pg_extension`):**
  - `pgcrypto` `1.3`
  - `postgis` `3.4.3`

---

## 6. Redis Results

- **Command:** `docker exec kishaan-redis redis-cli ping`
- **Actual Output:** `PONG` (exit code `0`)

---

## 7. Alembic Migration Results

- **Commands (from `services/api` with `DATABASE_URL=postgresql+asyncpg://kishaan:kishaan_dev_password@localhost:5432/kishaan`):**
  - `..\..\.venv\Scripts\alembic.exe upgrade head`
  - `..\..\.venv\Scripts\alembic.exe current`
- **Actual Output:**
  - `Running upgrade  -> 20261213_0001, Enable PostgreSQL PostGIS and pgcrypto extensions (baseline).`
  - `20261213_0001 (head)` (exit code `0`)

---

## 8. Live FastAPI Health Results (`uvicorn`)

- **Command:** Started `..\..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000` with live `DATABASE_URL` and `REDIS_URL`, queried endpoints via `Invoke-RestMethod`, then stopped the server cleanly.
- **Actual Responses:**
  - `GET http://127.0.0.1:8000/health/live` -> `{"status":"ok","service":"kishaan-api","version":"0.1.0","environment":"local"}`
  - `GET http://127.0.0.1:8000/health/ready` -> `{"status":"ready","service":"kishaan-api","checks":{"database":"postgresql+postgis:3.4 USE_GEOS=1 USE_PROJ=1 USE_STATS=1","redis":"redis:ok"}}`

*(Note: An initial `Invoke-RestMethod` check using `Start-Process uvicorn.exe` with a fixed 3-second sleep failed before the process finished binding; re-running via `python.exe -m uvicorn` with explicit `WorkingDirectory` and readiness polling succeeded cleanly.)*

---

## 9. Integration & Full Suite Test Results

- **Integration Tests Only (`..\..\.venv\Scripts\pytest.exe -m integration -v`):**
  - `tests/test_integration_db_redis.py::test_postgres_postgis_connectivity_and_alembic_baseline` — **PASSED**
  - `tests/test_integration_db_redis.py::test_redis_connectivity_independently` — **PASSED**
  - `tests/test_integration_db_redis.py::test_readiness_endpoint_against_live_postgres_and_redis` — **PASSED**
  - **Result:** `3 passed, 42 deselected in 1.82s` (exit code `0`)
- **Full Backend Suite (`..\..\.venv\Scripts\pytest.exe -v`):**
  - **Result:** `45 passed in 6.16s` (42 unit + 3 live integration tests, exit code `0`)

---

## 10. Remaining Limitations

1. **GitHub Actions Remote CI & Git Commit:** `main` still has zero commits and no remote configured; `.github/workflows/ci.yml` has not yet executed on GitHub Actions runners.
2. **Render Blueprint Live Deployment:** `infra/render.yaml` remains un-deployed (deferred pending commit/remote and stakeholder environment setup).
3. **Tracked Deferred Items (per `ADR-0004` & `MILESTONE_002_CLOSURE_PLAN.md`):**
   - `next@15.5.29` -> `next@16.5.1` (`postcss` 2 advisories) and nonce-based CSP for authenticated routes.
   - Section 17 stakeholder sign-offs (S3 vs R2, initial 2–3 MVP states, SMS/OTP DLT vendor) required for Milestone 003.
   - Explicit SQLAlchemy Unit-of-Work / rollback helper planned at the start of Milestone 003.

---

**Live infrastructure verification complete. Stopped and awaiting explicit approval.**
