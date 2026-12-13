# KISHAAN — Master Technical Discovery, Requirements & Architecture Plan

**Document ID:** `KISHAAN-ARCH-001`  
**Milestone:** Prompt 001 — Discovery, Requirements Analysis & Architecture Planning (Planning-Only)  
**Tagline:** *GREEN INDIA, CLEAN INDIA.*  
**Status:** Draft for Architectural Sign-Off  
**Date:** 2026-12-13  

> **Classification Legend Used Throughout This Document:**  
> - **[CONFIRMED]**: Directly mandated by project specification or verified via workspace inspection.  
> - **[RECOMMENDED]**: Engineering recommendation proposed by the architecture team with rationale.  
> - **[ASSUMPTION]**: Working premise adopted where requirements are not yet specified; requires validation.  
> - **[UNRESOLVED]**: Decision or external dependency requiring explicit stakeholder approval before implementation.

---

## 1. Executive Project Summary

**KISHAAN** (*GREEN INDIA, CLEAN INDIA.*) is an India-wide **AgriTech + PropTech + AI-powered Land Intelligence** digital platform aimed at unlocking productive utilisation of unused and underutilised land across urban, peri-urban, and rural India.

Unlike conventional property classifieds, KISHAAN connects four distinct participant groups across two specialized marketplaces unified by a shared geospatial, verification, and intelligence core:

1. **Farmers** searching for cultivable agricultural land matched to crop, soil, water, and budget profiles.
2. **Agricultural Landowners** offering fallow or underutilised agricultural land for formalised, transparent leasing.
3. **Businesses** (logistics, retail, manufacturing, agri-processing, cold-chain, Q-commerce) searching for commercial and industrial land, warehouses, dark stores, factories, cold storage, and distribution hubs.
4. **Commercial & Industrial Property Owners** offering commercial/industrial land and built facilities.

### Core Strategic Thesis
- **Dual-Marketplace Shared-Core Architecture [RECOMMENDED]**: Agricultural and commercial marketplaces differ radically in domain attributes (soil NPK/pH vs. floor load capacity/dock heights/CLU zoning) and user journeys, yet share identity, verification, geospatial indexing, media/document storage, enquiry/lease workflows, payments, notifications, and audit infrastructure.
- **Evidence-First AI & Geospatial Intelligence [CONFIRMED / RECOMMENDED]**: Ten planned AI/ML systems (CropSense, SoilSense, LandMatch, LandPrice, AgriPredict, CommercialMatch, LocationSense, Multilingual NLP Engine, KISHAAN AI Assistant, and Land Risk Intelligence) operate as decoupled intelligence services communicating over versioned APIs and async job queues—strictly returning calibrated confidence intervals, feature explanations, or explicit "insufficient data" states rather than fabricated predictions.
- **Voice-First Multilingual Accessibility [CONFIRMED]**: Built to integrate India's **BHASHINI (ULCA)** speech-to-text, neural translation, and text-to-speech pipelines alongside state-aware local land unit conversions (Bigha, Kanal, Marla, Guntha, Cent, Acre, Hectare) so rural farmers and regional landowners can interact natively.

---

## 2. Workspace Inspection Report

An automated read-only inspection of the active workspace (`C:\Users\dell\OneDrive\KISAAN`) was conducted prior to planning.

### 2.1 Workspace State Summary
- **Workspace Classification [CONFIRMED]:** **Completely Empty** (`ItemCount: 0`, zero files, zero subdirectories, zero hidden/configuration files).
- **Git Repository Status [CONFIRMED]:** Not initialized (`fatal: not a git repository`). No commits, branches, or remotes exist.
- **Existing Source / Config / Tests / Docs [CONFIRMED]:** None present. No `.env`, `package.json`, `pyproject.toml`, `requirements.txt`, `alembic.ini`, `Dockerfile`, or `render.yaml` exists.
- **Boundary Integrity [CONFIRMED]:** No existing files were modified or deleted.

### 2.2 Operational Environment Observation
- **OneDrive Synced Workspace Path [CONFIRMED RISK]:** The workspace resides under `C:\Users\dell\OneDrive\KISAAN`. Syncing `.git`, Python `.venv`, Next.js `.next`, and `node_modules` inside OneDrive on Windows routinely causes file locking (`EBUSY`), slow I/O, and repository corruption.  
  - **[RECOMMENDED]:** Before Milestone 002 (repository & environment bootstrap), relocate the local development working copy to a non-synced path (e.g., `C:\dev\KISAAN`) or exclude build/dependency folders from OneDrive sync.

---

## 3. Existing Technology & Dependency Report

### 3.1 Host Development Tools Observed
| Tool / Runtime | Observed Version / Status | Assessment for KISHAAN |
|---|---|---|
| **Operating System** | Windows (PowerShell 5.1) | Suitable for dev; production targets Linux containers/runtimes on Render. |
| **Git** | `2.55.0.windows.5` | Installed and ready; repository not yet initialized. |
| **Python** | `3.14.7` (global) | **[RISK]** Very recent minor release; ML/geospatial C-extensions (`scikit-learn`, `xgboost`, `transformers`, `torch`, `psycopg2-binary`) frequently lack prebuilt wheels for 3.14. Recommend pinning **Python 3.11 or 3.12 LTS** in virtual environments and Render. |
| **pip** | `26.2.1` | Installed globally. |
| **uv / poetry** | Not found | Recommend adopting `uv` or `pip-tools`/`poetry` for deterministic lockfiles. |
| **Node.js** | `v24.21.0` | Installed globally. Verify Next.js LTS compatibility or pin **Node 22 LTS** via `.nvmrc`/`package.json`. |
| **npm / npx** | `11.19.0` | Installed globally and ready. |
| **tsc (global)** | Not found | Will be installed locally as a project `devDependency` inside the frontend workspace. |
| **PostgreSQL / psql** | Not found (`C:\Program Files\PostgreSQL` absent) | No local PostgreSQL/PostGIS instance detected. |
| **Docker** | Not found | Cannot run containerized local PostGIS/Redis without installing Docker Desktop or using a remote dev DB. |
| **GitHub CLI (`gh`)** | Not found | Optional; standard `git` + GitHub web/Actions work without it. |

### 3.2 Global Python Packages vs. Approved Stack Gaps
While no project-level dependency file exists, inspection of the global Python environment showed some utilities present (`fastapi 0.143.0`, `uvicorn 0.52.4`, `pydantic 2.14.0`, `pandas 3.0.5`, `numpy 2.5.2`, `httpx 0.28.1`, `cryptography 49.0.0`, `python-dotenv 1.2.4`, `python-multipart 0.0.32`, `playwright 1.63.0`, `google-genai 2.29.0`), while **core approved-stack dependencies are absent**:
- **Missing Database/Geospatial Packages:** `sqlalchemy`, `alembic`, `psycopg` (v3) / `asyncpg`, `geoalchemy2`, `shapely`.
- **Missing AI/ML Packages:** `scikit-learn`, `xgboost`, `transformers`, `torch` (or ONNX runtime inference), `mlflow` / model serialization utilities.
- **Missing Security/Auth/Infra Packages:** `pwdlib` / `argon2-cffi`, `pyjwt`, `redis`, `celery` / `arq`, `boto3` (object storage), `pytest`, `pytest-asyncio`, `ruff`, `mypy`.

> **Standard [RECOMMENDED]:** Never rely on global Python packages. Every backend and ML service must use isolated virtual environments with locked dependency manifests (`pyproject.toml` + lockfile).

---

## 4. Functional Requirements

### 4.1 Competitor-Driven Product Differentiation
Based on competitive landscape analysis of Indian PropTech and AgriTech ecosystems:
- **Generalist Portals** (*99acres, Magicbricks, Housing.com, NoBroker*) provide broad residential/commercial classifieds and basic digital rental agreements, but treat agricultural land as a generic "plot" without soil chemistry, irrigation reliability, crop suitability, or rural voice workflows.
- **Dedicated Farmland Portals** (*SFarmsIndia, 1acre.in, 2Bigha, Gmore*) focus primarily on farmland buy/sell, title-verified listings, or video tours, rather than end-to-end productive land-leasing intelligence combined with commercial/industrial land utilisation.
- **Agri-Leasing Specialists** (*AgroBEET, Rythugaru*) address agricultural lease matching and standardized lease templates in targeted regions, while **Space-Tech Platforms** (*Farmonaut, Cropin*) offer satellite monitoring SaaS primarily for agribusinesses rather than an open dual marketplace.

