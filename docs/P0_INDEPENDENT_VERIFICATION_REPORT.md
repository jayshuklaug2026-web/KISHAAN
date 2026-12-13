# KISHAAN — P0 Independent Verification Report

**Document ID:** `KISHAAN-QA-P0-001`  
**Date:** 2026-12-13  
**Workspace:** `C:\dev\KISHAAN`  
**Mode:** Read-Only Verification (No source files modified during verification)  

---

## 1. Executive Summary

| Verification Area | Status | Notes |
|---|---|---|
| 1. API Environment (`.\.venv\Scripts\python.exe`) | **PASS** | `Python 3.12.10`, `pip check` clean, 24/24 unit tests pass, zero ML packages present, `app` resolves to `services/api/app`. |
| 2. ML Environment (`services\ml\.venv\Scripts\python.exe`) | **PASS** *(with note)* | `Python 3.12.10`, `pip check` clean, `pandas`/`scikit-learn`/`xgboost`/`transformers` installed, 16/16 tests pass, zero API DB packages present. Note: `torch` is not installed (`transformers` prints PyTorch-missing notice on import). |
| 3. CI Database & Redis Isolation | **PASS (Offline/Failure Verified)** / **NOT VERIFIED (Live Passing)** | Unit tests isolate to SQLite; integration tests preserve `DATABASE_URL` and genuinely fail (`ConnectionRefusedError` / `ConnectionError`) when Postgres/Redis are offline. Live passing against running PostgreSQL+PostGIS and Redis containers in CI is **NOT VERIFIED** locally (Docker/psql absent). |
| 4. ML Secret Security Validation | **PASS** | Local/test accept defaults and explicit local tokens; `staging`/`production` reject default placeholder and `<32`-char tokens and accept strong `>=32`-char tokens. |
| 5. README Windows Instructions | **PASS** | `README.md` uses root `.venv` for `services/api` and dedicated `services\ml\.venv` for `services/ml`; no shared venv instructions remain. |

---

## 2. Detailed Check Log

### Area 1: API Environment Verification

- **Check 1.1 — API Python Version**
  - **Command:** `.\.venv\Scripts\python.exe --version`
  - **Exit Code:** `0`
  - **Actual Output:** `Python 3.12.10`
  - **Status:** **PASS**

- **Check 1.2 — API Dependency Integrity**
  - **Command:** `.\.venv\Scripts\python.exe -m pip check`
  - **Exit Code:** `0`
  - **Actual Output:** `No broken requirements found.`
  - **Status:** **PASS**

- **Check 1.3 — API Package & ML Non-Contamination Check**
  - **Command:** `.\.venv\Scripts\python.exe -c "import app, importlib.util; print('app.__file__:', app.__file__); print('ml_specs:', {p: bool(importlib.util.find_spec(p)) for p in ('pandas','sklearn','xgboost','transformers','torch')})"`
  - **Exit Code:** `0`
  - **Actual Output:**
    ```text
    app.__file__: C:\dev\KISHAAN\services\api\app\__init__.py
    ml_specs: {'pandas': False, 'sklearn': False, 'xgboost': False, 'transformers': False, 'torch': False}
    ```
  - **Status:** **PASS**

- **Check 1.4 — API Lint, Typecheck & Unit Tests**
  - **Commands (from `services/api`):**
    - `..\..\.venv\Scripts\ruff.exe check app tests`
    - `..\..\.venv\Scripts\mypy.exe app`
    - `..\..\.venv\Scripts\pytest.exe -m "not integration" -v`
  - **Exit Codes:** `0` on all three commands.
  - **Actual Output:**
    - `ruff`: `All checks passed!`
    - `mypy`: `Success: no issues found in 43 source files` (with note: `pyproject.toml: note: unused section(s): module = ['geoalchemy2.*', 'shapely.*']`)
    - `pytest`: `24 passed, 2 deselected in 0.82s` (includes `test_api_environment_excludes_ml_libraries` and `test_api_app_package_resolves_to_services_api`)
  - **Status:** **PASS**

---

### Area 2: ML Environment Verification

