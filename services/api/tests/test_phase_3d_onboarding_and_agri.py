"""Unit, security, rollback, and provenance tests for UD-3D-04 & Agricultural Reference API."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.core.database import Base, get_engine
from app.core.errors import DomainValidationError, NotFoundError
from app.core.security import create_access_token
from app.core.uow import AsyncUnitOfWork
from app.modules.admin.infrastructure.models import AdministrativeRecord
from app.modules.agricultural.application.service import AgriculturalReferenceService
from app.modules.agricultural.infrastructure.models import (
    AgriculturalCrop,
    AgriScheme,
    CropRequirement,
    MandiMarket,
    MandiPriceSnapshot,
    StateCropCalendar,
    WeatherObservationForecast,
)
from app.modules.agricultural.infrastructure.repository import AgriculturalRepository
from app.modules.auth.infrastructure.models import AuthAuditLog, RefreshToken
from app.modules.notifications.infrastructure.models import OutboxEvent
from app.modules.users.infrastructure.models import (
    CANONICAL_ROLE_CODES,
    Role,
    User,
    UserProfile,
    UserRole,
)
from scripts.seed_agri_reference import seed_verified_crops, validate_provenance_records


def _read_migration_0005_head_and_source() -> tuple[str | None, str | tuple[str, ...] | None, str]:
    alembic_ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    script_dir = ScriptDirectory.from_config(Config(str(alembic_ini)))
    rev_0005 = script_dir.get_revision("20261214_0005")
    ancestors = {rev.revision for rev in script_dir.walk_revisions()}
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "20261214_0005_pan_india_agri_reference.py"
    )
    return (
        "20261214_0005" if "20261214_0005" in ancestors else script_dir.get_current_head(),
        rev_0005.down_revision if rev_0005 is not None else None,
        mig_path.read_text(encoding="utf-8"),
    )


async def _init_sqlite_onboarding_schema() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Create Phase 3B + Agri non-PostGIS tables in isolated SQLite DB and seed users/roles."""
    target_tables = [
        Role.__table__,
        User.__table__,
        UserRole.__table__,
        UserProfile.__table__,
        RefreshToken.__table__,
        AuthAuditLog.__table__,
        AdministrativeRecord.__table__,
        OutboxEvent.__table__,
        AgriculturalCrop.__table__,
        CropRequirement.__table__,
    ]
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, target_tables))

    farmer_uid = uuid.uuid4()
    other_uid = uuid.uuid4()
    admin_uid = uuid.uuid4()

    async with AsyncUnitOfWork() as uow:
        for role_code, desc in CANONICAL_ROLE_CODES:
            uow.repo_session.add(Role(role_code=role_code, description=desc))
        uow.repo_session.add(
            User(
                id=farmer_uid,
                phone_e164="+919876500001",
                is_phone_verified=True,
                is_active=True,
            )
        )
        uow.repo_session.add(UserProfile(user_id=farmer_uid, full_name="Ramesh Kumar"))
        uow.repo_session.add(
            UserRole(
                id=uuid.uuid4(),
                user_id=farmer_uid,
                role_code="farmer",
                assigned_by=None,
                assigned_reason="OTP bootstrap default role",
            )
        )
        uow.repo_session.add(
            User(
                id=other_uid,
                phone_e164="+919876500002",
                is_phone_verified=True,
                is_active=True,
            )
        )
        uow.repo_session.add(UserProfile(user_id=other_uid, full_name="Other User"))
        uow.repo_session.add(
            UserRole(
                id=uuid.uuid4(),
                user_id=other_uid,
                role_code="farmer",
                assigned_by=None,
                assigned_reason="OTP bootstrap default role",
            )
        )
        uow.repo_session.add(
            User(
                id=admin_uid,
                email="admin-test@kishaan.in",
                is_phone_verified=True,
                is_active=True,
            )
        )
        uow.repo_session.add(UserProfile(user_id=admin_uid, full_name="Platform Admin"))
        uow.repo_session.add(
            UserRole(
                id=uuid.uuid4(),
                user_id=admin_uid,
                role_code="admin",
                assigned_by=None,
                assigned_reason="Bootstrap admin",
            )
        )
        await uow.commit()
    return farmer_uid, other_uid, admin_uid


