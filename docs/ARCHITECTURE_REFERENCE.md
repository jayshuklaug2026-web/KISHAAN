# Architecture Reference & Document Placement Reconciliation

- **Canonical Master Architecture Document:** [`../KISHAAN_ARCHITECTURE_AND_PLANNING.md`](../KISHAAN_ARCHITECTURE_AND_PLANNING.md)

## Section 14 Layout Reconciliation
Section 14 of `KISHAAN_ARCHITECTURE_AND_PLANNING.md` illustrated `docs/KISHAAN_ARCHITECTURE_AND_PLANNING.md`. In the live repository, `KISHAAN_ARCHITECTURE_AND_PLANNING.md` is canonically maintained at the **repository root** (`C:\dev\KISHAAN\KISHAAN_ARCHITECTURE_AND_PLANNING.md`) because all milestone prompts and tooling reference it there.

To avoid duplicating the master specification (which would risk divergence), `docs/` holds:
- [`docs/adr/`](./adr/) — Architecture Decision Records
- [`docs/api/`](./api/) — Exported OpenAPI 3.1 schema (`openapi.json`)
- Milestone verification and remediation reports (`P0_INDEPENDENT_VERIFICATION_REPORT.md`, `P1_REMEDIATION_REPORT.md`, `P2_REMEDIATION_REPORT.md`)
- This pointer file reconciling Section 14's `docs/` reference with the canonical root document.
