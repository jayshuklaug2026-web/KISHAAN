"""Provenance-strict CLI seeder for official ICAR/eNAM/IMD/government agricultural datasets.

This script intentionally embeds ZERO synthetic agricultural rows. Every ingested JSON
bundle must carry explicit non-empty `source_reference` / `data_source` attribution.

Currently supported input tables:
- `agricultural_crops` via `--crops-json` (requires `--source` and per-row attribution).

Pending external datasets (loaders intentionally deferred until licensed official feeds arrive):
- `crop_requirements` (ICAR soil/climate requirements)
- `state_crop_calendars` (State/District sowing and harvesting calendars)
- `mandi_markets` and `mandi_price_snapshots` (eNAM / Agmarknet feeds)
- `weather_observations_forecasts` (IMD / GKMS feeds)
- `agri_schemes` (Central / State official scheme registry)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core.database import dispose_engine
from app.core.errors import DomainValidationError
from app.core.uow import AsyncUnitOfWork, SqlAlchemyUnitOfWork
from app.modules.agricultural.infrastructure.models import AgriculturalCrop


@dataclass(slots=True)
class AgriSeedReport:
    """Summary of provenance-validated agricultural reference ingestion."""

    source_reference: str
    crops_inserted: int = 0
    crops_skipped_existing: int = 0


def validate_provenance_records(
    records: list[dict[str, Any]],
    *,
    default_source_reference: str,
) -> list[dict[str, Any]]:
    """Reject empty source/provenance attribution before writing any agricultural row."""
    cleaned_default = default_source_reference.strip()
    if len(cleaned_default) < 5:
        raise DomainValidationError("Mandatory --source reference must be at least 5 characters.")

    validated: list[dict[str, Any]] = []
    for idx, item in enumerate(records):
        data_source = str(item.get("data_source") or "").strip()
        src_ref = str(item.get("source_reference") or cleaned_default).strip()
        if not data_source or not src_ref:
            raise DomainValidationError(
                f"Agricultural record index {idx} lacks mandatory data_source/source_reference."
            )
        crop_code = str(item.get("crop_code") or "").strip()
        common_name_en = str(item.get("common_name_en") or "").strip()
        crop_category = str(item.get("crop_category") or "").strip()
        if not crop_code or not common_name_en or not crop_category:
            raise DomainValidationError(
                f"Agricultural crop record index {idx} missing crop_code/name/category."
            )
        validated.append(
            {
                **item,
                "crop_code": crop_code,
                "common_name_en": common_name_en,
                "crop_category": crop_category,
                "data_source": data_source,
                "source_reference": src_ref,
            }
        )
    return validated


async def seed_verified_crops(
    records: list[dict[str, Any]],
    *,
    default_source_reference: str,
    uow_factory: type[SqlAlchemyUnitOfWork] | Any = AsyncUnitOfWork,
) -> AgriSeedReport:
    """Idempotently ingest verified crop records inside AsyncUnitOfWork."""
    validated = validate_provenance_records(
        records,
        default_source_reference=default_source_reference,
    )
    report = AgriSeedReport(source_reference=default_source_reference.strip())
    async with uow_factory() as uow:
        for row in validated:
            async with uow.begin_nested():
                existing = await uow.repo_session.scalar(
                    select(AgriculturalCrop).where(
                        AgriculturalCrop.crop_code == row["crop_code"]
                    )
                )
                if existing is not None:
                    report.crops_skipped_existing += 1
                    continue
                uow.repo_session.add(
                    AgriculturalCrop(
                        id=uuid.uuid4(),
                        crop_code=row["crop_code"],
                        common_name_en=row["common_name_en"],
                        localized_names_json=dict(row.get("localized_names_json") or {}),
                        crop_category=row["crop_category"],
                        primary_seasons=list(row.get("primary_seasons") or []),
                        data_source=row["data_source"],
                        source_reference=row["source_reference"],
                        is_verified=bool(row.get("is_verified", True)),
                    )
                )
                report.crops_inserted += 1
        await uow.commit()
    return report


async def _run_cli(raw: list[dict[str, Any]], source_reference: str) -> AgriSeedReport:
    try:
        return await seed_verified_crops(raw, default_source_reference=source_reference)
    finally:
        await dispose_engine()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Idempotently load verified official agricultural reference datasets "
            "(currently supports `agricultural_crops` via `--crops-json`; remaining 6 agri "
            "reference tables await licensed ICAR/eNAM/IMD/government source feeds)."
        )
    )
    parser.add_argument(
        "--source",
        required=True,
        help="Official institutional attribution (e.g., ICAR Package of Practices / eNAM).",
    )
    parser.add_argument("--crops-json", required=True, help="Path to verified crops JSON file.")
    args = parser.parse_args()
    raw = json.loads(Path(args.crops_json).read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise DomainValidationError("crops-json must decode to a JSON list of crop objects.")
    report = asyncio.run(_run_cli(raw, args.source))
    print(
        json.dumps(
            {
                "source_reference": report.source_reference,
                "crops_inserted": report.crops_inserted,
                "crops_skipped_existing": report.crops_skipped_existing,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