**KISHAAN Strategic Differentiators [CONFIRMED / RECOMMENDED]:**
1. **Unified Unused-Land Intelligence**: One verified geospatial registry spanning both agricultural leasing and commercial/industrial property utilisation.
2. **Evidence-Backed AI Advisory**: Crop suitability, soil report parsing (OCR/structured extraction), agricultural financial yield/cost simulation, and commercial catchment/logistics scoring—explicitly displaying data provenance and confidence.
3. **Voice-First Indian Multilingual UX**: BHASHINI-powered regional speech/text interaction so non-English-speaking farmers can search, list, and ask advisory questions by voice.
4. **Jurisdiction-Aware Local Land Measurement Engine**: Dynamic conversion parameterized by **State and District** revenue definitions (e.g., *Pucca* vs. *Kachcha Bigha* in UP/Rajasthan/Bihar, *Guntha* in Maharashtra/Karnataka, *Kanal/Marla* in Punjab/Haryana, *Cent* in Tamil Nadu/Kerala), never hardcoded global averages.
5. **Multi-Level Property Verification**: Progressive trust tiers (Self-Declared -> Document Submitted -> Revenue Record Cross-Checked / Field Verified) clearly badged on every listing.

### 4.2 Module-by-Module Functional Requirements

#### A. User Management & RBAC (`users`, `auth`, `profiles`)
- **FR-U1:** Multi-role registration and authentication supporting **Farmer**, **Landowner** (Agricultural / Commercial), **Business**, and **Administrator** roles; a single user account may hold multiple contextual profiles/roles (e.g., a landowner who also leases nearby farmland).
- **FR-U2:** Mobile OTP and email verification flows, with KYC document submission (Aadhaar-masked/PAN/GSTIN/CIN/FPO registration as applicable per role).
- **FR-U3:** Role-based and resource-ownership access control enforcing strict tenant/owner boundaries and admin privilege separation.

#### B. Agricultural Marketplace (`agri_marketplace`)
- **FR-A1:** Create, edit, pause, and publish agricultural land listings with survey/khasra/khata numbers (masked publicly until verified/authorized), area in local + canonical SI/hectare units, lease duration bounds, and expected rent/revenue-share model.
- **FR-A2:** Capture structured **Soil Information** (pH, EC, N-P-K, organic carbon, soil type, Soil Health Card upload) and **Water Resources** (borewell depth/yield, canal proximity, river/pond, drip/sprinkler infrastructure, seasonal availability).
- **FR-A3:** Agricultural discovery with geospatial radius/polygon search, soil/water filters, crop-compatibility filters, and side-by-side multi-property comparison.
- **FR-A4:** Farmer-landowner matching, crop suitability intelligence, rental price benchmarking, and agricultural financial simulation (projected input cost vs. yield/revenue ranges with explicit assumptions).

#### C. Commercial & Industrial Marketplace (`commercial_marketplace`)
- **FR-C1:** List and discover commercial properties, industrial plots, warehouses, dark stores, logistics hubs, factories, cold storage, distribution centres, and retail spaces.
- **FR-C2:** Capture commercial/industrial attributes: built-up vs. plot area, zoning/CLU status, ceiling clear height, floor load capacity (`tonnes/m²`), dock doors/levelers, power load (`kVA/MW`), cold-chain temperature range, fire NOC, highway/rail/port proximity, and compliance certificates.
- **FR-C3:** Business requirement posting (RFQ/land requirement briefs) and automated Business-Property matching + commercial location intelligence (catchment, road network access, industrial cluster proximity).

#### D. Shared Property, Enquiry, Lease & Platform Operations (`core`, `leases`, `admin`)
- **FR-P1:** Multi-level **Property Verification** workflow with reviewer checklists, rejection reasons, and re-submission tracking.
- **FR-P2:** Structured **Property Enquiries**, site-visit scheduling, saved properties/shortlists, and negotiation audit trails.
- **FR-P3:** **Lease Agreement Lifecycle** (drafting from state-aware templates, e-sign readiness/upload, status tracking: `draft -> active -> expiring -> completed/terminated`, renewal alerts).
- **FR-P4:** **Payment Tracking** (platform verification fees, booking/token deposits, or lease milestone tracking via external PCI-compliant gateway; immutable payment ledger).
- **FR-P5:** **Notifications** (SMS, Email, In-App, optional WhatsApp) and **Admin Moderation** (listing approval queues, flagged content, fraud investigation, dispute escalation, analytics reports).

#### E. AI/ML & Multilingual Intelligence (`ai_ml`, `nlp`)
- **FR-AI1:** Asynchronous and synchronous invocation of all 10 intelligence modules (`CropSense`, `SoilSense`, `LandMatch`, `LandPrice`, `AgriPredict`, `CommercialMatch`, `LocationSense`, `Multilingual NLP`, `KISHAAN AI Assistant`, `Land Risk Intelligence`) with persisted `ai_analysis_reports` snapshots, model version tags, and disclaimers.
- **FR-AI2:** Voice-first multilingual query and listing assistance via BHASHINI ASR/NMT/TTS with graceful text fallback when external APIs degrade.

---

## 5. Non-Functional Requirements

| Category | Target / Requirement [RECOMMENDED] | Rationale |
|---|---|---|
| **Performance (API)** | P95 < 300 ms for CRUD/search APIs; P95 < 2.5 s for sync AI scoring; async queue (`202 Accepted`) for heavy reports/OCR/NL pipelines. | Rural 3G/4G networks require lightweight payloads and predictable responsiveness. |
| **Frontend & Rural UX** | Mobile-first responsive web; Core Web Vitals (LCP < 2.5 s on 4G); progressive image loading (WebP/AVIF); low-bandwidth text/voice modes. | Farmers primarily access via mid/low-tier Android smartphones on variable mobile data. |
| **Availability & Resilience** | 99.5% target uptime in MVP -> 99.9% at scale; graceful degradation if BHASHINI or external LLM APIs time out. | Marketplace discovery must continue even if external AI/voice providers experience transient outages. |
| **Scalability** | Stateless FastAPI and Next.js horizontal scaling; PostGIS GiST spatial indexes + read replicas when needed; Redis caching for hot geo/unit lookups. | India-wide property growth requires sub-linear spatial query degradation. |
| **Security & Privacy** | TLS 1.3 in transit, encryption at rest, Argon2id password hashing, strict RBAC/ABAC, DPDP Act 2023 consent & data minimization, zero PII in logs. | Protects sensitive KYC, land title deeds, phone numbers, and financial records. |
| **Auditability** | Append-only immutable audit log for auth events, verification state transitions, lease modifications, and admin actions. | Prevents silent tampering with ownership claims, lease terms, or verification badges. |
| **Maintainability** | Strict typing (TypeScript `strict`, Python `mypy`/Pydantic v2), automated CI tests (>80% core domain coverage target), OpenAPI 3.1 contract generation. | Enables multi-engineer scaling without regressions across two complex marketplaces. |

---

## 6. Proposed System Architecture (High-Level)

### 6.1 Architectural Style: Modular Monolith Core + Isolated AI/ML & Async Worker Boundary [RECOMMENDED]

For KISHAAN, a **Modular Monolith** backend (FastAPI with strict internal domain boundaries) paired with an **isolated AI/ML Inference & Worker tier** is selected over premature microservices.

**Why This Architecture Fits KISHAAN:**
1. **Shared Transactional Integrity:** Enquiries, leases, verifications, and payments span users and properties. A single PostgreSQL + PostGIS database with ACID transactions prevents distributed consistency bugs in early-stage marketplaces.
2. **Clean Marketplace Separation:** `agricultural` and `commercial` modules live in separate Python packages/bounded contexts with independent schemas, validation rules, and API routers, while delegating common concerns (`properties`, `locations`, `media`, `verification`, `enquiries`, `leases`) to a shared `core_property` domain.
3. **Decoupled AI/ML Lifecycle:** ML models (XGBoost, Scikit-learn, PyTorch/Transformers) have heavy memory footprints and distinct release cadences from CRUD APIs. Isolating ML behind an internal HTTP/worker contract prevents model cold-loads or OOM spikes from crashing the user-facing marketplace API.
4. **Render Deployment Economics:** Fits cleanly on Render's managed services without Kubernetes operational overhead.

```mermaid
flowchart TB
    subgraph Clients["Client Layer"]
        Web["Next.js Web App (SSR/CSR, Mobile-First, Voice UI)"]
    end

    subgraph Edge["Edge & Security"]
        CDN["Render Edge / CDN + TLS"]
    end

    subgraph AppTier["Application Tier (Render Web Services)"]
        FE["Next.js Frontend Server (TypeScript + Tailwind)"]
        API["FastAPI Modular Monolith (Auth, Shared Core, Agri, Commercial, Leases, Admin)"]
    end

    subgraph AsyncML["AI/ML & Async Tier (Decoupled Boundary)"]
        Queue["Redis (Broker, Cache, Rate Limits)"]
        Worker["Async Worker (OCR, Notifications, Heavy ML Jobs, Reports)"]
        ML["AI/ML Intelligence Service (FastAPI + XGBoost/Sklearn/Transformers + LLM Orchestrator)"]
    end

    subgraph DataTier["Data & Storage Tier"]
        PG["Render Managed PostgreSQL + PostGIS"]
        Obj["Object Storage (S3 / Cloudflare R2 - Media & KYC/Deed Docs)"]
    end

    subgraph External["External Integrations"]
        Bhashini["BHASHINI ULCA API (ASR / NMT / TTS)"]
        SMS["SMS/OTP & Email Gateway"]
        Pay["Payment Gateway (Razorpay/Cashfree)"]
        Map["Map Tiles / Geocoding Provider"]
    end

    Web --> CDN --> FE
    FE -->|"REST / JSON (HTTPS)"| API
    Web -->|"Direct Presigned Upload/Download"| Obj
    API -->|"SQLAlchemy + PostGIS"| PG
    API -->|"Cache / Rate Limit / Enqueue"| Queue
    API -->|"Sync Low-Latency Scoring (Circuit Breaker)"| ML
    Queue --> Worker
    Worker --> ML
    Worker --> PG
    Worker --> Obj
    Worker --> SMS
    ML -->|"ASR / NMT / TTS"| Bhashini
    API --> Pay
    FE --> Map
```