- **Check 2.1 — ML Python Version**
  - **Command:** `.\services\ml\.venv\Scripts\python.exe --version`
  - **Exit Code:** `0`
  - **Actual Output:** `Python 3.12.10`
  - **Status:** **PASS**

- **Check 2.2 — ML Dependency Integrity**
  - **Command:** `.\services\ml\.venv\Scripts\python.exe -m pip check`
  - **Exit Code:** `0`
  - **Actual Output:** `No broken requirements found.`
  - **Status:** **PASS**

- **Check 2.3 — Declared ML Packages & Isolation from API DB Packages**
  - **Command:** `.\services\ml\.venv\Scripts\python.exe -c "import importlib.util, numpy, pandas, sklearn, xgboost, transformers; print('numpy:', numpy.__version__); print('pandas:', pandas.__version__); print('scikit-learn:', sklearn.__version__); print('xgboost:', xgboost.__version__); print('transformers:', transformers.__version__); print('api_pkgs:', {p: bool(importlib.util.find_spec(p)) for p in ('sqlalchemy','alembic','geoalchemy2','asyncpg')})"`
  - **Exit Code:** `0`
  - **Actual Output:**
    ```text
    [transformers] PyTorch was not found. Models won't be available and only tokenizers, configuration and file/data utilities can be used.
    numpy: 2.5.5
    pandas: 2.3.3
    scikit-learn: 1.10.0
    xgboost: 3.4.1
    transformers: 5.27.1
    api_pkgs: {'sqlalchemy': False, 'alembic': False, 'geoalchemy2': False, 'asyncpg': False}
    ```
  - **Observation:** All declared ML dependencies in `services/ml/pyproject.toml` are installed and importable. `torch` is not declared in `pyproject.toml`, so `transformers` emits its informational warning on import.
  - **Status:** **PASS**

- **Check 2.4 — ML `app` Package Resolution**
  - **Command (from `services\ml`):** `.\.venv\Scripts\python.exe -c "import app; print('ml app.__file__:', app.__file__)"`
  - **Exit Code:** `0`
  - **Actual Output:** `ml app.__file__: C:\dev\KISHAAN\services\ml\app\__init__.py`
  - **Status:** **PASS**

- **Check 2.5 — ML Lint, Typecheck & Unit Tests**
  - **Commands (from `services\ml`):**
    - `.\.venv\Scripts\ruff.exe check app tests`
    - `.\.venv\Scripts\mypy.exe app`
    - `.\.venv\Scripts\pytest.exe -v`
  - **Exit Codes:** `0` on all three commands.
  - **Actual Output:**
    - `ruff`: `All checks passed!`
    - `mypy`: `Success: no issues found in 6 source files`
    - `pytest`: `16 passed in 0.58s`
  - **Status:** **PASS**

---

### Area 3: CI Database & Redis Verification

- **Check 3.1 — Static Inspection of `services/api/tests/conftest.py` and `.github/workflows/ci.yml`**
  - **Inspected Files:** `services/api/tests/conftest.py`, `services/api/tests/test_integration_db_redis.py`, `.github/workflows/ci.yml`
  - **Actual Behavior Observed:**
    - `conftest.py` inspects `request.node.get_closest_marker("integration")`.
    - For unit tests (`not is_integration`), `conftest.py` sets `APP_ENV=test` and `DATABASE_URL=sqlite+aiosqlite:///...` in an isolated temp directory (note: this guards by `@pytest.mark.integration` marker rather than checking whether `DATABASE_URL` is unset, ensuring unit tests cannot touch an external DB even if `DATABASE_URL` is present in the shell).
    - For `@pytest.mark.integration` tests, `conftest.py` does **not** overwrite `DATABASE_URL` or fall back to SQLite; `ci.yml` supplies `postgresql+asyncpg://kishaan:kishaan_test_password@localhost:5432/kishaan_test` and `REDIS_URL=redis://localhost:6379/0`.
    - `test_postgres_postgis_connectivity_and_alembic_baseline` asserts `postgresql+asyncpg://`, runs `SELECT 1`, `SELECT PostGIS_Version()`, queries `alembic_version`, and checks `/health/ready`.
    - `test_redis_connectivity_independently` connects via `redis.asyncio.from_url(settings.redis_url)` and executes `PING`.
  - **Status:** **PASS**

