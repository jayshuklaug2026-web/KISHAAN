"""Idempotent Local Government Directory (LGD) data seeder with reconciliation.

Strictly requires official external/caller-supplied LGD records and source attribution.
Never fabricates missing districts, subdistricts, villages, or codes, and never
silently discards or partially persists conflicting records.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.errors import DomainValidationError, KishaanError
from app.core.logging import get_logger
from app.core.uow import AbstractUnitOfWork
from app.modules.properties.domain.geo import (
    INDIA_PINCODE_PATTERN,
    VALID_LOCAL_ADMIN_TERMS,
    VALID_LOCALITY_TYPES,
    format_point_wkt,
    validate_india_coordinates,
)
from app.modules.properties.infrastructure.geo_repository import GeoRepository
from app.modules.properties.infrastructure.models import (
    GeoDistrict,
    GeoSubdistrict,
    GeoVillage,
)

logger = get_logger(__name__)

ConflictMode = Literal["strict", "reconcile"]


@dataclass(frozen=True, slots=True)
class LgdDistrictInput:
    """Validated structural input for an official LGD district row."""

    lgd_code: int
    state_lgd_code: int
    name_en: str
    agro_climatic_zone: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    localized_names: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LgdSubdistrictInput:
    """Validated structural input for an official LGD subdistrict row."""

    lgd_code: int
    district_lgd_code: int
    state_lgd_code: int
    name_en: str
    local_admin_term: str = "tehsil"
    latitude: float | None = None
    longitude: float | None = None
    localized_names: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LgdVillageInput:
    """Validated structural input for an official LGD village/town/urban locality row."""

    lgd_code: int
    subdistrict_lgd_code: int
    district_lgd_code: int
    state_lgd_code: int
    name_en: str
    locality_type: str = "village"
    pincode: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    localized_names: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LgdDatasetPayload:
    """Caller-supplied official LGD batch accompanied by mandatory provenance metadata."""

    source_reference: str
    input_sha256: str = ""
    districts: tuple[LgdDistrictInput, ...] = ()
    subdistricts: tuple[LgdSubdistrictInput, ...] = ()
    villages: tuple[LgdVillageInput, ...] = ()


class LgdConflictRecord(BaseModel):
    """Explicit reconciliation record capturing conflicting existing vs incoming LGD data."""

    entity_type: Literal["district", "subdistrict", "village"]
    lgd_code: int
    row_number: int
    reason: str
    existing_values: dict[str, Any]
    incoming_values: dict[str, Any]


class LgdValidationErrorRecord(BaseModel):
    """Explicit validation failure for an invalid LGD input row."""

    entity_type: Literal["district", "subdistrict", "village"]
    row_number: int
    lgd_code: int | None
    reason: str


class LgdEntitySummary(BaseModel):
    """Import counters for one administrative hierarchy level."""

    processed: int = 0
    inserted: int = 0
    unchanged: int = 0
    duplicates_in_input: int = 0
    conflicts: int = 0
    validation_errors: int = 0


class LgdImportReport(BaseModel):
    """Auditable import & reconciliation report emitted by every seeder run."""

    status: Literal[
        "committed",
        "committed_with_reconciliation",
        "rolled_back_on_conflicts",
        "dry_run_rolled_back",
    ]
    conflict_mode: ConflictMode
    dry_run: bool
    source_reference: str
    input_sha256: str
    districts: LgdEntitySummary = Field(default_factory=LgdEntitySummary)
    subdistricts: LgdEntitySummary = Field(default_factory=LgdEntitySummary)
    villages: LgdEntitySummary = Field(default_factory=LgdEntitySummary)
    conflicts: list[LgdConflictRecord] = Field(default_factory=list)
    validation_errors: list[LgdValidationErrorRecord] = Field(default_factory=list)
    database_counts_after: dict[str, int] = Field(default_factory=dict)


def _normalize_localized_names(localized: dict[str, str]) -> dict[str, str]:
    return {
        str(k).strip(): str(v).strip()
        for k, v in sorted(localized.items())
        if str(k).strip() and str(v).strip()
    }


def _canonical_checksum(data: dict[str, Any]) -> str:
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def _parse_int(raw: Any, field_name: str) -> int:
    if isinstance(raw, bool):
        raise ValueError(f"{field_name} must be an integer")
    return int(str(raw).strip())


def _parse_optional_float(raw: Any) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    val = float(text)
    if not math.isfinite(val):
        raise ValueError("Coordinate must be finite")
    return val


def _parse_localized_json(raw: Any) -> dict[str, str]:
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    decoded = json.loads(str(raw))
    if not isinstance(decoded, dict):
        raise ValueError("localized_names must be a JSON object")
    return {str(k): str(v) for k, v in decoded.items()}


def _read_structured_rows(path: Path) -> tuple[list[dict[str, Any]], str]:
    raw_bytes = path.read_bytes()
    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    suffix = path.suffix.lower()
    if suffix == ".json":
        parsed = json.loads(raw_bytes.decode("utf-8-sig"))
        if not isinstance(parsed, list):
            raise DomainValidationError(f"LGD JSON file {path.name} must contain a JSON array.")
        return [dict(item) for item in parsed], file_hash
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            return [dict(row) for row in reader], file_hash
    raise DomainValidationError(f"Unsupported LGD file format '{path.suffix}'; use .csv or .json.")


def load_lgd_dataset_from_files(
    *,
    source_reference: str,
    districts_path: Path | None = None,
    subdistricts_path: Path | None = None,
    villages_path: Path | None = None,
) -> LgdDatasetPayload:
    """Load and hash caller-provided official LGD CSV/JSON files with zero synthetic generation."""
    cleaned_source = source_reference.strip()
    if not cleaned_source:
        raise DomainValidationError("source_reference is mandatory for LGD ingestion.")

    hasher = hashlib.sha256()
    districts: list[LgdDistrictInput] = []
    subdistricts: list[LgdSubdistrictInput] = []
    villages: list[LgdVillageInput] = []

    if districts_path is not None:
        rows, digest = _read_structured_rows(districts_path)
        hasher.update(digest.encode("ascii"))
        for row in rows:
            districts.append(
                LgdDistrictInput(
                    lgd_code=_parse_int(row["lgd_code"], "lgd_code"),
                    state_lgd_code=_parse_int(row["state_lgd_code"], "state_lgd_code"),
                    name_en=str(row["name_en"]),
                    agro_climatic_zone=(
                        str(row["agro_climatic_zone"]).strip() or None
                        if row.get("agro_climatic_zone") is not None
                        else None
                    ),
                    latitude=_parse_optional_float(row.get("latitude")),
                    longitude=_parse_optional_float(row.get("longitude")),
                    localized_names=_parse_localized_json(row.get("localized_names")),
                )
            )

    if subdistricts_path is not None:
        rows, digest = _read_structured_rows(subdistricts_path)
        hasher.update(digest.encode("ascii"))
        for row in rows:
            subdistricts.append(
                LgdSubdistrictInput(
                    lgd_code=_parse_int(row["lgd_code"], "lgd_code"),
                    district_lgd_code=_parse_int(row["district_lgd_code"], "district_lgd_code"),
                    state_lgd_code=_parse_int(row["state_lgd_code"], "state_lgd_code"),
                    name_en=str(row["name_en"]),
                    local_admin_term=str(row.get("local_admin_term") or "tehsil").strip().lower(),
                    latitude=_parse_optional_float(row.get("latitude")),
                    longitude=_parse_optional_float(row.get("longitude")),
                    localized_names=_parse_localized_json(row.get("localized_names")),
                )
            )

    if villages_path is not None:
        rows, digest = _read_structured_rows(villages_path)
        hasher.update(digest.encode("ascii"))
        for row in rows:
            raw_pin = row.get("pincode")
            villages.append(
                LgdVillageInput(
                    lgd_code=_parse_int(row["lgd_code"], "lgd_code"),
                    subdistrict_lgd_code=_parse_int(
                        row["subdistrict_lgd_code"], "subdistrict_lgd_code"
                    ),
                    district_lgd_code=_parse_int(row["district_lgd_code"], "district_lgd_code"),
                    state_lgd_code=_parse_int(row["state_lgd_code"], "state_lgd_code"),
                    name_en=str(row["name_en"]),
                    locality_type=str(row.get("locality_type") or "village").strip().lower(),
                    pincode=str(raw_pin).strip() or None if raw_pin is not None else None,
                    latitude=_parse_optional_float(row.get("latitude")),
                    longitude=_parse_optional_float(row.get("longitude")),
                    localized_names=_parse_localized_json(row.get("localized_names")),
                )
            )

    return LgdDatasetPayload(
        source_reference=cleaned_source,
        input_sha256=hasher.hexdigest(),
        districts=tuple(districts),
        subdistricts=tuple(subdistricts),
        villages=tuple(villages),
    )


def _validate_coordinates_pair(lat: float | None, lon: float | None) -> str | None:
    if (lat is None) != (lon is None):
        raise ValueError("latitude and longitude must both be provided or both omitted.")
    if lat is not None and lon is not None:
        if not (math.isfinite(lat) and math.isfinite(lon)):
            raise ValueError("Coordinates must be finite numbers.")
        if not validate_india_coordinates(lat, lon):
            raise ValueError(f"Coordinates ({lat}, {lon}) fall outside India WGS84 bounds.")
        return format_point_wkt(lat, lon)
    return None


@dataclass(slots=True)
class _PreparedCandidate:
    row_number: int
    lgd_code: int
    canonical: dict[str, Any]
    checksum: str
    normalized_localized: dict[str, str]
    wkt: str | None
    extra: dict[str, Any]


class LgdSeederService:
    """Idempotent transaction-safe seeder and reconciler for official LGD records."""

    def __init__(self, uow: AbstractUnitOfWork) -> None:
        self._uow = uow

    async def seed(
        self,
        payload: LgdDatasetPayload,
        *,
        conflict_mode: ConflictMode = "strict",
        dry_run: bool = False,
    ) -> LgdImportReport:
        """Validate, reconcile, and idempotently ingest an LGD batch inside AsyncUnitOfWork."""
        source_ref = payload.source_reference.strip()
        if not source_ref:
            raise DomainValidationError("source_reference must not be empty.")

        input_hash = payload.input_sha256 or _canonical_checksum(
            {
                "districts": [d.lgd_code for d in payload.districts],
                "subdistricts": [s.lgd_code for s in payload.subdistricts],
                "villages": [v.lgd_code for v in payload.villages],
            }
        )

        report = LgdImportReport(
            status="committed",
            conflict_mode=conflict_mode,
            dry_run=dry_run,
            source_reference=source_ref,
            input_sha256=input_hash,
        )

        repo = GeoRepository(self._uow.repo_session)
        states = await repo.list_states(active_only=False)
        state_by_lgd = {s.lgd_code: s for s in states}
        if len(state_by_lgd) < 36:
            raise DomainValidationError(
                "geo_states must contain all 36 official jurisdictions before seeding "
                f"(found {len(state_by_lgd)})."
            )

        await self._ingest_districts(
            repo=repo,
            rows=payload.districts,
            state_by_lgd=state_by_lgd,
            source_ref=source_ref,
            conflict_mode=conflict_mode,
            report=report,
        )
        await self._ingest_subdistricts(
            repo=repo,
            rows=payload.subdistricts,
            state_by_lgd=state_by_lgd,
            source_ref=source_ref,
            conflict_mode=conflict_mode,
            report=report,
        )
        await self._ingest_villages(
            repo=repo,
            rows=payload.villages,
            state_by_lgd=state_by_lgd,
            source_ref=source_ref,
            conflict_mode=conflict_mode,
            report=report,
        )

        has_anomalies = bool(report.conflicts or report.validation_errors)
        if dry_run:
            await self._uow.rollback()
            report.status = "dry_run_rolled_back"
        elif has_anomalies and conflict_mode == "strict":
            await self._uow.rollback()
            report.status = "rolled_back_on_conflicts"
        else:
            await self._uow.commit()
            report.status = "committed_with_reconciliation" if has_anomalies else "committed"

        logger.info(
            "lgd_seed_completed",
            status=report.status,
            source_reference=source_ref,
            districts_inserted=report.districts.inserted,
            subdistricts_inserted=report.subdistricts.inserted,
            villages_inserted=report.villages.inserted,
            conflicts=len(report.conflicts),
            validation_errors=len(report.validation_errors),
        )
        return report

    def _dedupe_and_quarantine_batch(
        self,
        candidates: list[_PreparedCandidate],
        *,
        entity_type: Literal["district", "subdistrict", "village"],
        summary: LgdEntitySummary,
        report: LgdImportReport,
    ) -> list[_PreparedCandidate]:
        """Two-pass filter ensuring conflicting batch LGD codes never partially insert."""
        first_by_code: dict[int, _PreparedCandidate] = {}
        conflicted_codes: set[int] = set()
        unique_order: list[int] = []

        for item in candidates:
            existing = first_by_code.get(item.lgd_code)
            if existing is None:
                first_by_code[item.lgd_code] = item
                unique_order.append(item.lgd_code)
            elif existing.checksum == item.checksum:
                summary.duplicates_in_input += 1
            else:
                conflicted_codes.add(item.lgd_code)
                summary.conflicts += 1
                report.conflicts.append(
                    LgdConflictRecord(
                        entity_type=entity_type,
                        lgd_code=item.lgd_code,
                        row_number=item.row_number,
                        reason="intra_batch_conflicting_definition",
                        existing_values=existing.canonical,
                        incoming_values=item.canonical,
                    )
                )

        return [first_by_code[code] for code in unique_order if code not in conflicted_codes]

    async def _ingest_districts(
        self,
        *,
        repo: GeoRepository,
        rows: tuple[LgdDistrictInput, ...],
        state_by_lgd: dict[int, Any],
        source_ref: str,
        conflict_mode: ConflictMode,
        report: LgdImportReport,
    ) -> None:
        raw_candidates: list[_PreparedCandidate] = []
        for idx, row in enumerate(rows, start=1):
            report.districts.processed += 1
            name = row.name_en.strip()
            try:
                if row.lgd_code <= 0 or not name:
                    raise ValueError("lgd_code must be positive and name_en non-empty.")
                state = state_by_lgd.get(row.state_lgd_code)
                if state is None:
                    raise ValueError(f"Unknown state_lgd_code={row.state_lgd_code}.")
                wkt = _validate_coordinates_pair(row.latitude, row.longitude)
            except ValueError as exc:
                report.districts.validation_errors += 1
                report.validation_errors.append(
                    LgdValidationErrorRecord(
                        entity_type="district",
                        row_number=idx,
                        lgd_code=row.lgd_code,
                        reason=str(exc),
                    )
                )
                continue

            norm_localized = _normalize_localized_names(row.localized_names)
            canonical: dict[str, Any] = {
                "lgd_code": row.lgd_code,
                "state_code": state.state_code,
                "name_en": name,
                "agro_climatic_zone": row.agro_climatic_zone,
                "centroid": wkt,
                "localized_names": norm_localized,
            }
            raw_candidates.append(
                _PreparedCandidate(
                    row_number=idx,
                    lgd_code=row.lgd_code,
                    canonical=canonical,
                    checksum=_canonical_checksum(canonical),
                    normalized_localized=norm_localized,
                    wkt=wkt,
                    extra={
                        "state_code": state.state_code,
                        "agro_climatic_zone": row.agro_climatic_zone,
                    },
                )
            )

        clean_candidates = self._dedupe_and_quarantine_batch(
            raw_candidates, entity_type="district", summary=report.districts, report=report
        )

        for item in clean_candidates:
            existing = await repo.get_district_by_lgd(item.lgd_code)
            state_code = str(item.extra["state_code"])
            agro_zone = item.extra["agro_climatic_zone"]
            name = str(item.canonical["name_en"])
            if existing is not None:
                existing_localized = _normalize_localized_names(existing.localized_names_json)
                if (
                    existing.state_code == state_code
                    and existing.name_en == name
                    and existing.agro_climatic_zone == agro_zone
                    and existing_localized == item.normalized_localized
                    and (existing.data_checksum is None or existing.data_checksum == item.checksum)
                ):
                    report.districts.unchanged += 1
                else:
                    report.districts.conflicts += 1
                    report.conflicts.append(
                        LgdConflictRecord(
                            entity_type="district",
                            lgd_code=item.lgd_code,
                            row_number=item.row_number,
                            reason="existing_record_mismatch",
                            existing_values={
                                "state_code": existing.state_code,
                                "name_en": existing.name_en,
                                "agro_climatic_zone": existing.agro_climatic_zone,
                                "localized_names": existing_localized,
                                "data_checksum": existing.data_checksum,
                            },
                            incoming_values={**item.canonical, "data_checksum": item.checksum},
                        )
                    )
                continue

            district = GeoDistrict(
                district_code=f"IN-LGD-D-{item.lgd_code}",
                state_code=state_code,
                lgd_code=item.lgd_code,
                name_en=name,
                localized_names_json=item.normalized_localized,
                agro_climatic_zone=agro_zone,
                centroid=item.wkt,
                is_active=True,
                source_reference=source_ref,
                data_checksum=item.checksum,
            )
            await self._insert_with_optional_savepoint(
                insert_coro=lambda d=district: repo.add_district(d),
                summary=report.districts,
                entity_type="district",
                lgd_code=item.lgd_code,
                row_number=item.row_number,
                conflict_mode=conflict_mode,
                report=report,
            )

    async def _ingest_subdistricts(
        self,
        *,
        repo: GeoRepository,
        rows: tuple[LgdSubdistrictInput, ...],
        state_by_lgd: dict[int, Any],
        source_ref: str,
        conflict_mode: ConflictMode,
        report: LgdImportReport,
    ) -> None:
        raw_candidates: list[_PreparedCandidate] = []
        for idx, row in enumerate(rows, start=1):
            report.subdistricts.processed += 1
            name = row.name_en.strip()
            admin_term = row.local_admin_term.strip().lower()
            try:
                if row.lgd_code <= 0 or not name:
                    raise ValueError("lgd_code must be positive and name_en non-empty.")
                if admin_term not in VALID_LOCAL_ADMIN_TERMS:
                    raise ValueError(f"Unsupported local_admin_term='{row.local_admin_term}'.")
                state = state_by_lgd.get(row.state_lgd_code)
                if state is None:
                    raise ValueError(f"Unknown state_lgd_code={row.state_lgd_code}.")
                district = await repo.get_district_by_lgd(row.district_lgd_code)
                if district is None:
                    raise ValueError(
                        f"Missing parent district_lgd_code={row.district_lgd_code}."
                    )
                if district.state_code != state.state_code:
                    raise ValueError(
                        f"Parent district {row.district_lgd_code} belongs to "
                        f"{district.state_code}, not {state.state_code}."
                    )
                wkt = _validate_coordinates_pair(row.latitude, row.longitude)
            except ValueError as exc:
                report.subdistricts.validation_errors += 1
                report.validation_errors.append(
                    LgdValidationErrorRecord(
                        entity_type="subdistrict",
                        row_number=idx,
                        lgd_code=row.lgd_code,
                        reason=str(exc),
                    )
                )
                continue

            norm_localized = _normalize_localized_names(row.localized_names)
            canonical: dict[str, Any] = {
                "lgd_code": row.lgd_code,
                "district_code": district.district_code,
                "state_code": state.state_code,
                "local_admin_term": admin_term,
                "name_en": name,
                "centroid": wkt,
                "localized_names": norm_localized,
            }
            raw_candidates.append(
                _PreparedCandidate(
                    row_number=idx,
                    lgd_code=row.lgd_code,
                    canonical=canonical,
                    checksum=_canonical_checksum(canonical),
                    normalized_localized=norm_localized,
                    wkt=wkt,
                    extra={
                        "district_code": district.district_code,
                        "state_code": state.state_code,
                        "local_admin_term": admin_term,
                    },
                )
            )

        clean_candidates = self._dedupe_and_quarantine_batch(
            raw_candidates, entity_type="subdistrict", summary=report.subdistricts, report=report
        )

        for item in clean_candidates:
            existing = await repo.get_subdistrict_by_lgd(item.lgd_code)
            district_code = str(item.extra["district_code"])
            state_code = str(item.extra["state_code"])
            admin_term = str(item.extra["local_admin_term"])
            name = str(item.canonical["name_en"])
            if existing is not None:
                existing_localized = _normalize_localized_names(existing.localized_names_json)
                if (
                    existing.district_code == district_code
                    and existing.state_code == state_code
                    and existing.name_en == name
                    and existing.local_admin_term == admin_term
                    and existing_localized == item.normalized_localized
                    and (existing.data_checksum is None or existing.data_checksum == item.checksum)
                ):
                    report.subdistricts.unchanged += 1
                else:
                    report.subdistricts.conflicts += 1
                    report.conflicts.append(
                        LgdConflictRecord(
                            entity_type="subdistrict",
                            lgd_code=item.lgd_code,
                            row_number=item.row_number,
                            reason="existing_record_mismatch",
                            existing_values={
                                "district_code": existing.district_code,
                                "state_code": existing.state_code,
                                "local_admin_term": existing.local_admin_term,
                                "name_en": existing.name_en,
                                "localized_names": existing_localized,
                                "data_checksum": existing.data_checksum,
                            },
                            incoming_values={**item.canonical, "data_checksum": item.checksum},
                        )
                    )
                continue

            subdistrict = GeoSubdistrict(
                subdistrict_code=f"IN-LGD-SD-{item.lgd_code}",
                district_code=district_code,
                state_code=state_code,
                lgd_code=item.lgd_code,
                local_admin_term=admin_term,
                name_en=name,
                localized_names_json=item.normalized_localized,
                centroid=item.wkt,
                is_active=True,
                source_reference=source_ref,
                data_checksum=item.checksum,
            )
            await self._insert_with_optional_savepoint(
                insert_coro=lambda sd=subdistrict: repo.add_subdistrict(sd),
                summary=report.subdistricts,
                entity_type="subdistrict",
                lgd_code=item.lgd_code,
                row_number=item.row_number,
                conflict_mode=conflict_mode,
                report=report,
            )

    async def _ingest_villages(
        self,
        *,
        repo: GeoRepository,
        rows: tuple[LgdVillageInput, ...],
        state_by_lgd: dict[int, Any],
        source_ref: str,
        conflict_mode: ConflictMode,
        report: LgdImportReport,
    ) -> None:
        raw_candidates: list[_PreparedCandidate] = []
        for idx, row in enumerate(rows, start=1):
            report.villages.processed += 1
            name = row.name_en.strip()
            loc_type = row.locality_type.strip().lower()
            pincode = row.pincode.strip() if row.pincode else None
            try:
                if row.lgd_code <= 0 or not name:
                    raise ValueError("lgd_code must be positive and name_en non-empty.")
                if loc_type not in VALID_LOCALITY_TYPES:
                    raise ValueError(f"Unsupported locality_type='{row.locality_type}'.")
                if pincode is not None and not INDIA_PINCODE_PATTERN.match(pincode):
                    raise ValueError(f"Invalid Indian pincode '{pincode}'.")
                state = state_by_lgd.get(row.state_lgd_code)
                if state is None:
                    raise ValueError(f"Unknown state_lgd_code={row.state_lgd_code}.")
                district = await repo.get_district_by_lgd(row.district_lgd_code)
                if district is None or district.state_code != state.state_code:
                    raise ValueError(
                        f"Missing or mismatched parent district_lgd_code={row.district_lgd_code}."
                    )
                subdistrict = await repo.get_subdistrict_by_lgd(row.subdistrict_lgd_code)
                if subdistrict is None or subdistrict.district_code != district.district_code:
                    raise ValueError(
                        "Missing or mismatched parent subdistrict_lgd_code="
                        f"{row.subdistrict_lgd_code}."
                    )
                wkt = _validate_coordinates_pair(row.latitude, row.longitude)
            except ValueError as exc:
                report.villages.validation_errors += 1
                report.validation_errors.append(
                    LgdValidationErrorRecord(
                        entity_type="village",
                        row_number=idx,
                        lgd_code=row.lgd_code,
                        reason=str(exc),
                    )
                )
                continue

            norm_localized = _normalize_localized_names(row.localized_names)
            canonical: dict[str, Any] = {
                "lgd_code": row.lgd_code,
                "subdistrict_code": subdistrict.subdistrict_code,
                "district_code": district.district_code,
                "state_code": state.state_code,
                "locality_type": loc_type,
                "pincode": pincode,
                "name_en": name,
                "centroid": wkt,
                "localized_names": norm_localized,
            }
            raw_candidates.append(
                _PreparedCandidate(
                    row_number=idx,
                    lgd_code=row.lgd_code,
                    canonical=canonical,
                    checksum=_canonical_checksum(canonical),
                    normalized_localized=norm_localized,
                    wkt=wkt,
                    extra={
                        "subdistrict_code": subdistrict.subdistrict_code,
                        "district_code": district.district_code,
                        "state_code": state.state_code,
                        "locality_type": loc_type,
                        "pincode": pincode,
                    },
                )
            )

        clean_candidates = self._dedupe_and_quarantine_batch(
            raw_candidates, entity_type="village", summary=report.villages, report=report
        )

        for item in clean_candidates:
            existing = await repo.get_village_by_lgd(item.lgd_code)
            subdistrict_code = str(item.extra["subdistrict_code"])
            district_code = str(item.extra["district_code"])
            state_code = str(item.extra["state_code"])
            loc_type = str(item.extra["locality_type"])
            pincode = item.extra["pincode"]
            name = str(item.canonical["name_en"])
            if existing is not None:
                existing_localized = _normalize_localized_names(existing.localized_names_json)
                if (
                    existing.subdistrict_code == subdistrict_code
                    and existing.district_code == district_code
                    and existing.state_code == state_code
                    and existing.name_en == name
                    and existing.locality_type == loc_type
                    and existing.pincode == pincode
                    and existing_localized == item.normalized_localized
                    and (existing.data_checksum is None or existing.data_checksum == item.checksum)
                ):
                    report.villages.unchanged += 1
                else:
                    report.villages.conflicts += 1
                    report.conflicts.append(
                        LgdConflictRecord(
                            entity_type="village",
                            lgd_code=item.lgd_code,
                            row_number=item.row_number,
                            reason="existing_record_mismatch",
                            existing_values={
                                "subdistrict_code": existing.subdistrict_code,
                                "district_code": existing.district_code,
                                "state_code": existing.state_code,
                                "locality_type": existing.locality_type,
                                "pincode": existing.pincode,
                                "name_en": existing.name_en,
                                "localized_names": existing_localized,
                                "data_checksum": existing.data_checksum,
                            },
                            incoming_values={**item.canonical, "data_checksum": item.checksum},
                        )
                    )
                continue

            village = GeoVillage(
                village_code=f"IN-LGD-V-{item.lgd_code}",
                subdistrict_code=subdistrict_code,
                district_code=district_code,
                state_code=state_code,
                lgd_code=item.lgd_code,
                locality_type=loc_type,
                pincode=pincode,
                name_en=name,
                localized_names_json=item.normalized_localized,
                centroid=item.wkt,
                is_active=True,
                source_reference=source_ref,
                data_checksum=item.checksum,
            )
            await self._insert_with_optional_savepoint(
                insert_coro=lambda v=village: repo.add_village(v),
                summary=report.villages,
                entity_type="village",
                lgd_code=item.lgd_code,
                row_number=item.row_number,
                conflict_mode=conflict_mode,
                report=report,
            )

    async def _insert_with_optional_savepoint(
        self,
        *,
        insert_coro: Any,
        summary: LgdEntitySummary,
        entity_type: Literal["district", "subdistrict", "village"],
        lgd_code: int,
        row_number: int,
        conflict_mode: ConflictMode,
        report: LgdImportReport,
    ) -> None:
        if conflict_mode == "reconcile":
            try:
                async with self._uow.begin_nested():
                    await insert_coro()
                summary.inserted += 1
            except KishaanError as exc:
                summary.conflicts += 1
                report.conflicts.append(
                    LgdConflictRecord(
                        entity_type=entity_type,
                        lgd_code=lgd_code,
                        row_number=row_number,
                        reason=f"db_constraint_savepoint_rollback:{exc.detail}",
                        existing_values={},
                        incoming_values={"lgd_code": lgd_code},
                    )
                )
        else:
            await insert_coro()
            summary.inserted += 1