### 6.2 How Agricultural & Commercial Marketplaces Coexist Without Coupling
- **Shared Property Supertype (`properties`):** Holds universal attributes: `id` (UUID), `owner_id`, `marketplace_type` (`agricultural` | `commercial`), `listing_purpose` (`lease` | `sale` | `both`), `title`, `status`, `verification_tier`, `location_id`, `canonical_area_sqm`, `asking_price_inr`, `price_period`, and timestamps.
- **Dedicated Domain Extensions:**
  - `agricultural_properties` references `properties.id` (`1:1`) and owns agri-specific concepts (`soil_information`, `water_resources`, `crop_suitability`, `irrigation_type`, `soil_health_card_doc_id`).
  - `commercial_properties` references `properties.id` (`1:1`) and owns industrial/commercial concepts (`property_subtype`, `built_up_area_sqm`, `clear_height_m`, `floor_load_ton_sqm`, `dock_count`, `power_kva`, `clu_zoning_status`, `cold_storage_temp_range`).
- **Polymorphic Service Dispatch:** Shared workflows (bookmarking, verification queue, media attachment, enquiry thread, lease initiation) operate against `property_id` on the core module and call registered marketplace-specific policy validators (e.g., mandatory fields required before publishing an agri vs. commercial listing).

### 6.3 Cross-Cutting Architecture Plans (Items A–L)

#### A. Frontend Architecture
- **Framework [CONFIRMED]:** Next.js (App Router), React, TypeScript (`strict: true`), Tailwind CSS.
- **Domain Separation:** Route groups `(public)`, `(agri)` (`/agri/...`), `(commercial)` (`/commercial/...`), `(dashboard)` (`/dashboard/...`), and `(admin)` (`/admin/...`) sharing a common UI component kit (`@kishaan/ui`) and typed API client generated from FastAPI's OpenAPI schema.
- **Map & Voice Integration:** Client-side lazy-loaded map canvas (MapLibre GL JS recommended for open vector tiles + GeoJSON overlays) and Web Audio API microphone recorder streaming/uploading compressed audio chunks to the backend NLP proxy.

#### B. Backend Architecture
- **Framework [CONFIRMED]:** Python + FastAPI + Pydantic v2 + SQLAlchemy 2.0 (async `psycopg` or `asyncpg`).
- **Layered Modular Monolith [RECOMMENDED]:**
  - `presentation/api/v1/` (Thin FastAPI routers, dependency injection, request/response DTOs).
  - `modules/<domain>/application/` (Use cases, transaction boundaries, RBAC policy checks).
  - `modules/<domain>/domain/` (Pure domain entities, state machines like Lease/Verification status transitions, Indian land unit conversion engine).
  - `modules/<domain>/infrastructure/` (SQLAlchemy repositories, external adapters).
- **Centralized Error Handling:** RFC 9457 (`Problem Details`) JSON error format with global exception handlers mapping domain exceptions (`PropertyNotVerifiedError`, `UnauthorizedResourceError`, `UnsupportedUnitError`) to consistent HTTP status codes.

#### C. Database Architecture
- **Engine [CONFIRMED]:** PostgreSQL 15/16+ on Render with **PostGIS** extension (`CREATE EXTENSION postgis;`), managed via **SQLAlchemy 2.0** and **Alembic** migrations. (Detailed in Section 9.)

#### D. AI/ML Architecture (Decoupled from Marketplace Business Logic)
- **Boundary Pattern [RECOMMENDED]:** Marketplace backend never imports `xgboost`, `torch`, or `transformers`. Instead:
  1. **Synchronous Contract (Fast Inference < 500 ms):** Backend sends a strictly typed `FeatureSnapshot` JSON payload over internal HTTPS (`x-internal-service-token`) to the `ML Service` (e.g., `LandMatch`, `LandPrice`, `CropSense` tabular inference). Protected by timeouts (2s), circuit breaker, and fallback to deterministic SQL/rule-based filters if ML is unavailable.
  2. **Asynchronous Job Contract (Heavy Inference):** OCR on soil/land documents, `AgriPredict` multi-factor simulations, `LocationSense` spatial feature aggregation, and `Land Risk Intelligence` run via Redis job queue -> Worker -> ML Service -> saves immutable result row into `ai_analysis_reports` -> notifies user.
  3. **Strict Anti-Fabrication Policy [CONFIRMED]:** If model artifacts, required soil/location inputs, or confidence thresholds are unmet, the service MUST return `status: "insufficient_data"` with missing-field guidance—never mocked or hardcoded scores.

#### E. Multilingual NLP Architecture
- **BHASHINI Integration [CONFIRMED ARCHITECTURE, SUBJECT TO API TESTING]:** Backend NLP Orchestrator implements the ULCA 3-step protocol (`Pipeline Search` -> `Pipeline Config` cached in Redis -> `Pipeline Compute` at `dhruva-api.bhashini.gov.in/services/inference/pipeline`), plus WebSocket ASR support for live voice capture. (Detailed in Section 11.)

#### F. Geographic Information Architecture
- **Coordinate System [RECOMMENDED]:** Store all geometries in **WGS 84 (`SRID 4326`)** using PostGIS `GEOGRAPHY(Point, 4326)` for accurate spherical distance queries (`ST_DWithin`, `ST_Distance`) and `GEOMETRY(Polygon, 4326)` / UTM projections for parcel boundary area validation (`ST_Area(geom::geography)`).
- **Spatial Indexing:** `GiST` indexes on all point and polygon columns.
- **Administrative Hierarchy & Privacy:** Explicit normalization of `state -> district -> sub_district/taluka -> village/locality -> pincode`. Public listing APIs return **jittered/centroid coordinates** (e.g., village/cluster centroid) until an enquiry is approved or verification permits exact parcel reveal, protecting landowner privacy.
- **Commercial Logistics GIS:** Distance-to-highway, rail freight terminal, airport, and cold-chain cluster layers computed via spatial joins against curated reference POI/road datasets.

#### G. Authentication & Authorization
- **Auth Mechanism [RECOMMENDED]:**
  - Password hashing: **Argon2id** (`pwdlib`/`argon2-cffi`).
  - OTP Verification: Cryptographically random 6-digit OTP stored as salted SHA-256 hash in Redis with 5-minute TTL, max 3–5 attempts, and per-phone/per-IP cooldowns.
  - Session Tokens: Short-lived JWT Access Token (15 min, RS256/EdDSA or rotated HS256) + Opaque Rotating Refresh Token stored as SHA-256 hash in DB (`refresh_tokens` table) delivered via `HttpOnly; Secure; SameSite=Lax` cookie.
- **Authorization:** RBAC (role permissions) + ABAC (resource ownership, e.g., `property.owner_id == current_user.id` or `admin` with audited reason).

#### H. File & Document Storage
- **Why External Object Storage Is Mandatory [CONFIRMED CONSTRAINT]:** Render Web Service filesystems are **ephemeral**—local uploads are lost on redeploy or restart.
- **Storage Architecture [RECOMMENDED]:** S3-compatible object storage (**Cloudflare R2** or **AWS S3 Mumbai `ap-south-1`** for data residency in India).
  - **Public Bucket (CDN-fronted):** Approved property images/videos (EXIF GPS/device metadata stripped on ingestion, re-encoded to WebP).
  - **Private Bucket (Zero Public Access):** Title deeds, 7/12 extracts, Khasra/Khatauni, Soil Health Cards, Aadhaar/PAN KYC, signed lease PDFs—accessed exclusively via short-lived (60–120s) presigned URLs after RBAC/ABAC verification.
- **Upload Validation Pipeline:** Client requests presigned upload URL -> backend validates extension/declared MIME -> uploaded to quarantine prefix -> async worker checks **magic bytes**, file size caps, image/PDF structural validity, malware scan (ClamAV/service), strips EXIF, and moves to clean bucket.

#### I. Notification Infrastructure
- **Channel Abstraction [RECOMMENDED]:** Unified `NotificationDispatcher` triggered via domain events (`EnquiryCreated`, `PropertyVerified`, `LeaseExpiringSoon`, `OTPRequested`):
  - **Transactional SMS/WhatsApp:** DLT-registered templates (mandatory under TRAI regulations in India for commercial/transactional SMS!).
  - **Email:** Transactional provider (e.g., Postmark / SES Mumbai / Resend).
  - **In-App:** Persisted in `notifications` table + pushed via Server-Sent Events (SSE) or WebSocket for active sessions.
  - **Reliability:** Idempotency keys, exponential backoff retries, Dead Letter Queue (DLQ), and user channel preferences.

