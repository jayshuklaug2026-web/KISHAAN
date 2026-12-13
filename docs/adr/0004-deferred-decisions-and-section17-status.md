# ADR-0004: Deferred Milestone 002 Decisions & Section 17 Status

- **Status:** Accepted (Milestone 002 Baseline)
- **Date:** 2026-12-13
- **Reference:** `KISHAAN_ARCHITECTURE_AND_PLANNING.md` (Section 17), `docs/P1_REMEDIATION_REPORT.md`

## Context
Milestone 002 establishes the monorepo, runtime pinning, core API/ML/Web skeletons, CI, and Render/Docker infrastructure without starting Milestone 003 domain modeling or external provider integrations. Several architectural and dependency items require explicit tracking until stakeholder sign-off or later milestones.

## Deferred Decisions & Status

### 1. Unresolved Stakeholder Decisions (`KISHAAN_ARCHITECTURE_AND_PLANNING.md` Section 17)
1. **Runtime Version Pinning:** Resolved in ADR-0002 (`Python 3.12.10` + `Node 22`).
2. **Workspace Relocation:** Resolved (`C:\dev\KISHAAN` outside OneDrive).
3. **Local Database Strategy:** `infra/docker-compose.dev.yml` is prepared for Docker PostGIS+Redis, though Docker/psql are not installed on the current workstation (**UNRESOLVED / Operator Choice**: install Docker Desktop vs cloud dev Postgres+PostGIS).
4. **Object Storage Provider:** **UNRESOLVED** (AWS S3 `ap-south-1` Mumbai vs Cloudflare R2) — deferred to Milestone 003 media/docs pipeline.
5. **Map & Geocoding Provider:** **UNRESOLVED** (MapLibre GL + OSM/Protomaps vs Google Maps/Mapbox) — deferred to Milestone 004 discovery UI.
6. **LLM Provider for KISHAAN AI Assistant:** **UNRESOLVED** — deferred to Milestone 006 (`services/ml`).
7. **BHASHINI ULCA Credentials & Priority Languages:** **UNRESOLVED** — deferred to Milestone 006 (`services/ml`).
8. **MVP Initial Target States (2–3 states):** **UNRESOLVED** — needed before Milestone 003 `land_measurements` seed data and state lease templates.
9. **Monetization & Live Payment Flow in MVP:** **UNRESOLVED** — deferred to Milestone 005 (`payments` module).
10. **SMS/OTP Provider & TRAI DLT Registration:** **UNRESOLVED** — needed for Milestone 003 live phone OTP delivery.

### 2. Deferred Infrastructure & Dependency Items
- **Render `kishaan-worker` and `kishaan-ml`:** Commented out in `infra/render.yaml` during Milestone 002 to prevent recurring starter compute charges while worker queues (Phase 4/5) and trained ML artifacts (Milestone 006) are unimplemented.
- **Next.js 15 -> 16 Upgrade (`apps/web`):** `next@15.5.29` carries 2 transitive advisories via its pinned `postcss@8.4.31` (1 moderate, 1 high). Upgrading to `next@16.5.1` removes `next lint` and introduces Next 16 breaking changes, so migration is deferred to a dedicated frontend upgrade task.
- **Module Domain Logic:** All 12 modules under `services/api/app/modules/` share consistent `domain/`, `application/`, and `infrastructure/` package boundaries, while concrete ORM models, use cases, and repositories remain deferred to Milestones 003–006.