- **Check 3.2 — Genuine Failure When PostgreSQL / Redis Are Unavailable**
  - **Command (from `services/api` with no local Postgres or Redis running):** `..\..\.venv\Scripts\pytest.exe -m integration -v`
  - **Exit Code:** `1`
  - **Actual Output:**
    ```text
    FAILED tests/test_integration_db_redis.py::test_postgres_postgis_connectivity_and_alembic_baseline
    FAILED tests/test_integration_db_redis.py::test_redis_connectivity_independently
    ====================== 2 failed, 24 deselected in 9.53s =======================
    ```
    - PostgreSQL test raised `ConnectionRefusedError: [WinError 1225] The remote computer refused the network connection`.
    - Redis test raised `redis.exceptions.ConnectionError: Error 22 connecting to localhost:6379. The remote computer refused the network connection.`
  - **Status:** **PASS** (genuinely attempts real network connections and fails cleanly when services are down).

- **Check 3.3 — Live Passing Against Running PostgreSQL+PostGIS & Redis**
  - **Status:** **NOT VERIFIED** locally (neither `docker` nor `psql` is installed on `C:\dev\KISHAAN`; live pass verification requires GitHub Actions `api-ci` or Docker Compose `infra/docker-compose.dev.yml`).

---

### Area 4: ML Secret Security Verification

- **Check 4.1 — Explicit Local Token Acceptance**
  - **Command:** `.\services\ml\.venv\Scripts\python.exe -c "from app.config import MLSettings; c = MLSettings(app_env='local', ml_internal_token='custom-local-dev-token'); assert c.ml_internal_token == 'custom-local-dev-token'; print('explicit_local_token_accepted:', True)"`
  - **Exit Code:** `0`
  - **Actual Output:** `explicit_local_token_accepted: True`
  - **Status:** **PASS**

- **Check 4.2 — Staging & Production Token Validation Suite (`test_ml_config.py`)**
  - **Command (from `services\ml`):** `.\.venv\Scripts\pytest.exe -v` (results for `tests/test_ml_config.py`)
  - **Exit Code:** `0`
  - **Actual Output:**
    - `test_local_and_test_preserve_safe_dev_default` — `PASSED`
    - `test_non_dev_rejects_default_placeholder_token[staging]` — `PASSED`
    - `test_non_dev_rejects_default_placeholder_token[production]` — `PASSED`
    - `test_non_dev_rejects_weak_or_empty_token[...]` (empty, `<32` chars for both `staging` and `production`) — `6 PASSED`
    - `test_non_dev_accepts_strong_token[staging]` & `[production]` — `2 PASSED`
  - **Secret Hygiene:** No real tokens or secret values were printed in logs or this report.
  - **Status:** **PASS**

---

### Area 5: README Windows Instructions Verification

- **Inspected File:** `README.md` (lines 47–107)
- **Observed Commands:**
  - Section 2 (`services/api`): Creates root `.venv` via `py -3.12 -m venv .venv`, activates `.\.venv\Scripts\Activate.ps1`, installs `pip install -e "services/api[dev]"`, runs `pytest -m "not integration" -v`, and documents `$env:DATABASE_URL=...` / `$env:REDIS_URL=...` for `alembic upgrade head` and `pytest -m integration -v`.
  - Section 3 (`services/ml`): Explicitly forbids shared `.venv` installation (referencing ADR-0003 and the `app` package collision), creates `services\ml\.venv` via `py -3.12 -m venv services\ml\.venv`, activates `.\services\ml\.venv\Scripts\Activate.ps1`, installs `pip install -e "services/ml[dev]"`, and runs `ruff`, `mypy`, `pytest`, and `uvicorn` from `services\ml`.
- **Status:** **PASS**

---

## 3. P0 Sign-Off Readiness

All **P0** verification checks pass on the local Windows workstation, with live PostgreSQL+PostGIS and Redis integration execution transparently marked **NOT VERIFIED** locally until executed in CI or via Docker.

**Stopped after P0 verification. Awaiting approval before proceeding to Phase P1.**