#### J. Logging & Monitoring
- **Structured Logging [RECOMMENDED]:** JSON logs (`structlog`) containing `timestamp`, `level`, `service`, `request_id` (correlation ID propagated across FE -> API -> Worker -> ML), `user_id` (pseudonymized), `latency_ms`, and `status_code`. Strict PII redaction middleware (never log OTPs, tokens, passwords, raw Aadhaar/PAN, or full mobile numbers).
- **Observability Stack:** Health/readiness endpoints (`/health/live`, `/health/ready` checking Postgres + Redis), Sentry for exception tracking, OpenTelemetry metrics/traces, and Render native log drains + alerts.

#### K. Testing Infrastructure
- **Backend:** `pytest` + `pytest-asyncio` + `httpx.AsyncClient` + isolated test PostgreSQL/PostGIS instance (via CI service container or Docker in CI) running real Alembic migrations.
- **Frontend:** `Vitest` + React Testing Library for components/unit logic (e.g., land unit formatters); `Playwright` for critical E2E journeys (search, listing creation, enquiry, admin verification).
- **AI/ML & Contracts:** OpenAPI schema diff check in CI; ML regression evaluation suites (RMSE/F1/calibration checks on held-out validation splits—never synthetic production mocks).

#### L. Deployment Architecture (Render + GitHub)
- **VCS & CI/CD [CONFIRMED]:** GitHub repository with protected `main` branch, PR checks (lint, typecheck, unit/integration tests, Alembic migration check, security scan), and Render auto-deploy / deploy hooks on verified builds.
- **Render Topology [RECOMMENDED]:**
  - `kishaan-web` (Render Web Service — Next.js Node runtime)
  - `kishaan-api` (Render Web Service — FastAPI Uvicorn/Gunicorn)
  - `kishaan-worker` (Render Background Worker — async jobs/notifications/OCR)
  - `kishaan-ml` (Render Web Service / Private Service — AI/ML inference)
  - `kishaan-db` (Render Managed PostgreSQL + PostGIS)
  - `kishaan-redis` (Render Key Value / Redis)

---

## 7. Frontend Architecture (Detailed)

### 7.1 Tech Stack & Design Principles
- **Stack [CONFIRMED]:** Next.js (App Router), React, TypeScript, Tailwind CSS.
- **Design System [RECOMMENDED]:** Tokenized Tailwind theme reflecting KISHAAN's dual identity (earthy agricultural clarity + crisp industrial/commercial precision), high-contrast WCAG AA accessibility, and icon-assisted labels for low-literacy/regional users.

### 7.2 Module & Route Architecture
- **Shared Core UI:** Auth modals (OTP + password), Bilingual/Multilingual Switcher, Voice Assistant Floating Action Drawer, Indian Land Unit Converter Widget (`state` + `district` aware), Verification Trust Badge, Document Uploader (presigned direct upload with progress).
- **Agricultural Module (`/agri/*`):** Discovery map + crop/soil/water facets, Crop Suitability Simulator UI, Soil Card visualizer, Agri Financial Calculator (interactive yield/cost breakdown with disclaimers).
- **Commercial Module (`/commercial/*`):** Industrial/Warehouse/Dark Store filter matrix (power load, docks, clear height, zoning), Business Requirement Post form, Catchment/Logistics Location Intelligence panel.
- **Shared Workspace (`/dashboard/*`):** Role-switched dashboard for Farmer, Landowner, Business; Enquiries inbox; Saved Properties; Lease Tracker; AI Reports history.
- **Admin Console (`/admin/*`):** Property Verification workbench (side-by-side doc viewer + checklist), Listing Moderation queue, User KYC review, Audit Log explorer, Regional Unit Configurator.

### 7.3 State & Data Fetching
- Server Components (RSC) for SEO-friendly public listing pages and initial SSR payloads.
- Client-side query caching (`TanStack Query` recommended) for interactive map bounding-box searches, filters, saved properties, and polling async AI report jobs.

---

## 8. Backend Architecture (Detailed)

### 8.1 Framework & Code Organization
- **Stack [CONFIRMED]:** Python (3.11/3.12 LTS recommended), FastAPI, Pydantic v2, SQLAlchemy 2.0, Alembic.
- **Clean Architecture Boundaries [RECOMMENDED]:**
  - **API Layer:** Versioned `/api/v1/...` routes; validates input via Pydantic schemas; extracts `CurrentUser` via JWT dependency; delegates to service layer. No SQL queries in routers.
  - **Application Services:** Orchestrate transactions (`async with uow:`), enforce RBAC/ABAC, emit domain events (e.g., to notification/audit outbox).
  - **Domain Layer:** Pure Python business rules (e.g., `LandUnitConverter`, `LeaseStateMachine`, `VerificationTierEvaluator`, `ListingCompletenessPolicy` per marketplace).
  - **Infrastructure Layer:** SQLAlchemy ORM models & repositories, Redis client, Object Storage client, ML HTTP client, BHASHINI HTTP/WS client.

### 8.2 Key Cross-Cutting Mechanisms
- **Transactional Outbox Pattern [RECOMMENDED]:** Important events (notifications, search index updates, audit triggers) are written to an `outbox_events` table in the same DB transaction as the business write, preventing lost notifications if Redis/external APIs blip.
- **Idempotency Keys:** Payment initiations, enquiry submissions, and lease executions enforce `Idempotency-Key` headers to handle flaky mobile networks safely.

---

## 9. Preliminary PostgreSQL + PostGIS Database Architecture

> **Constraint Check [CONFIRMED]:** Database is **NOT** created in this milestone. This is the architectural blueprint for Milestone 002/003.

### 9.1 Design Strategy
- **Primary Key Strategy [RECOMMENDED]:** `UUIDv7` (or `UUIDv4` with indexed `created_at`) for public/distributed entities to avoid sequential ID enumeration vulnerabilities.
- **Property Supertype / Subtype Pattern [RECOMMENDED]:** Class Table Inheritance / 1:1 composition via `properties` (shared core) -> `agricultural_properties` or `commercial_properties`. Ensures `property_enquiries`, `saved_properties`, `lease_agreements`, `verification_records`, and `ai_analysis_reports` reference one canonical `properties.id` with foreign-key integrity.
- **Geospatial Extension:** PostGIS (`GEOGRAPHY` / `GEOMETRY` with `SRID 4326`) + `GiST` spatial indexes.

### 9.2 Entity Relationship Diagram

```mermaid
erDiagram
    users ||--o{ user_roles : "has"
    roles ||--o{ user_roles : "assigned_to"
    users ||--o| user_profiles : "owns"
    users ||--o{ properties : "lists"
    users ||--o{ property_enquiries : "submits"
    users ||--o{ saved_properties : "bookmarks"
    users ||--o{ notifications : "receives"

    properties ||--o| agricultural_properties : "extends_agri"
    properties ||--o| commercial_properties : "extends_comm"
    properties ||--|| property_locations : "located_at"
    properties ||--o{ property_images : "has_media"
    properties ||--o{ property_documents : "has_docs"
    properties ||--o{ property_enquiries : "receives"
    properties ||--o{ saved_properties : "saved_in"
    properties ||--o{ lease_agreements : "leased_via"
    properties ||--o{ verification_records : "verified_by"
    properties ||--o{ ai_analysis_reports : "analyzed_by"

    agricultural_properties ||--o| soil_information : "has_soil"
    agricultural_properties ||--o{ water_resources : "has_water"
    agricultural_properties ||--o{ agricultural_crops : "supports"
    agricultural_crops ||--o| crop_requirements : "defined_by"

    land_measurements ||--o{ properties : "reference_unit"
    lease_agreements ||--o{ payments : "tracks"
    users ||--o{ administrative_records : "audited_in"
```

### 9.3 Major Entities Specification (All 21 Required Domains)

