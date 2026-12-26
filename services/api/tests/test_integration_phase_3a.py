"""Live PostgreSQL + PostGIS Phase 3A integration tests (no SQLite/mocks)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import delete, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import command
from app.core.config import get_settings
from app.core.database import dispose_engine, get_session_factory
from app.core.errors import ConflictError, DomainValidationError, UnsupportedUnitError
from app.core.uow import AsyncUnitOfWork
from app.modules.properties.application.land_unit_service import LandMeasurementService
from app.modules.properties.application.lgd_seeder import (
    LgdDatasetPayload,
    LgdDistrictInput,
    LgdSeederService,
    LgdSubdistrictInput,
    LgdVillageInput,
)
from app.modules.properties.infrastructure.geo_repository import GeoRepository
from app.modules.properties.infrastructure.land_unit_repository import LandUnitRepository
from app.modules.properties.infrastructure.models import (
    GeoDistrict,
    GeoState,
    GeoSubdistrict,
    GeoVillage,
    LandMeasurement,
)

# Official Ministry of Panchayati Raj LGD codes used ONLY during isolated test execution
# (cleaned up in fixture teardown so DB reverts cleanly to canonical 36-state baseline).
_OFFICIAL_PUNE_LGD = 490
_OFFICIAL_LUCKNOW_LGD = 162
_OFFICIAL_HAVELI_LGD = 4193
_OFFICIAL_LONI_KALBHOR_LGD = 556315
_OFFICIAL_WAGHOLI_LGD = 556327
_ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


@pytest.fixture
async def clean_test_lgd_rows() -> AsyncIterator[None]:
    """Ensure Phase 3A integration tests leave geo_districts/subdistricts/villages clean."""
    test_dist_codes = {f"IN-LGD-D-{_OFFICIAL_PUNE_LGD}", f"IN-LGD-D-{_OFFICIAL_LUCKNOW_LGD}"}
    test_sub_codes = {f"IN-LGD-SD-{_OFFICIAL_HAVELI_LGD}"}
    test_vil_codes = {
        f"IN-LGD-V-{_OFFICIAL_LONI_KALBHOR_LGD}",
        f"IN-LGD-V-{_OFFICIAL_WAGHOLI_LGD}",
    }

    async def _cleanup() -> None:
        async with AsyncUnitOfWork(get_session_factory()) as uow:
            await uow.execute(
                delete(GeoVillage).where(GeoVillage.village_code.in_(test_vil_codes))
            )
            await uow.execute(
                delete(GeoSubdistrict).where(
                    GeoSubdistrict.subdistrict_code.in_(test_sub_codes)
                )
            )
            await uow.execute(
                delete(GeoDistrict).where(GeoDistrict.district_code.in_(test_dist_codes))
            )
            await uow.commit()

    await _cleanup()
    yield
    await _cleanup()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_phase_3a_schema_36_states_and_gist_indexes() -> None:
    """Verify PostgreSQL 16 + PostGIS 3.4 schema, 36 states/UTs, and GiST indexes."""
    settings = get_settings()
    assert settings.database_url.startswith("postgresql+asyncpg://")

    async with AsyncUnitOfWork(get_session_factory()) as uow:
        repo = GeoRepository(uow.repo_session)
        states = await repo.list_states(active_only=False)
        assert len(states) == 36
        assert sum(1 for s in states if s.entity_type == "state") == 28
        assert sum(1 for s in states if s.entity_type == "union_territory") == 8

        index_rows = (
            await uow.execute(
                text(
                    "SELECT tablename, indexname, indexdef "
                    "FROM pg_indexes "
                    "WHERE tablename IN "
                    "('geo_states', 'geo_districts', 'geo_subdistricts', 'geo_villages') "
                    "AND indexdef ILIKE '%USING gist%'"
                )
            )
        ).all()
        indexed_tables = {row[0] for row in index_rows}
        assert indexed_tables == {
            "geo_states",
            "geo_districts",
            "geo_subdistricts",
            "geo_villages",
        }


@pytest.mark.integration
@pytest.mark.asyncio
async def test_alembic_0002_downgrade_and_upgrade_roundtrip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run Alembic 0001->0002->0001->0002 inside a dedicated isolated temporary database."""
    base_url = make_url(get_settings().database_url)
    temp_db = f"kishaan_mig_iso_{uuid.uuid4().hex[:8]}"
    admin_url = base_url.set(database="postgres")
    isolated_url = base_url.set(database=temp_db)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{temp_db}"'))

        monkeypatch.setenv("DATABASE_URL", isolated_url.render_as_string(hide_password=False))
        get_settings.cache_clear()
        await dispose_engine()

        cfg = Config(str(_ALEMBIC_INI))

        # Upgrade empty isolated DB -> head (20261213_0002)
        await asyncio.to_thread(command.upgrade, cfg, "head")
        iso_engine = create_async_engine(isolated_url)
        try:
            async with iso_engine.connect() as conn:
                state_count = await conn.scalar(select(func.count()).select_from(GeoState))
                unit_count = await conn.scalar(select(func.count()).select_from(LandMeasurement))
                assert state_count == 36
                assert unit_count == 34
        finally:
            await iso_engine.dispose()

        # Downgrade isolated DB -> 20261213_0001 and verify tables removed cleanly
        await asyncio.to_thread(command.downgrade, cfg, "20261213_0001")
        iso_engine = create_async_engine(isolated_url)
        try:
            async with iso_engine.connect() as conn:
                tables = set(
                    (
                        await conn.scalars(
                            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                        )
                    ).all()
                )
                assert "geo_states" not in tables
                assert "land_measurements" not in tables
        finally:
            await iso_engine.dispose()

        # Re-upgrade isolated DB -> head and verify seeds restored deterministically
        await asyncio.to_thread(command.upgrade, cfg, "head")
        iso_engine = create_async_engine(isolated_url)
        try:
            async with iso_engine.connect() as conn:
                assert await conn.scalar(select(func.count()).select_from(GeoState)) == 36
                assert await conn.scalar(select(func.count()).select_from(LandMeasurement)) == 34
        finally:
            await iso_engine.dispose()
    finally:
        await dispose_engine()
        get_settings.cache_clear()
        async with admin_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": temp_db},
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{temp_db}"'))
        await admin_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_uow_live_postgres_commit_rollback_and_savepoint_recovery(
    clean_test_lgd_rows: None,
) -> None:
    """Exercise AsyncUnitOfWork against real PostgreSQL transactions & IntegrityError."""
    del clean_test_lgd_rows
    factory = get_session_factory()

    with pytest.raises(RuntimeError, match="abort-pg"):
        async with AsyncUnitOfWork(factory) as uow:
            repo = GeoRepository(uow.repo_session)
            await repo.add_district(
                GeoDistrict(
                    district_code=f"IN-LGD-D-{_OFFICIAL_LUCKNOW_LGD}",
                    state_code="IN-UP",
                    lgd_code=_OFFICIAL_LUCKNOW_LGD,
                    name_en="Lucknow",
                    source_reference="lgdirectory.gov.in",
                )
            )
            raise RuntimeError("abort-pg")

    async with AsyncUnitOfWork(factory) as check_uow:
        check_repo = GeoRepository(check_uow.repo_session)
        assert await check_repo.get_district_by_lgd(_OFFICIAL_LUCKNOW_LGD) is None

    async with AsyncUnitOfWork(factory) as uow:
        repo = GeoRepository(uow.repo_session)
        await repo.add_district(
            GeoDistrict(
                district_code=f"IN-LGD-D-{_OFFICIAL_PUNE_LGD}",
                state_code="IN-MH",
                lgd_code=_OFFICIAL_PUNE_LGD,
                name_en="Pune",
                source_reference="lgdirectory.gov.in",
            )
        )
        with pytest.raises(ConflictError):
            async with uow.begin_nested():
                await repo.add_district(
                    GeoDistrict(
                        district_code="IN-LGD-D-DUP-TEST",
                        state_code="IN-MH",
                        lgd_code=_OFFICIAL_PUNE_LGD,
                        name_en="Pune Duplicate",
                        source_reference="lgdirectory.gov.in",
                    )
                )
        await uow.commit()

    async with AsyncUnitOfWork(factory) as verify_uow:
        verify_repo = GeoRepository(verify_uow.repo_session)
        pune = await verify_repo.get_district_by_lgd(_OFFICIAL_PUNE_LGD)
        assert pune is not None
        assert pune.name_en == "Pune"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_geographic_constraints_composite_fk_and_spatial_search(
    clean_test_lgd_rows: None,
) -> None:
    """Verify India bbox CHECK, composite state FK, and PostGIS constraints."""
    del clean_test_lgd_rows
    factory = get_session_factory()

    async with AsyncUnitOfWork(factory) as uow:
        repo = GeoRepository(uow.repo_session)
        await repo.add_district(
            GeoDistrict(
                district_code=f"IN-LGD-D-{_OFFICIAL_PUNE_LGD}",
                state_code="IN-MH",
                lgd_code=_OFFICIAL_PUNE_LGD,
                name_en="Pune",
                source_reference="lgdirectory.gov.in",
            )
        )
        await uow.commit()

    with pytest.raises(DomainValidationError):
        async with AsyncUnitOfWork(factory) as uow:
            repo = GeoRepository(uow.repo_session)
            await repo.add_subdistrict(
                GeoSubdistrict(
                    subdistrict_code=f"IN-LGD-SD-{_OFFICIAL_HAVELI_LGD}",
                    district_code=f"IN-LGD-D-{_OFFICIAL_PUNE_LGD}",
                    state_code="IN-UP",
                    lgd_code=_OFFICIAL_HAVELI_LGD,
                    local_admin_term="taluka",
                    name_en="Haveli",
                    source_reference="lgdirectory.gov.in",
                )
            )
            await uow.commit()

    with pytest.raises(DomainValidationError):
        async with AsyncUnitOfWork(factory) as uow:
            repo = GeoRepository(uow.repo_session)
            await repo.add_district(
                GeoDistrict(
                    district_code=f"IN-LGD-D-{_OFFICIAL_LUCKNOW_LGD}",
                    state_code="IN-UP",
                    lgd_code=_OFFICIAL_LUCKNOW_LGD,
                    name_en="Lucknow",
                    centroid="SRID=4326;POINT(-0.1278 51.5074)",
                    source_reference="lgdirectory.gov.in",
                )
            )
            await uow.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_lgd_seeder_idempotency_conflict_reconciliation_and_postgis_query(
    clean_test_lgd_rows: None,
) -> None:
    """Verify dry-run, idempotency, localized_names drift, intra-batch reconcile & ST_DWithin."""
    del clean_test_lgd_rows
    factory = get_session_factory()

    # 1. Intra-batch conflict in reconcile mode MUST NOT partially insert conflicted LGD code!
    intra_conflict_reconcile = LgdDatasetPayload(
        source_reference="Ministry of Panchayati Raj LGD (lgdirectory.gov.in)",
        districts=(
            LgdDistrictInput(
                lgd_code=_OFFICIAL_LUCKNOW_LGD,
                state_lgd_code=9,
                name_en="Lucknow",
                localized_names={"hi": "लखनऊ"},
            ),
            LgdDistrictInput(
                lgd_code=_OFFICIAL_LUCKNOW_LGD,
                state_lgd_code=9,
                name_en="Lucknow Conflict",
                localized_names={"hi": "लखनऊ"},
            ),
            LgdDistrictInput(
                lgd_code=_OFFICIAL_PUNE_LGD,
                state_lgd_code=27,
                name_en="Pune",
                localized_names={"mr": "पुणे"},
            ),
        ),
    )
    async with AsyncUnitOfWork(factory) as uow:
        intra_rep = await LgdSeederService(uow).seed(
            intra_conflict_reconcile, conflict_mode="reconcile"
        )
    assert intra_rep.status == "committed_with_reconciliation"
    assert intra_rep.districts.inserted == 1  # Pune ONLY
    assert intra_rep.districts.conflicts == 1
    assert intra_rep.conflicts[0].reason == "intra_batch_conflicting_definition"
    async with AsyncUnitOfWork(factory) as uow:
        geo_repo = GeoRepository(uow.repo_session)
        assert await geo_repo.get_district_by_lgd(_OFFICIAL_PUNE_LGD) is not None
        assert await geo_repo.get_district_by_lgd(_OFFICIAL_LUCKNOW_LGD) is None

    # Clean Pune before full hierarchy test
    async with AsyncUnitOfWork(factory) as uow:
        await uow.execute(
            delete(GeoDistrict).where(GeoDistrict.district_code == f"IN-LGD-D-{_OFFICIAL_PUNE_LGD}")
        )
        await uow.commit()

    official_payload = LgdDatasetPayload(
        source_reference="Ministry of Panchayati Raj LGD (lgdirectory.gov.in)",
        districts=(
            LgdDistrictInput(
                lgd_code=_OFFICIAL_PUNE_LGD,
                state_lgd_code=27,
                name_en="Pune",
                localized_names={"mr": "पुणे"},
            ),
        ),
        subdistricts=(
            LgdSubdistrictInput(
                lgd_code=_OFFICIAL_HAVELI_LGD,
                district_lgd_code=_OFFICIAL_PUNE_LGD,
                state_lgd_code=27,
                name_en="Haveli",
                local_admin_term="taluka",
            ),
        ),
        villages=(
            LgdVillageInput(
                lgd_code=_OFFICIAL_LONI_KALBHOR_LGD,
                subdistrict_lgd_code=_OFFICIAL_HAVELI_LGD,
                district_lgd_code=_OFFICIAL_PUNE_LGD,
                state_lgd_code=27,
                name_en="Loni Kalbhor",
                pincode="412201",
                latitude=18.4864,
                longitude=74.0226,
            ),
            LgdVillageInput(
                lgd_code=_OFFICIAL_WAGHOLI_LGD,
                subdistrict_lgd_code=_OFFICIAL_HAVELI_LGD,
                district_lgd_code=_OFFICIAL_PUNE_LGD,
                state_lgd_code=27,
                name_en="Wagholi",
                pincode="412207",
                latitude=18.5793,
                longitude=73.9787,
            ),
        ),
    )

    # 2. Dry run rolls back completely
    async with AsyncUnitOfWork(factory) as uow:
        dry_report = await LgdSeederService(uow).seed(official_payload, dry_run=True)
    assert dry_report.status == "dry_run_rolled_back"
    assert dry_report.villages.inserted == 2
    async with AsyncUnitOfWork(factory) as uow:
        assert await GeoRepository(uow.repo_session).get_district_by_lgd(_OFFICIAL_PUNE_LGD) is None

    # 3. Seed Run 1 + Run 2 idempotency
    async with AsyncUnitOfWork(factory) as uow:
        run1 = await LgdSeederService(uow).seed(official_payload)
    assert run1.status == "committed"
    assert run1.districts.inserted == 1
    assert run1.subdistricts.inserted == 1
    assert run1.villages.inserted == 2

    async with AsyncUnitOfWork(factory) as uow:
        run2 = await LgdSeederService(uow).seed(official_payload)
    assert run2.status == "committed"
    assert run2.districts.unchanged == 1 and run2.districts.inserted == 0
    assert run2.subdistricts.unchanged == 1 and run2.subdistricts.inserted == 0
    assert run2.villages.unchanged == 2 and run2.villages.inserted == 0

    # 4. localized_names-only drift MUST be caught as conflict, never silently unchanged
    localized_drift_payload = LgdDatasetPayload(
        source_reference="lgdirectory.gov.in localized update",
        districts=(
            LgdDistrictInput(
                lgd_code=_OFFICIAL_PUNE_LGD,
                state_lgd_code=27,
                name_en="Pune",
                localized_names={"mr": "पुणे शहर"},
            ),
        ),
    )
    async with AsyncUnitOfWork(factory) as uow:
        loc_rep = await LgdSeederService(uow).seed(localized_drift_payload, conflict_mode="strict")
    assert loc_rep.status == "rolled_back_on_conflicts"
    assert len(loc_rep.conflicts) == 1
    assert loc_rep.conflicts[0].existing_values["localized_names"] == {"mr": "पुणे"}
    assert loc_rep.conflicts[0].incoming_values["localized_names"] == {"mr": "पुणे शहर"}

    # 5. PostGIS ST_DWithin spatial query
    async with AsyncUnitOfWork(factory) as uow:
        nearby = await GeoRepository(uow.repo_session).find_villages_within_radius(
            lat=18.4900,
            lon=74.0200,
            radius_meters=15_000.0,
        )
        assert len(nearby) == 2
        assert nearby[0][0].village_code == f"IN-LGD-V-{_OFFICIAL_LONI_KALBHOR_LGD}"
        assert nearby[0][1] < nearby[1][1]

    # 6. Strict vs Reconcile on existing record mismatch
    conflicting_payload = LgdDatasetPayload(
        source_reference="Unverified Alternate Feed",
        districts=(
            LgdDistrictInput(lgd_code=_OFFICIAL_LUCKNOW_LGD, state_lgd_code=9, name_en="Lucknow"),
            LgdDistrictInput(
                lgd_code=_OFFICIAL_PUNE_LGD,
                state_lgd_code=27,
                name_en="Pune Renamed Conflict",
                localized_names={"mr": "पुणे"},
            ),
        ),
    )
    async with AsyncUnitOfWork(factory) as uow:
        strict_conflict = await LgdSeederService(uow).seed(
            conflicting_payload, conflict_mode="strict"
        )
    assert strict_conflict.status == "rolled_back_on_conflicts"
    async with AsyncUnitOfWork(factory) as uow:
        assert (
            await GeoRepository(uow.repo_session).get_district_by_lgd(_OFFICIAL_LUCKNOW_LGD)
            is None
        )

    async with AsyncUnitOfWork(factory) as uow:
        reconcile_report = await LgdSeederService(uow).seed(
            conflicting_payload, conflict_mode="reconcile"
        )
    assert reconcile_report.status == "committed_with_reconciliation"
    assert reconcile_report.districts.inserted == 1
    assert reconcile_report.districts.conflicts == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_db_backed_land_measurement_service_and_unique_scope() -> None:
    """Verify LandMeasurementService reads PG data & functional unique index blocks duplicates."""
    factory = get_session_factory()
    async with AsyncUnitOfWork(factory) as uow:
        svc = LandMeasurementService(uow)
        maharashtra_acre = await svc.convert("40", "guntha", "acre", state_code="IN-MH")
        assert maharashtra_acre.output_value == Decimal("1.000000")

        up_acre = await svc.convert("1", "pucca_bigha", "acre", state_code="IN-UP")
        assert up_acre.output_value == Decimal("0.625000")

        with pytest.raises(UnsupportedUnitError):
            await svc.convert("2", "bigha", "acre")

        # Confirm functional unique index exists in pg_indexes
        idx_def = (
            await uow.execute(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE tablename = 'land_measurements' "
                    "AND indexname = 'uq_land_measurements_unit_scope'"
                )
            )
        ).scalar_one_or_none()
        assert isinstance(idx_def, str) and "UNIQUE INDEX" in idx_def

    # Duplicate GLOBAL scope (state_code=None, district_code=None) must fail with ConflictError
    with pytest.raises(ConflictError):
        async with AsyncUnitOfWork(factory) as uow:
            repo = LandUnitRepository(uow.repo_session)
            await repo.add_definition(
                LandMeasurement(
                    unit_code="acre",
                    display_name="Duplicate Global Acre",
                    state_code=None,
                    district_code=None,
                    sq_meters_factor=Decimal("4046.856422400"),
                    source_reference="Duplicate Test",
                )
            )
            await uow.commit()

    # Duplicate STATE scope (state_code='IN-MH', district_code=None) must fail with ConflictError
    with pytest.raises(ConflictError):
        async with AsyncUnitOfWork(factory) as uow:
            repo = LandUnitRepository(uow.repo_session)
            await repo.add_definition(
                LandMeasurement(
                    unit_code="guntha",
                    display_name="Duplicate MH Guntha",
                    state_code="IN-MH",
                    district_code=None,
                    sq_meters_factor=Decimal("101.171410560"),
                    source_reference="Duplicate Test",
                )
            )
            await uow.commit()
