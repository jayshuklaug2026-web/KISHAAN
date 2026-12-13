# ADR-0001: Dual-Marketplace Modular Monolith with Shared Property Supertype

- **Status:** Accepted
- **Date:** 2026-12-13
- **Reference:** `KISHAAN_ARCHITECTURE_AND_PLANNING.md` (Sections 6.1, 6.2, 9.1)

## Context
KISHAAN serves both an Agricultural Land Marketplace and a Commercial & Industrial Land Marketplace. Both domains share identity, RBAC/ABAC, geospatial indexing, media/document verification, enquiries, leases, payments, notifications, and audit logs, while differing sharply in domain attributes.

## Decision
1. Implement `services/api` as a **Modular Monolith** using Python 3.12, FastAPI, SQLAlchemy 2.x, and Alembic against a unified PostgreSQL + PostGIS database.
2. Isolate bounded contexts under `app/modules/` (`auth`, `users`, `properties`, `agricultural`, `commercial`, `enquiries`, `leases`, `payments`, `verification`, `notifications`, `ai_gateway`, `admin`).
3. Use a shared `properties` supertype paired with 1:1 domain extension modules (`agricultural`, `commercial`) so cross-cutting workflows enforce single-database ACID foreign keys without coupling domain schemas.

## Consequences
- Strong transactional consistency across enquiries, leases, payments, and verification states.
- Clear module boundaries allow future extraction if scale demands it without premature distributed-systems complexity.