| # | Entity / Table | Purpose | Key Fields | Key Relationships | Constraints & Data Validation |
|---|---|---|---|---|---|
| 1 | `users` | Core authentication identity. | `id` (UUID PK), `phone_e164` (unique, nullable), `email` (unique, nullable), `password_hash`, `is_phone_verified`, `is_email_verified`, `status` (`active`/`suspended`/`deleted`), `last_login_at`, `created_at`, `updated_at`. | 1:N `user_roles`, 1:1 `user_profiles`, 1:N `properties`. | `CHECK (phone_e164 IS NOT NULL OR email IS NOT NULL)`; E.164 regex (`+91...`); Argon2id hash only; soft-delete preserves audit FK integrity. |
| 2 | `roles` & `user_roles` | RBAC role definitions & user-role mapping. | `roles`: `id`, `code` (`farmer`/`landowner`/`business`/`admin`/`verifier`), `permissions_json`. `user_roles`: `user_id`, `role_id`, `granted_by`, `granted_at`, `is_active`. | M:N between `users` and `roles`. | Unique `(user_id, role_id)`; admin role assignment restricted to super-admin and logged in `administrative_records`. |
| 3 | `user_profiles` | Role-contextual profile & KYC status. | `user_id` (PK/FK), `full_name`, `preferred_language` (ISO 639-1/BCP-47), `organization_name`, `gstin_encrypted`, `kyc_status` (`unverified`/`pending`/`verified`/`rejected`), `kyc_doc_ref`, `state_code`, `district_code`. | 1:1 `users`. | GSTIN checksum validation (15-char); sensitive PII encrypted at application/column level; DPDP consent timestamp & version recorded. |
| 4 | `properties` | Shared marketplace listing supertype. | `id` (UUID PK), `owner_id` (FK `users`), `marketplace_type` (`agricultural`/`commercial`), `listing_purpose` (`lease`/`sale`/`both`), `title`, `description`, `status` (`draft`/`pending_review`/`active`/`paused`/`leased`/`archived`), `verification_tier` (`tier_0_unverified`/`tier_1_docs`/`tier_2_verified`), `canonical_area_sqm` (`NUMERIC(14,4)`), `original_area_value`, `original_unit_id` (FK), `asking_rent_monthly_inr`, `security_deposit_inr`, `min_lease_months`, `max_lease_months`. | N:1 `users`, 1:1 `property_locations`, 1:1 agri or comm subtype. | `CHECK (canonical_area_sqm > 0)`; `CHECK (asking_rent_monthly_inr >= 0)`; `CHECK (max_lease_months >= min_lease_months)`; immutable `marketplace_type` after creation. |
| 5 | `agricultural_properties` | Agricultural-specific parcel attributes. | `property_id` (PK/FK `properties`), `survey_khasra_number_hash_or_masked`, `land_classification` (`irrigated`/`rainfed`/`orchard`/`fallow`/`agroforestry`), `topography` (`flat`/`sloped`/`terraced`), `road_access_type`, `fencing_status`, `electricity_availability`, `previous_crop`, `fallow_since_year`, `organic_certified`. | 1:1 `properties`, 1:1 `soil_information`, 1:N `water_resources`. | Enforced `marketplace_type == 'agricultural'` trigger/app policy; raw survey numbers masked in public DTOs until authorized. |
| 6 | `commercial_properties` | Commercial & industrial asset attributes. | `property_id` (PK/FK `properties`), `asset_category` (`industrial_land`/`warehouse`/`dark_store`/`logistics_hub`/`factory`/`cold_storage`/`distribution_centre`/`retail`), `zoning_type` (`industrial`/`commercial`/`mixed`/`agri_converted_clu`), `clu_approved`, `built_up_area_sqm`, `clear_height_m`, `floor_load_ton_sqm`, `dock_doors_count`, `power_load_kva`, `cold_temp_min_c`, `cold_temp_max_c`, `fire_noc_valid`, `highway_distance_km`. | 1:1 `properties`. | `CHECK (built_up_area_sqm >= 0)`; `CHECK (cold_temp_max_c >= cold_temp_min_c)` when cold storage; non-negative physical metrics. |
| 7 | `property_locations` | Geospatial & administrative location record. | `property_id` (PK/FK `properties`), `state_name`, `state_code`, `district_name`, `taluka_tehsil`, `village_locality`, `pincode`, `address_line_masked`, `exact_point` (`GEOGRAPHY(Point, 4326)`), `public_centroid` (`GEOGRAPHY(Point, 4326)`), `parcel_boundary` (`GEOMETRY(Polygon, 4326)` nullable). | 1:1 `properties`. | `GiST` index on `exact_point`, `public_centroid`, `parcel_boundary`; `CHECK (pincode ~ '^[1-9][0-9]{5}$')`; coordinate bounds within India (`lat 6..38, lon 68..98`). |
| 8 | `property_images` | Listing visual media metadata. | `id` (UUID PK), `property_id` (FK), `storage_key`, `cdn_url`, `media_type` (`photo`/`video_thumb`), `caption`, `display_order`, `is_primary`, `moderation_status`, `uploaded_by`, `created_at`. | N:1 `properties`. | Partial unique index ensuring at most one `is_primary = true` per property; valid MIME (`image/webp`, `image/jpeg`, `image/png`); max N images per listing enforced in service layer. |
| 9 | `property_documents` | Private legal, KYC, and soil documents. | `id` (UUID PK), `property_id` (FK), `uploaded_by` (FK), `doc_type` (`ror_7_12`/`khasra_khatauni`/`sale_deed`/`clu_certificate`/`fire_noc`/`soil_health_card`/`noc_owner`), `storage_key` (private bucket), `sha256_checksum`, `mime_type`, `file_size_bytes`, `scan_status` (`pending`/`clean`/`infected`), `ocr_extracted_json`, `expires_at`. | N:1 `properties`, N:1 `users`. | Strictly private storage key (never public URL); allowed MIME (`application/pdf`, `image/jpeg`, `image/png`); size limit (e.g., <= 15 MB); SHA-256 deduplication/tamper check. |
| 10 | `soil_information` | Soil chemistry & physical profile for agri land. | `property_id` (PK/FK `agricultural_properties`), `soil_texture` (`alluvial`/`black_cotton`/`red`/`laterite`/`sandy`/`loamy`), `ph_level` (`NUMERIC(4,2)`), `ec_ds_m`, `organic_carbon_pct`, `nitrogen_kg_ha`, `phosphorus_kg_ha`, `potassium_kg_ha`, `data_source` (`soil_health_card`/`lab_report`/`owner_declared`/`regional_baseline`), `tested_at`. | 1:1 `agricultural_properties`. | `CHECK (ph_level BETWEEN 0 AND 14)`; non-negative NPK/OC values; explicit `data_source` provenance tag required. |
| 11 | `water_resources` | Irrigation sources & seasonal reliability. | `id` (UUID PK), `property_id` (FK `agricultural_properties`), `source_type` (`borewell`/`open_well`/`canal`/`river`/`pond`/`rainwater_harvest`), `irrigation_method` (`drip`/`sprinkler`/`flood`/`none`), `depth_ft`, `seasonal_availability` (`perennial`/`kharif_only`/`kharif_rabi`/`scarce`), `pump_hp`, `water_quality_notes`. | N:1 `agricultural_properties`. | Positive numeric checks (`depth_ft > 0`, `pump_hp >= 0`); multiple sources allowed per parcel. |
| 12 | `land_measurements` | State/district-parameterized Indian land unit registry. | `id` (UUID PK), `unit_code` (`acre`/`hectare`/`sq_m`/`sq_ft`/`bigha`/`katha`/`kanal`/`marla`/`guntha`/`cent`/`biswa`), `display_name`, `state_code` (nullable for standard SI/imperial), `district_code` (nullable for state-wide), `sq_meters_factor` (`NUMERIC(16,6)`), `source_reference`, `is_active`. | Referenced by `properties`. | Unique `(unit_code, COALESCE(state_code,'ALL'), COALESCE(district_code,'ALL'))`; `CHECK (sq_meters_factor > 0)`; prohibits hardcoded un-scoped regional conversions. |
| 13 | `agricultural_crops` | Canonical crop reference catalog. | `id` (UUID PK), `crop_code` (unique), `common_name_en`, `localized_names_json`, `crop_category` (`cereal`/`pulse`/`oilseed`/`horticulture`/`cash_crop`/`fodder`), `typical_duration_days`, `primary_seasons` (`ARRAY`). | 1:1 `crop_requirements`, M:N via suitability/analysis. | Unique `crop_code`; standardized ICAR/agronomic taxonomy. |
| 14 | `crop_requirements` | Agronomic thresholds per crop for CropSense AI. | `crop_id` (PK/FK `agricultural_crops`), `ph_min`, `ph_max`, `temp_min_c`, `temp_max_c`, `rainfall_min_mm`, `rainfall_max_mm`, `preferred_soil_textures` (`ARRAY`), `water_intensity` (`low`/`medium`/`high`), `frost_sensitive`. | 1:1 `agricultural_crops`. | `CHECK (ph_max >= ph_min)`; `CHECK (temp_max_c >= temp_min_c)`; `CHECK (rainfall_max_mm >= rainfall_min_mm)`. |
| 15 | `property_enquiries` | Structured buyer/lessee-to-owner enquiries. | `id` (UUID PK), `property_id` (FK), `requester_id` (FK `users`), `owner_id` (FK `users`), `intended_use`, `proposed_duration_months`, `proposed_rent_inr`, `message_original`, `message_language`, `status` (`open`/`responded`/`site_visit_scheduled`/`negotiating`/`accepted`/`declined`/`closed`), `created_at`, `updated_at`. | N:1 `properties`, N:1 `users` (requester & owner). | `CHECK (requester_id <> owner_id)` (no self-enquiry); state machine transition validation in service layer. |
| 16 | `saved_properties` | User watchlist / shortlisted properties. | `user_id` (FK), `property_id` (FK), `notes`, `created_at`. | PK `(user_id, property_id)`. | Composite primary key prevents duplicate bookmarks; optional user-private comparison notes. |
| 17 | `lease_agreements` | Formalized lease contract tracking & lifecycle. | `id` (UUID PK), `property_id` (FK), `enquiry_id` (FK nullable), `lessor_id` (FK `users`), `lessee_id` (FK `users`), `marketplace_type`, `state_code`, `lease_template_version`, `start_date`, `end_date`, `monthly_or_seasonal_rent_inr`, `security_deposit_inr`, `terms_snapshot_json`, `signed_doc_id` (FK `property_documents`), `status` (`draft`/`pending_signatures`/`active`/`completed`/`terminated`/`disputed`), `created_at`. | N:1 `properties`, N:1 `users` (lessor & lessee), 1:N `payments`. | `CHECK (end_date > start_date)`; `CHECK (lessor_id <> lessee_id)`; mandatory disclaimer & state-law compliance flags (e.g., Registration Act >= 12 months); immutable terms snapshot once `active`. |
| 18 | `payments` | Financial transaction & gateway reconciliation ledger. | `id` (UUID PK), `lease_id` (FK nullable), `payer_id` (FK `users`), `payee_id` (FK `users` nullable for platform fees), `payment_purpose` (`verification_fee`/`booking_token`/`security_deposit`/`lease_installment`), `amount_paise` (`BIGINT`), `currency` (`INR`), `gateway_provider`, `gateway_order_id` (unique), `gateway_payment_id`, `idempotency_key` (unique), `status` (`initiated`/`pending`/`captured`/`failed`/`refunded`), `webhook_verified_at`, `created_at`. | N:1 `lease_agreements`, N:1 `users`. | Store amounts in **integer paise** (`CHECK (amount_paise > 0)`) to avoid floating-point rounding; append-only state transitions verified via gateway webhook signature. |
| 19 | `verification_records` | Multi-stage property & KYC verification trail. | `id` (UUID PK), `target_type` (`property`/`user_kyc`), `property_id` (FK nullable), `user_id` (FK nullable), `requested_tier`, `assigned_verifier_id` (FK `users`), `checklist_results_json`, `status` (`queued`/`in_review`/`approved`/`rejected`/`needs_resubmission`), `rejection_reason`, `verified_at`, `expires_at`, `created_at`. | N:1 `properties`, N:1 `users`. | `CHECK ((property_id IS NOT NULL AND target_type = 'property') OR (user_id IS NOT NULL AND target_type = 'user_kyc'))`; every status change logged in `administrative_records`. |
| 20 | `notifications` | Multi-channel notification log & inbox. | `id` (UUID PK), `user_id` (FK), `channel` (`in_app`/`sms`/`email`/`whatsapp`), `event_type`, `title`, `body`, `payload_json`, `delivery_status` (`queued`/`sent`/`delivered`/`failed`), `read_at`, `provider_msg_id`, `created_at`. | N:1 `users`. | Indexed on `(user_id, read_at, created_at DESC)` for fast inbox fetch; PII scrubbed from debug payloads. |
| 21 | `ai_analysis_reports` | Persisted AI/ML outputs with provenance & versioning. | `id` (UUID PK), `property_id` (FK nullable), `user_id` (FK nullable), `module_name` (`cropsense`/`soilsense`/`landmatch`/`landprice`/`agripredict`/`commercialmatch`/`locationsense`/`land_risk`), `model_version`, `input_snapshot_json`, `output_result_json`, `confidence_score` (`NUMERIC(5,4)`), `status` (`completed`/`insufficient_data`/`failed`), `disclaimer_version`, `created_at`. | N:1 `properties`, N:1 `users`. | `CHECK (confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 1))`; guarantees auditability and prevents silent overwriting of historical AI assessments. |
| 22 | `administrative_records` | Immutable audit & moderation ledger. | `id` (BIGSERIAL PK), `actor_id` (FK `users`), `actor_role`, `action_type` (`listing_approved`/`listing_suspended`/`user_kyc_override`/`unit_rate_updated`/`lease_dispute_flagged`), `entity_type`, `entity_id`, `before_state_json`, `after_state_json`, `reason`, `ip_address`, `request_id`, `created_at`. | N:1 `users`. | **Append-only** (DB role revokes `UPDATE`/`DELETE` on this table); mandatory `reason` for administrative overrides. |