def _read_seeder_source() -> str:
    return (
        Path(__file__).resolve().parents[1] / "scripts" / "seed_agri_reference.py"
    ).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_onboarding_role_allowed_transitions_and_audit_trail(
    api_client: AsyncClient,
) -> None:
    """Verify farmer/landowner/business transitions, token_version sync, and audit logs."""
    farmer_uid, _, _ = await _init_sqlite_onboarding_schema()
    tok_v1 = create_access_token(str(farmer_uid), ["farmer"], token_version=1)

    res_land = await api_client.patch(
        "/api/v1/users/me/onboarding-role",
        headers={"Authorization": f"Bearer {tok_v1}", "X-Request-ID": "req-onboard-1"},
        json={"role_code": "landowner"},
    )
    assert res_land.status_code == 200
    assert res_land.json()["roles"] == ["landowner"]

    stale_check = await api_client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {tok_v1}"},
    )
    assert stale_check.status_code == 401

    tok_v2 = create_access_token(str(farmer_uid), ["landowner"], token_version=2)
    res_biz = await api_client.patch(
        "/api/v1/users/me/onboarding-role",
        headers={"Authorization": f"Bearer {tok_v2}", "X-Request-ID": "req-onboard-2"},
        json={"role_code": "business"},
    )
    assert res_biz.status_code == 200
    assert res_biz.json()["roles"] == ["business"]

    tok_v3 = create_access_token(str(farmer_uid), ["business"], token_version=3)
    res_farmer = await api_client.patch(
        "/api/v1/users/me/onboarding-role",
        headers={"Authorization": f"Bearer {tok_v3}", "X-Request-ID": "req-onboard-3"},
        json={"role_code": "farmer"},
    )
    assert res_farmer.status_code == 200
    assert res_farmer.json()["roles"] == ["farmer"]

    async with AsyncUnitOfWork() as check_uow:
        admin_rows = list(
            await check_uow.repo_session.scalars(
                select(AdministrativeRecord)
                .where(AdministrativeRecord.target_id == str(farmer_uid))
                .order_by(AdministrativeRecord.created_at)
            )
        )
        assert len(admin_rows) == 3
        assert all(row.action == "onboarding_role_updated" for row in admin_rows)
        assert admin_rows[0].before_state_json == {
            "user_id": str(farmer_uid),
            "roles": ["farmer"],
        }
        assert admin_rows[0].after_state_json == {
            "user_id": str(farmer_uid),
            "roles": ["landowner"],
        }

        auth_logs = list(
            await check_uow.repo_session.scalars(
                select(AuthAuditLog).where(AuthAuditLog.user_id == farmer_uid)
            )
        )
        assert len(auth_logs) == 3

        outbox_rows = list(
            await check_uow.repo_session.scalars(
                select(OutboxEvent).where(OutboxEvent.aggregate_id == str(farmer_uid))
            )
        )
        assert len(outbox_rows) == 3


