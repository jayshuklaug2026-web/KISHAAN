# ADR-0003: Isolated AI/ML Service Boundary & Anti-Fabrication Policy

- **Status:** Accepted
- **Date:** 2026-12-13
- **Reference:** `KISHAAN_ARCHITECTURE_AND_PLANNING.md` (Sections 6.3D, 10.2)

## Context
KISHAAN's 10 planned AI/ML systems (including CropSense, SoilSense, LandMatch, LandPrice, AgriPredict, CommercialMatch, LocationSense, Multilingual NLP, KISHAAN AI Assistant, and Land Risk Intelligence) require heavy numerical/ML libraries and independent release cadences.

## Decision
1. Isolate all ML and NLP inference in `services/ml` (deployed as a Render Private Service) behind a typed internal HTTP contract authenticated via `x-internal-service-token`.
2. `services/api` must never import `xgboost`, `torch`, or `transformers`.
3. **No-Fake-AI Policy:** Whenever trained model artifacts or required inputs are absent, `services/ml` must return explicit `insufficient_data` or `model_not_trained` statuses with missing-field guidance—never hardcoded or synthetic confidence scores.

## Consequences
- Protects the marketplace CRUD API from ML memory spikes and cold-start failures.
- Ensures transparent, auditable, non-fabricated intelligence responses from Day 1.