---

## 10. AI/ML Architecture (10 Planned Systems)

All 10 AI/ML systems are **planned modules**—none are currently trained or operational. They will run inside the isolated `services/ml` service tier using **Python, Pandas, NumPy, Scikit-learn, XGBoost, and Transformers**.

### 10.1 System-by-System Architectural Blueprint

| System | Domain & Purpose | Core Inputs | Planned Model / Method | Output & Guardrails |
|---|---|---|---|---|
| **1. CropSense AI** | Crop suitability ranking for a given parcel & season. | Soil NPK/pH/EC, water availability, district climate normals, `crop_requirements`. | Rule-constrained gradient boosting (XGBoost) + agronomic feasibility filter. | Top-K crops with suitability score (`0–1`), limiting factors (e.g., "high salinity"), and explicit data gaps. |
| **2. SoilSense AI** | Interpret uploaded Soil Health Cards / lab reports & soil health scoring. | Soil test PDF/image + lab values (`pH`, `OC`, `N`, `P`, `K`, micronutrients). | OCR + layout/entity parser + Scikit-learn anomaly/deficiency scorer. | Structured JSON extracted for human confirmation + deficiency flags + remediation guidance. |
| **3. LandMatch AI** | Match farmers' requirements (crop, budget, area, region) to agri parcels. | Farmer requirement vector + parcel attributes + PostGIS spatial distance. | Two-stage retrieval (PostGIS + SQL filters) -> XGBoost/Learning-to-Rank reranker. | Ranked matches with human-readable match reasons ("92% water match, within 12 km"). |
| **4. LandPrice AI** | Evidence-based agricultural & commercial rental/lease estimation. | Comparable active/historical leases, area, irrigation/road access, zoning, district circle/market benchmarks. | Quantile Regression (XGBoost/LightGBM-style quantile loss) for P25–P50–P75 range. | Rent range (`INR/acre` or `INR/sq.ft`) + comparable sample count; refuses estimate if comparables < threshold. |
| **5. AgriPredict AI** | Agricultural financial & yield risk simulation. | Crop choice, area, irrigation type, historical district yield stats, MSP/mandi price bands, lease cost. | Probabilistic Monte Carlo / regression band simulation over historical Agri data. | Expected cost, revenue, break-even sensitivity bands—clearly labeled as *simulation, not financial guarantee*. |
| **6. CommercialMatch AI** | Match businesses (warehouses, dark stores, factories) to commercial properties. | Business RFQ (catchment, power kVA, docks, clear height, budget) + asset specs. | Multi-criteria constraint solver + weighted vector similarity / ranker. | Ranked shortlist highlighting hard-constraint passes vs. soft-constraint trade-offs. |
| **7. LocationSense AI** | Commercial & agri location intelligence scoring. | PostGIS proximity to NH/SH highways, rail/ports, mandis, cold chains, industrial corridors, population density. | Spatial feature engineering (PostGIS) + composite scoring / clustering. | Accessibility & catchment scorecard with exact distances and source timestamps. |
| **8. Multilingual NLP Engine** | Intent classification, entity extraction (crop, area+unit, district, budget), and BHASHINI orchestration. | Raw text or transcribed voice in Indian languages. | Indic Transformer / fine-tuned encoder (`MuRIL` / `IndicBERT`) + regex/gazetteer normalizers. | Structured search/command JSON (`{intent, state, district, area_sqm, asset_type}`). |
| **9. KISHAAN AI Assistant** | Conversational guide for farmers, landowners, and businesses. | User query (multilingual) + retrieved verified listing/agronomic context. | Tool-calling LLM orchestration (RAG over verified DB/docs) with strict grounding. | Grounded answers with citations; forbidden from inventing property facts, prices, or legal advice. |
| **10. Land Risk Intelligence** | Flag listing anomalies, flood/drought risk, zoning conflicts, or fraud signals. | Parcel coordinates, historical climate/flood layers, price outliers, duplicate images/docs. | Isolation Forest / anomaly detection + GIS hazard layer intersection + perceptual image hashing. | Risk tier (`low`/`medium`/`elevated`) routed to admin verifiers + user advisories. |

### 10.2 Cold-Start & No-Fake-AI Rule [CONFIRMED]
- **Phase 0 (Day-1 Cold Start):** Until sufficient verified platform transactions exist, modules like `LandPrice AI` and `LandMatch AI` must rely transparently on **deterministic agronomic/spatial rules and verified public datasets** (e.g., ICAR crop thresholds, government Soil Health Card norms, official mandi/district statistics) rather than fabricating ML confidence numbers.
- **Model Registry & Drift Monitoring:** Every model artifact is versioned (e.g., `cropsense_v1.2.0`), evaluated offline before promotion, and logged with `ai_analysis_reports.model_version` so predictions are reproducible.

---

## 11. Multilingual NLP & BHASHINI Architecture