def _read_seeder_source() -> str:
    return (
        Path(__file__).resolve().parents[1] / "scripts" / "seed_agri_reference.py"
    ).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_onboarding_role_security_guards_and_admin_regression(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 401 anonymous, 403 verifier/admin, 422 validation, rollback, & admin roles."""
    farmer_uid, other_uid, admin_uid = await _init_sqlite_onboarding_schema()
    user_tok = create_access_token(str(farmer_uid), ["farmer"], token_version=1)

    anon_res = await api_client.patch(
        "/api/v1/users/me/onboarding-role",
        json={"role_code": "business"},
    )
    assert anon_res.status_code == 401

    for privileged in ("verifier", "admin", "ADMIN"):
        forb = await api_client.patch(
            "/api/v1/users/me/onboarding-role",
            headers={"Authorization": f"Bearer {user_tok}"},
            json={"role_code": privileged},
        )
        assert forb.status_code == 403

    unknown_res = await api_client.patch(
        "/api/v1/users/me/onboarding-role",
        headers={"Authorization": f"Bearer {user_tok}"},
        json={"role_code": "superadmin"},
    )
    assert unknown_res.status_code == 422

    extra_res = await api_client.patch(
        "/api/v1/users/me/onboarding-role",
        headers={"Authorization": f"Bearer {user_tok}"},
        json={"role_code": "business", "user_id": str(other_uid)},
    )
    assert extra_res.status_code == 422

    malformed_res = await api_client.patch(
        "/api/v1/users/me/onboarding-role",
        headers={
            "Authorization": f"Bearer {user_tok}",
            "Content-Type": "application/json",
        },
        content=b"{malformed-json",
    )
    assert malformed_res.status_code == 422

    async def _fail_commit(*_a: Any, **_kw: Any) -> None:
        raise OperationalError("COMMIT", {}, Exception("simulated pg error"))

    monkeypatch.setattr(AsyncUnitOfWork, "commit", _fail_commit)
    fail_res = await api_client.patch(
        "/api/v1/users/me/onboarding-role",
        headers={"Authorization": f"Bearer {user_tok}"},
        json={"role_code": "landowner"},
    )
    assert fail_res.status_code == 503
    monkeypatch.undo()

    me_res = await api_client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {user_tok}"},
    )
    assert me_res.status_code == 200
    assert me_res.json()["roles"] == ["farmer"]

    admin_tok = create_access_token(str(admin_uid), ["admin"], token_version=1)
    admin_grant = await api_client.post(
        f"/api/v1/admin/users/{other_uid}/roles",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"action": "grant", "role_code": "verifier", "reason": "Verified field inspector"},
    )
    assert admin_grant.status_code == 200
    assert sorted(admin_grant.json()["roles"]) == ["farmer", "verifier"]


def _read_seeder_source() -> str:
    return (
        Path(__file__).resolve().parents[1] / "scripts" / "seed_agri_reference.py"
    ).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_agricultural_migration_0005_provenance_and_endpoints(
    api_client: AsyncClient,
) -> None:
    """Verify migration 0005 chain, zero synthetic data, unavailable status, & seeder."""
    head, down_rev, mig_source = _read_migration_0005_head_and_source()
    assert head == "20261214_0005"
    assert down_rev == "20261214_0004"
    assert "bulk_insert" not in mig_source

    await _init_sqlite_onboarding_schema()
    empty_crops = await api_client.get("/api/v1/agricultural/crops")
    assert empty_crops.status_code == 200
    assert empty_crops.json()["data_status"] == "unavailable"
    assert empty_crops.json()["items"] == []

    with pytest.raises(DomainValidationError):
        validate_provenance_records(
            [{"crop_code": "wheat", "common_name_en": "Wheat", "crop_category": "cereal"}],
            default_source_reference="ICAR Handbook",
        )
    with pytest.raises(DomainValidationError):
        validate_provenance_records([], default_source_reference="x")

    crop_payload = [
        {
            "crop_code": "wheat",
            "common_name_en": "Wheat",
            "localized_names_json": {"hi": "गेहूँ"},
            "crop_category": "cereal",
            "primary_seasons": ["rabi"],
            "data_source": "ICAR-IIWBR",
            "source_reference": "ICAR Package of Practices Rabi Wheat 2025",
            "is_verified": True,
        }
    ]
    report_1 = await seed_verified_crops(
        crop_payload, default_source_reference="ICAR Wheat Package"
    )
    assert report_1.crops_inserted == 1
    assert report_1.crops_skipped_existing == 0
    report_2 = await seed_verified_crops(
        crop_payload, default_source_reference="ICAR Wheat Package"
    )
    assert report_2.crops_inserted == 0
    assert report_2.crops_skipped_existing == 1

    seeded_crops = await api_client.get("/api/v1/agricultural/crops?season=rabi&q=Whe")
    assert seeded_crops.status_code == 200
    body = seeded_crops.json()
    assert body["data_status"] == "available"
    assert body["items"][0]["crop_code"] == "wheat"
    assert body["items"][0]["source_reference"] == "ICAR Package of Practices Rabi Wheat 2025"


def _read_seeder_source() -> str:
    return (
        Path(__file__).resolve().parents[1] / "scripts" / "seed_agri_reference.py"
    ).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_agricultural_stale_weather_wraparound_rabi_and_schema_integrity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify wrap-around Rabi calendars, 404 unknown state, stale weather, & HTTPS schemes."""
    now = datetime.now(UTC)

    class _FakeAgriRepo:
        def __init__(self, _session: Any) -> None:
            pass

        async def state_exists(self, state_code: str) -> bool:
            return state_code == "IN-PB"

        async def list_crop_calendars(self, **_kw: Any) -> tuple[list[Any], int]:
            crop = AgriculturalCrop(
                id=uuid.uuid4(),
                crop_code="wheat",
                common_name_en="Wheat",
                localized_names_json={"pa": "ਕਣਕ"},
                crop_category="cereal",
                primary_seasons=["rabi"],
                data_source="PAU Ludhiana",
                source_reference="PAU Rabi Package",
                is_verified=True,
            )
            cal = StateCropCalendar(
                id=uuid.uuid4(),
                crop_id=crop.id,
                state_code="IN-PB",
                district_code=None,
                season="rabi",
                sowing_start_month=11,
                sowing_end_month=12,
                harvest_start_month=3,
                harvest_end_month=4,
                soil_notes="Loamy alluvial soil",
                source_reference="PAU Rabi Package 2025",
            )
            return [(cal, crop)], 1

        async def list_weather(self, **_kw: Any) -> list[WeatherObservationForecast]:
            return [
                WeatherObservationForecast(
                    id=uuid.uuid4(),
                    state_code="IN-PB",
                    district_code="IN-LGD-D-040",
                    subdistrict_code=None,
                    forecast_date=date.today(),
                    provider="IMD_AGRI",
                    temp_min_c=Decimal("8.50"),
                    temp_max_c=Decimal("22.00"),
                    rainfall_mm=Decimal("0.00"),
                    humidity_pct=Decimal("55.00"),
                    wind_kmph=Decimal("7.50"),
                    advisory_flags_json={"frost_alert": False},
                    source_reference="IMD GKMS Bulletin",
                    observed_at=now - timedelta(hours=36),
                    valid_until=now - timedelta(hours=1),
                )
            ]

        async def list_schemes(self, **_kw: Any) -> tuple[list[AgriScheme], int]:
            return [
                AgriScheme(
                    id=uuid.uuid4(),
                    scheme_code="PM-KISAN",
                    scope="central_all_india",
                    state_code=None,
                    title_en="PM-KISAN Samman Nidhi",
                    localized_titles_json={"hi": "पीएम-किसान सम्मान निधि"},
                    summary_en="Direct income support.",
                    localized_summaries_json={},
                    benefit_category="credit",
                    eligibility_criteria_json={"landholder": True},
                    official_portal_url="https://pmkisan.gov.in",
                    last_verified_at=now,
                    is_active=True,
                )
            ], 1

    class _DummyUoW:
        repo_session = object()

        async def __aenter__(self) -> _DummyUoW:
            return self

        async def __aexit__(self, *_a: Any) -> None:
            return None

    monkeypatch.setattr(
        "app.modules.agricultural.application.service.AgriculturalRepository",
        _FakeAgriRepo,
    )
    svc = AgriculturalReferenceService(uow_factory=_DummyUoW, clock=lambda: now)  # type: ignore[arg-type]

    cals = await svc.list_crop_calendars(state_code="IN-PB", season="rabi")
    assert cals.data_status == "available"
    assert cals.items[0].sowing_start_month == 11
    assert cals.items[0].harvest_end_month == 4

    with pytest.raises(NotFoundError):
        await svc.list_crop_calendars(state_code="IN-XX")

    weather = await svc.list_weather(state_code="IN-PB", district_code="IN-LGD-D-040")
    assert weather.data_status == "stale"
    assert len(weather.items) == 1

    schemes = await svc.list_schemes(state_code="IN-PB")
    assert schemes.data_status == "available"
    assert schemes.items[0].official_portal_url.startswith("https://")
    assert "official government portal" in schemes.disclaimer.lower()

    assert MandiMarket.__tablename__ == "mandi_markets"
    assert MandiPriceSnapshot.__tablename__ == "mandi_price_snapshots"
    assert AgriculturalRepository is not None


def _read_seeder_source() -> str:
    return (
        Path(__file__).resolve().parents[1] / "scripts" / "seed_agri_reference.py"
    ).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_rev02_sql_season_filtering_and_pagination_across_pages(
    api_client: AsyncClient,
) -> None:
    """REV-02: Verify season filtering runs in SQL before LIMIT/OFFSET across pages."""
    await _init_sqlite_onboarding_schema()
    crops = [
        {
            "crop_code": "arhar",
            "common_name_en": "Arhar",
            "crop_category": "pulse",
            "primary_seasons": ["kharif"],
            "data_source": "ICAR-IIPR",
            "source_reference": "ICAR Pulses Package 2025",
            "is_verified": True,
        },
        {
            "crop_code": "bajra",
            "common_name_en": "Bajra",
            "crop_category": "cereal",
            "primary_seasons": ["kharif", "zaid"],
            "data_source": "ICAR-IIMR",
            "source_reference": "ICAR Millets Package 2025",
            "is_verified": True,
        },
        {
            "crop_code": "gram",
            "common_name_en": "Gram",
            "crop_category": "pulse",
            "primary_seasons": ["rabi"],
            "data_source": "ICAR-IIPR",
            "source_reference": "ICAR Rabi Pulses 2025",
            "is_verified": True,
        },
        {
            "crop_code": "moong",
            "common_name_en": "Moong",
            "crop_category": "pulse",
            "primary_seasons": ["kharif", "zaid"],
            "data_source": "ICAR-IIPR",
            "source_reference": "ICAR Zaid Pulses 2025",
            "is_verified": True,
        },
        {
            "crop_code": "rice",
            "common_name_en": "Rice",
            "crop_category": "cereal",
            "primary_seasons": ["kharif", "Rabi"],
            "data_source": "ICAR-NRRI",
            "source_reference": "ICAR Rice Compendium 2025",
            "is_verified": True,
        },
        {
            "crop_code": "wheat",
            "common_name_en": "Wheat",
            "crop_category": "cereal",
            "primary_seasons": ["rabi"],
            "data_source": "ICAR-IIWBR",
            "source_reference": "ICAR Rabi Wheat 2025",
            "is_verified": True,
        },
    ]
    report = await seed_verified_crops(crops, default_source_reference="ICAR Pan-India Taxonomy")
    assert report.crops_inserted == 6

    # Under the old post-LIMIT Python bug, page 1 (limit=2, offset=0) fetched [Arhar, Bajra]
    # and returned [] for season=rabi. SQL filtering must return total=3 and exact pages.
    page1 = await api_client.get("/api/v1/agricultural/crops?season=rabi&limit=2&offset=0")
    assert page1.status_code == 200
    body1 = page1.json()
    assert body1["data_status"] == "available"
    assert body1["total"] == 3
    assert body1["limit"] == 2
    assert body1["offset"] == 0
    assert [item["crop_code"] for item in body1["items"]] == ["gram", "rice"]

    page2 = await api_client.get("/api/v1/agricultural/crops?season=rabi&limit=2&offset=2")
    assert page2.status_code == 200
    body2 = page2.json()
    assert body2["data_status"] == "available"
    assert body2["total"] == 3
    assert [item["crop_code"] for item in body2["items"]] == ["wheat"]

    # Past-end page retains total=3 and zero duplicates across pages
    all_codes = [item["crop_code"] for item in body1["items"] + body2["items"]]
    assert all_codes == ["gram", "rice", "wheat"]

    page3 = await api_client.get("/api/v1/agricultural/crops?season=rabi&limit=2&offset=4")
    assert page3.status_code == 200
    assert page3.json()["data_status"] == "available"
    assert page3.json()["total"] == 3
    assert page3.json()["items"] == []

    zaid_res = await api_client.get("/api/v1/agricultural/crops?season=zaid&limit=1&offset=1")
    assert zaid_res.status_code == 200
    assert zaid_res.json()["total"] == 2
    assert [item["crop_code"] for item in zaid_res.json()["items"]] == ["moong"]


def _read_seeder_source() -> str:
    return (
        Path(__file__).resolve().parents[1] / "scripts" / "seed_agri_reference.py"
    ).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_rev04_agricultural_state_code_validation_and_seeder_docs(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REV-04: Validate state_code format on /mandis, /mandis/prices, and /schemes."""

    class _EmptyAgriRepo:
        def __init__(self, _session: Any) -> None:
            pass

        async def list_mandis(self, **_kw: Any) -> tuple[list[MandiMarket], int]:
            return [], 0

        async def list_mandi_prices(self, **_kw: Any) -> tuple[list[Any], int]:
            return [], 0

        async def list_schemes(self, **_kw: Any) -> tuple[list[AgriScheme], int]:
            return [], 0

    class _DummyUoW:
        repo_session = object()

        async def __aenter__(self) -> _DummyUoW:
            return self

        async def __aexit__(self, *_a: Any) -> None:
            return None

    monkeypatch.setattr(
        "app.modules.agricultural.application.service.AgriculturalRepository",
        _EmptyAgriRepo,
    )
    from app.modules.agricultural.application.service import get_agri_service_dep

    api_client._transport.app.dependency_overrides[get_agri_service_dep] = (  # type: ignore[attr-defined]
        lambda: AgriculturalReferenceService(uow_factory=_DummyUoW)  # type: ignore[arg-type]
    )
    try:
        for path in (
            "/api/v1/agricultural/mandis",
            "/api/v1/agricultural/mandis/prices",
            "/api/v1/agricultural/schemes",
        ):
            omitted = await api_client.get(path)
            assert omitted.status_code == 200

            valid = await api_client.get(f"{path}?state_code=IN-MH")
            assert valid.status_code == 200

            for bad_code in ("IN!MH", "x", "STATE_CODE_TOO_LONG", "IN MH", "../etc"):
                rejected = await api_client.get(f"{path}?state_code={bad_code}")
                assert rejected.status_code == 422, (path, bad_code, rejected.text)
    finally:
        api_client._transport.app.dependency_overrides.clear()  # type: ignore[attr-defined]

    seeder_text = _read_seeder_source()
    assert "agricultural_crops" in seeder_text
    assert "--crops-json" in seeder_text
    assert "state_crop_calendars" in seeder_text