### 11.1 BHASHINI (ULCA) Integration Pipeline [CONFIRMED TARGET, SUBJECT TO API AVAILABILITY]
KISHAAN integrates India's **BHASHINI** ecosystem via the **ULCA / Dhruva** pipeline pattern:

```mermaid
sequenceDiagram
    participant User as Rural Farmer / User (Browser Mic)
    participant FE as Next.js Voice UI
    participant API as FastAPI Gateway
    participant NLP as Multilingual NLP Service
    participant Redis as Redis Config Cache
    participant Bhashini as BHASHINI Dhruva API

    User->>FE: Speaks query in Hindi / Marathi / Tamil / Telugu
    FE->>API: Upload audio chunk (WAV/FLAC 16kHz) or WS stream
    API->>NLP: Forward audio + user locale hint
    NLP->>Redis: Lookup cached pipelineId & serviceIds for lang pair
    alt Cache Miss
        NLP->>Bhashini: Pipeline Search + Pipeline Config Call
        Bhashini-->>NLP: Active ASR / NMT / TTS serviceIds
        NLP->>Redis: Cache pipeline config (TTL)
    end
    NLP->>Bhashini: POST /services/inference/pipeline (ASR + NMT -> en)
    Bhashini-->>NLP: Native transcript + English normalized text
    NLP->>NLP: Intent & Entity Extraction (Location, Local Unit, Crop/Asset)
    NLP->>API: Structured Search / Assistant Action
    API-->>NLP: Verified Results / Answer (English)
    NLP->>Bhashini: NMT (en -> user lang) + optional TTS
    Bhashini-->>NLP: Localized Text + Base64 Audio
    NLP-->>FE: Transcript + Localized Text + Audio Playback + Matching Cards
```

### 11.2 Resilience & Indian Context Safeguards
- **Fallback Strategy [RECOMMENDED]:** If BHASHINI API keys are pending, rate-limited, or temporarily unreachable, the UI gracefully degrades to regional keyboard input + curated localized UI strings (`next-intl` / JSON message catalogs) + transliterated/phonetic district/crop search, displaying an honest notice that voice translation is temporarily unavailable.
- **Local Land Measurement Normalization:** When NLP extracts `"5 bigha"` from a user speaking Bhojpuri/Hindi, it MUST resolve the user's **State and District** context before converting via `land_measurements`. If district is ambiguous (since 1 *Bigha* varies widely across UP, Rajasthan, Bihar, West Bengal, and Assam), the assistant explicitly asks for district clarification rather than guessing.

---

## 12. Security, Privacy & Legal Compliance Architecture

### 12.1 Application & Infrastructure Security Controls
| Control Area | Architecture Decision [RECOMMENDED] |
|---|---|
| **Authentication & Passwords** | Argon2id password hashing; mandatory OTP verification for phone-first users; lockout + CAPTCHA/backoff after failed logins (implemented legitimately on KISHAAN's own auth endpoints). |
| **OTP Security** | 6-digit CSPRNG OTP, hashed in Redis, 5-min TTL, max 5 verification tries, IP + phone-number sliding-window rate limits to prevent SMS bombing. |
| **Authorization** | Deny-by-default FastAPI dependencies enforcing RBAC roles and ABAC ownership (`owner_id`, `lessor_id`/`lessee_id`). Admin actions require MFA (recommended) + mandatory audit `reason`. |
| **API & Injection Protection** | Strict Pydantic v2 input schemas; SQLAlchemy parameterized queries exclusively (zero string-interpolated SQL); strict CORS allowlist; security headers (`CSP`, `HSTS`, `X-Content-Type-Options: nosniff`). |
| **Rate Limiting** | Redis-backed token-bucket rate limiting per IP and per `user_id` (stricter limits on `/auth/*`, `/nlp/voice`, `/ai/*`). |
| **File Upload & Document Security** | Presigned direct-to-private-bucket uploads; magic-byte verification; max size caps; PDF sanitization/malware scan; EXIF GPS stripping on public images; time-limited presigned downloads only after ABAC check. |
| **Data Protection (DPDP Act 2023)** | Explicit, unbundled, multilingual consent capture during onboarding; purpose limitation; encrypted sensitive fields (KYC/GSTIN/bank refs); user rights workflow (access, correction, erasure subject to statutory lease/audit retention). |
| **Audit Logging & Backups** | Immutable `administrative_records` table; Render Managed PostgreSQL automated daily backups + Point-in-Time Recovery (PITR) + periodic restore drills. |

### 12.2 Legal & Regulatory Considerations (Not Legal Advice)
> **Disclaimer [CONFIRMED]:** The following points identify engineering and product compliance considerations under Indian law; they do **not** constitute verified legal advice and must be reviewed by qualified Indian legal counsel prior to commercial launch.

1. **Agricultural Land Leasing Is a State Subject (Constitution of India, Entry 18, List II):**
   - Several states restrict or prohibit agricultural tenancy or historically risked conferring occupancy rights on long-term tenants, whereas states aligned with NITI Aayog's *Model Agricultural Land Leasing Act* framework (e.g., variations adopted in UP, Uttarakhand, MP, Maharashtra, Andhra Pradesh) explicitly permit fixed-term leases without transferring ownership rights.
   - **Architectural Impact:** KISHAAN must tag every listing and lease workflow with `state_code`, surface state-specific eligibility/advisory banners, and block/warn against automated lease generation in jurisdictions where commercial/agricultural sub-leasing requires statutory permissions.
2. **Commercial Land Use & Zoning (CLU / Industrial Norms):**
   - Agricultural land **cannot** lawfully host warehouses, factories, or commercial dark stores without Change of Land Use (CLU) / non-agricultural (NA) conversion under state revenue laws.
   - **Architectural Impact:** `commercial_properties` explicitly tracks `zoning_type` and `clu_approved` + supporting `clu_certificate` document verification before advertising industrial/commercial readiness.
3. **Registration Act, 1908 & Stamp Duty:**
   - Leases exceeding 11 months / 1 year generally require mandatory registration and state-specific stamp duty payment to be legally enforceable.
   - **Architectural Impact:** `lease_agreements` must distinguish platform-facilitated *draft/memorandum* workflows from registered agreements and prominently disclose stamp duty/registration obligations.
4. **Payment & Escrow Compliance (RBI Guidelines):**
   - KISHAAN must **not** hold third-party funds in its own corporate account as an unlicensed wallet/escrow. Lease rent/deposits must flow directly via RBI-licensed Payment Aggregator split/escrow APIs (e.g., Razorpay/Cashfree) or direct peer-to-peer verified settlements.

---

## 13. Deployment Architecture (Render + GitHub)

### 13.1 Environment Topology [RECOMMENDED]
- **Environments:**
  - `local` (Developer workstation — requires PostgreSQL+PostGIS & Redis via Docker or cloud dev branch).
  - `staging` (Render Staging Environment auto-deployed from `develop`/`staging` branch; isolated DB & test keys).
  - `production` (Render Production Environment deployed from tagged `main` releases after CI + manual approval).

### 13.2 Render Service Mapping
- **Render Web Service (`kishaan-web`):** Next.js production server (`next start`), auto-scaling on CPU/RAM.
- **Render Web Service (`kishaan-api`):** FastAPI behind Uvicorn/Gunicorn workers; runs `alembic upgrade head` as a pre-deploy command.
- **Render Private Service (`kishaan-ml`):** Internal-only FastAPI ML runtime (unreachable from public internet; accessible only over Render private network by `kishaan-api` and `kishaan-worker`).
- **Render Background Worker (`kishaan-worker`):** Consumes Redis queues for OCR, malware scanning, notifications, and heavy ML reports.
- **Render Managed PostgreSQL (`kishaan-db`):** PostgreSQL 15/16 with `CREATE EXTENSION postgis;`, automated backups + PITR.
- **Render Key Value (`kishaan-redis`):** Rate limiting, OTP storage, BHASHINI config cache, job broker.
- **External Object Storage:** Cloudflare R2 or AWS S3 (`ap-south-1` Mumbai) — **required** because Render local disks are ephemeral.

### 13.3 Secrets Management
- Zero secrets committed to GitHub. Managed via Render Environment Groups (separated per environment) + GitHub Actions Encrypted Secrets for CI.

---

## 14. Proposed Repository & Folder Structure

> **Status:** Proposed blueprint only — **not yet created**.

```text
KISAAN/
├── .github/
│   └── workflows/               # CI/CD: lint, typecheck, pytest+PostGIS, playwright, build
├── docs/
│   ├── KISHAAN_ARCHITECTURE_AND_PLANNING.md
│   ├── adr/                     # Architecture Decision Records
│   └── api/                     # Exported OpenAPI specs
├── apps/
│   └── web/                     # Next.js + React + TypeScript + Tailwind CSS
│       ├── src/
│       │   ├── app/             # (public), (agri), (commercial), (dashboard), (admin)
│       │   ├── components/      # Shared UI kit, Map, VoiceDrawer, UnitConverter
│       │   ├── features/        # Domain-specific frontend modules (agri/, commercial/, leases/)
│       │   ├── lib/             # Typed API client, auth helpers, i18n
│       │   └── messages/        # Localized UI dictionaries (en, hi, mr, ta, te, etc.)
│       ├── tests/
│       └── package.json
├── services/
│   ├── api/                     # FastAPI Modular Monolith
│   │   ├── app/
│   │   │   ├── core/            # Config, security, DB session, logging, error handlers
│   │   │   ├── modules/
│   │   │   │   ├── auth/
│   │   │   │   ├── users/
│   │   │   │   ├── properties/  # Shared supertype, locations, media, docs, land_units
│   │   │   │   ├── agricultural/
│   │   │   │   ├── commercial/
│   │   │   │   ├── enquiries/
│   │   │   │   ├── leases/
│   │   │   │   ├── payments/
│   │   │   │   ├── verification/
│   │   │   │   ├── notifications/
│   │   │   │   ├── ai_gateway/  # Decoupled client + report persistence
│   │   │   │   └── admin/
│   │   │   └── main.py
│   │   ├── alembic/             # Database migrations
│   │   ├── tests/               # Unit, integration (PostGIS), contract tests
│   │   └── pyproject.toml
│   └── ml/                      # Isolated AI/ML & Multilingual NLP Service
│       ├── app/
│       │   ├── models/          # CropSense, SoilSense, LandMatch, LandPrice, etc.
│       │   ├── nlp/             # BHASHINI ULCA client, intent/entity parser, assistant
│       │   ├── pipelines/       # Feature engineering & inference contracts
│       │   └── main.py
│       ├── tests/
│       └── pyproject.toml
├── infra/
│   ├── docker-compose.dev.yml   # Local PostgreSQL+PostGIS & Redis for developer machines
│   └── render.yaml              # Render Infrastructure-as-Code blueprint
└── README.md
```

---

## 15. Development Roadmap (Phased)

- **Phase 1 — Foundation & Core Platform:** Git initialization, local PostGIS/Redis dev setup, CI pipeline, FastAPI + Next.js skeletons, Auth (OTP + Password + RBAC), Object Storage presigned uploads, Audit Logging, Render staging deployment.
- **Phase 2 — Shared Property Core & Verification:** `properties`, `property_locations` (PostGIS), `land_measurements` (state/district reference seed), media/document upload & malware scan pipeline, Admin Property Verification workbench.
- **Phase 3 — Dual Marketplaces MVP:**
  - *Track A:* Agricultural listings, soil/water profiles, crop catalog, PostGIS agri discovery & comparison.
  - *Track B:* Commercial/industrial listings, CLU/zoning & logistics specs, Business RFQ matching.
- **Phase 4 — Enquiries, Leases & Notifications:** Enquiry threads, site-visit workflows, state-tagged lease lifecycle templates, SMS (DLT)/Email/In-App notifications, payment gateway integration (if fee/token enabled in MVP).
- **Phase 5 — AI/ML & Multilingual Voice Intelligence:** Deploy isolated `services/ml`, `CropSense` + `SoilSense` (OCR) + `LandMatch` + `CommercialMatch` + `LocationSense`, BHASHINI ULCA voice/text pipeline + `KISHAAN AI Assistant`, followed by data-backed `LandPrice`, `AgriPredict`, and `Land Risk Intelligence`.
- **Phase 6 — Security Hardening, Load Testing & Launch:** External security review, DPDP consent/erasure audit, PITR restore drill, regional pilot rollout.

---

## 16. Technical Risks & Mitigations

| Risk | Severity | Impact | Mitigation |
|---|---|---|---|
| **Python `3.14.7` Compatibility** | High | Prebuilt wheels missing for `scikit-learn`, `xgboost`, `transformers`, `psycopg2`/`geoalchemy2` on Windows & Linux. | Pin **Python 3.11 or 3.12 LTS** across `.python-version`, `pyproject.toml`, and Render runtime config. |
| **OneDrive Workspace Path** | Medium | File-locking (`EBUSY`), slow builds, and `.git` / `node_modules` / `.venv` sync corruption. | Move active local repo outside OneDrive (e.g., `C:\dev\KISAAN`) before Milestone 002. |
| **Missing Local Postgres/Docker** | Medium | Developers cannot run PostGIS queries or Alembic migrations locally right now. | Install Docker Desktop (for `postgis/postgis` + `redis` dev containers) or provision a Render Staging/Dev Postgres+PostGIS instance. |
| **Render Ephemeral Filesystem** | High | Uploaded property images/deeds would vanish on every deploy if stored locally. | Enforce S3/Cloudflare R2 presigned object storage from Day 1. |
| **BHASHINI API Latency / Quotas / Downtime** | High | Voice search/translation fails or stalls UI. | Cache pipeline configs in Redis, enforce strict timeouts, and maintain non-voice multilingual UI dictionaries as fallback. |
| **ML Cold-Start (Insufficient Historical Data)** | High | `LandPrice AI` & `AgriPredict AI` cannot train accurate local models without real Indian lease/yield datasets. | Launch with transparent rule-based + public agronomic/circle-rate baselines; enforce `insufficient_data` responses; prohibit fake scores. |
| **State-Specific Land Law & Unit Complexity** | High | Incorrect *Bigha* conversion or unlawful lease templates create financial/legal liability. | Parameterize units by `(state, district)` with cited revenue sources; gate lease templates behind state legal review. |
| **Render Free/Starter Cold Starts** | Medium | Slow first-byte latency on backend/ML services if idle. | Use always-on paid tiers for production API/DB and keep ML warm or async for heavy tasks. |

---

## 17. Unresolved Decisions (Requiring Human Approval)

1. **Runtime Version Pinning [UNRESOLVED]:** Approve pinning **Python 3.12 LTS** (instead of host's 3.14.7) and **Node 22 LTS** for stability across ML and Next.js dependencies?
2. **Workspace Relocation [UNRESOLVED]:** Approve relocating or cloning the active dev workspace outside `OneDrive` (e.g., `C:\dev\KISAAN`) prior to code generation?
3. **Local Database Strategy [UNRESOLVED]:** Will local development use **Docker Desktop (`postgis/postgis`)**, a local native PostgreSQL+PostGIS installation, or a dedicated **cloud dev PostgreSQL+PostGIS** instance?
4. **Object Storage Provider [UNRESOLVED]:** Choose between **AWS S3 (`ap-south-1` Mumbai)** (strict Indian data residency, KMS) vs. **Cloudflare R2** (zero egress fees, S3-compatible).
5. **Map & Geocoding Provider [UNRESOLVED]:** Choose between **MapLibre GL + OpenStreetMap / Protomaps** (open, low cost) vs. **Google Maps Platform / Mapbox** (richer Indian POI/address autocomplete at higher API cost).
6. **LLM Provider for KISHAAN AI Assistant [UNRESOLVED]:** Approve which LLM API (e.g., Gemini API, OpenAI, or self-hosted/open-weights Indic LLM) powers tool-calling orchestration and its monthly cost cap.
7. **BHASHINI Credentials & Scope [UNRESOLVED]:** Confirm availability of registered **BHASHINI ULCA API credentials** (`userID`, `ulcaApiKey`, `inferenceApiKey`) and priority launch languages (e.g., Hindi, Marathi, Telugu, Tamil, Punjabi, Kannada, Bengali).
8. **MVP Geographic Rollout [UNRESOLVED]:** Which **2–3 initial Indian states** should be targeted for MVP launch (to scope `land_measurements`, crop baselines, and state agricultural leasing rules)?
9. **Monetization & Payment Flow in MVP [UNRESOLVED]:** Will MVP include live online payments (Razorpay/Cashfree for verification fees or rent/deposits), or start with enquiry + offline/verified lease tracking?
10. **SMS/OTP & DLT Registration [UNRESOLVED]:** Confirm preferred Indian SMS/WhatsApp provider (e.g., MSG91, Twilio, Gupshup) and TRAI DLT entity/template registration timeline.

---

## 18. Recommended Implementation Sequence & Next Milestone

### Recommended Sequence
1. **Sign off** on the Unresolved Decisions in Section 17.
2. **Prepare Environment:** Relocate workspace outside OneDrive (if approved), initialize Git repository + `.gitignore`, set up Python 3.12 venv and Docker/PostGIS local dev environment.
3. **Milestone 002 — Repository Bootstrap & Core Infrastructure:** Scaffold `apps/web`, `services/api`, `infra/render.yaml`, CI workflows, health checks, structured logging, and Alembic baseline with PostGIS enabled.
4. **Milestone 003 — Identity, RBAC & Shared Property Core:** Implement `users`, `roles`, `user_profiles`, OTP/JWT auth, `properties`, `property_locations`, `land_measurements`, and presigned S3/R2 media/document pipelines.
5. **Milestone 004 — Agricultural & Commercial Marketplaces + Admin Verification.**
6. **Milestone 005 — Enquiries, Leases, Notifications & Payments.**
7. **Milestone 006 — Isolated `services/ml` & BHASHINI NLP Integration.**

### Next Recommended Engineering Milestone
**PROMPT 002 — Environment Standardization, Repository Bootstrap & Infrastructure Skeleton** (only after human approval of Section 17 decisions).
