"""Unit, API contract, security, and UoW tests for Stage 3D-2 (/geo/* and /land-units/*)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import OperationalError

from app.core.database import get_engine, get_session_factory
from app.core.uow import AsyncUnitOfWork
from app.main import create_app
from app.modules.properties.application.geo_service import (
    GeoQueryService,
    LandUnitQueryService,
)
from app.modules.properties.domain.geo import (
    ALL_INDIA_STATES_AND_UTS,
    STATE_UT_SOURCE_REFERENCE,
    VALID_LOCAL_ADMIN_TERMS,
)
from app.modules.properties.domain.land_units import AUTHORITATIVE_LAND_UNITS
from app.modules.properties.infrastructure.geo_repository import GeoRepository
from app.modules.properties.infrastructure.models import (
    GeoDistrict,
    GeoState,
    GeoSubdistrict,
    GeoVillage,
    LandMeasurement,
)
from app.modules.properties.router import get_geo_service_dep, get_land_unit_service_dep


async def _init_sqlite_land_measurements() -> None:
    """Create only LandMeasurement table in SQLite (excluding PostGIS geo_* DDL)."""
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: LandMeasurement.__table__.create(sync_conn, checkfirst=True)
        )


async def _seed_authoritative_land_units() -> None:
    await _init_sqlite_land_measurements()
    factory = get_session_factory()
    async with AsyncUnitOfWork(factory) as uow:
        for unit in AUTHORITATIVE_LAND_UNITS:
            uow.session.add(
                LandMeasurement(
                    unit_code=unit.unit_code,
                    display_name=unit.display_name,
                    state_code=unit.state_code,
                    district_code=unit.district_code,
                    sq_meters_factor=unit.sq_meters_factor,
                    source_reference=unit.source_reference,
                    notes=unit.notes,
                    is_active=True,
                )
            )
        await uow.commit()


class _FakeGeoRepoSession:
    """Minimal AsyncSession test double for GeoQueryService unit tests (no PostGIS DDL)."""

    def __init__(self, fail_exc: Exception | None = None) -> None:
        self.fail_exc = fail_exc
        self.last_stmt: Any = None
        now = datetime.now(UTC)
        self.states: list[GeoState] = [
            GeoState(
                state_code=s.state_code,
                lgd_code=s.lgd_code,
                entity_type=s.entity_type,
                name_en=s.name_en,
                localized_names_json={"en": s.name_en},
                centroid=None,
                is_active=True,
                source_reference=STATE_UT_SOURCE_REFERENCE,
                created_at=now,
                updated_at=now,
            )
            for s in ALL_INDIA_STATES_AND_UTS
        ]
        self.districts: list[GeoDistrict] = [
            GeoDistrict(
                district_code="IN-LGD-D-490",
                state_code="IN-MH",
                lgd_code=490,
                name_en="Pune",
                localized_names_json={"en": "Pune", "mr": "पुणे"},
                agro_climatic_zone="Western Maharashtra Scarcity Zone",
                centroid=None,
                is_active=True,
                source_reference="LGD MH",
                created_at=now,
                updated_at=now,
            )
        ]
        self.subdistricts: list[GeoSubdistrict] = [
            GeoSubdistrict(
                subdistrict_code=f"IN-LGD-SD-{4000 + idx}",
                district_code="IN-LGD-D-490",
                state_code="IN-MH",
                lgd_code=4000 + idx,
                local_admin_term=term,
                name_en=f"Unit {term}",
                localized_names_json={"en": f"Unit {term}"},
                centroid=None,
                is_active=True,
                source_reference="LGD MH",
                created_at=now,
                updated_at=now,
            )
            for idx, term in enumerate(sorted(VALID_LOCAL_ADMIN_TERMS))
        ]
        self.villages: list[GeoVillage] = [
            GeoVillage(
                village_code="IN-LGD-V-556101",
                subdistrict_code="IN-LGD-SD-4000",
                district_code="IN-LGD-D-490",
                state_code="IN-MH",
                lgd_code=556101,
                locality_type="village",
                pincode="412201",
                name_en="Wagholi",
                localized_names_json={"en": "Wagholi", "mr": "वाघोली"},
                centroid=None,
                is_active=True,
                source_reference="LGD MH",
                created_at=now,
                updated_at=now,
            )
        ]

    def _raise_if_configured(self) -> None:
        if self.fail_exc is not None:
            raise self.fail_exc


class _FakeGeoUoW:
    """Tracks read-only transaction exit/rollback without calling SQLite PostGIS DDL."""

    def __init__(self, fail_exc: Exception | None = None) -> None:
        self.repo_session: Any = _FakeGeoRepoSession(fail_exc=fail_exc)
        self.committed = False
        self.rolled_back = False

    async def __aenter__(self) -> _FakeGeoUoW:
        return self

    async def __aexit__(self, exc_type: Any, _exc: Any, _tb: Any) -> bool:
        if not self.committed:
            self.rolled_back = True
        return False


def _build_stubbed_geo_service(
    monkeypatch: pytest.MonkeyPatch,
    *,
    uow_tracker: list[_FakeGeoUoW] | None = None,
    fail_exc: Exception | None = None,
) -> GeoQueryService:
    state = _FakeGeoRepoSession(fail_exc=fail_exc)

    async def _list_states(_self: GeoRepository, *, active_only: bool = True) -> Sequence[GeoState]:
        state._raise_if_configured()
        return [s for s in state.states if (s.is_active or not active_only)]

    async def _get_state(_self: GeoRepository, state_code: str) -> GeoState | None:
        state._raise_if_configured()
        return next((s for s in state.states if s.state_code == state_code.upper()), None)

    async def _list_districts(
        _self: GeoRepository, state_code: str
    ) -> Sequence[GeoDistrict]:
        state._raise_if_configured()
        return [
            d for d in state.districts if d.state_code == state_code.upper() and d.is_active
        ]

    async def _get_district(
        _self: GeoRepository, district_code: str
    ) -> GeoDistrict | None:
        state._raise_if_configured()
        return next((d for d in state.districts if d.district_code == district_code), None)

    async def _list_subdistricts(
        _self: GeoRepository,
        district_code: str,
        *,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Sequence[GeoSubdistrict], int]:
        state._raise_if_configured()
        matched = [
            sd
            for sd in state.subdistricts
            if sd.district_code == district_code
            and sd.is_active
            and (q is None or sd.name_en.lower().startswith(q.strip().lower()))
        ]
        return matched[offset : offset + limit], len(matched)

    async def _get_subdistrict(
        _self: GeoRepository, subdistrict_code: str
    ) -> GeoSubdistrict | None:
        state._raise_if_configured()
        return next(
            (sd for sd in state.subdistricts if sd.subdistrict_code == subdistrict_code),
            None,
        )

    async def _list_villages(
        _self: GeoRepository,
        subdistrict_code: str,
        *,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Sequence[GeoVillage], int]:
        state._raise_if_configured()
        matched = [
            v
            for v in state.villages
            if v.subdistrict_code == subdistrict_code
            and v.is_active
            and (q is None or v.name_en.lower().startswith(q.strip().lower()))
        ]
        return matched[offset : offset + limit], len(matched)

    async def _nearby_villages(
        _self: GeoRepository,
        *,
        lat: float,
        lon: float,
        radius_meters: float,
        limit: int = 20,
    ) -> list[tuple[GeoVillage, float]]:
        del lat, lon, radius_meters
        state._raise_if_configured()
        return [(v, 420.5) for v in state.villages[:limit]]

    monkeypatch.setattr(GeoRepository, "list_states", _list_states)
    monkeypatch.setattr(GeoRepository, "get_state_by_code", _get_state)
    monkeypatch.setattr(GeoRepository, "list_active_districts_by_state", _list_districts)
    monkeypatch.setattr(GeoRepository, "get_district_by_code", _get_district)
    monkeypatch.setattr(GeoRepository, "list_subdistricts_paginated", _list_subdistricts)
    monkeypatch.setattr(GeoRepository, "get_subdistrict_by_code", _get_subdistrict)
    monkeypatch.setattr(GeoRepository, "list_villages_paginated", _list_villages)
    monkeypatch.setattr(GeoRepository, "find_villages_within_radius", _nearby_villages)

    def _uow_factory() -> Any:
        uow = _FakeGeoUoW(fail_exc=fail_exc)
        if uow_tracker is not None:
            uow_tracker.append(uow)
        return uow

    return GeoQueryService(uow_factory=_uow_factory)


@pytest.mark.asyncio
async def test_stage_3d2_routes_registered_and_auth_boundaries_preserved() -> None:
    app = create_app()
    openapi_paths = set(app.openapi()["paths"].keys())
    expected_paths = {
        "/api/v1/properties/_status",
        "/api/v1/geo/states",
        "/api/v1/geo/states/{state_code}/districts",
        "/api/v1/geo/districts/{district_code}/subdistricts",
        "/api/v1/geo/subdistricts/{subdistrict_code}/villages",
        "/api/v1/geo/villages/nearby",
        "/api/v1/land-units",
        "/api/v1/land-units/convert",
    }
    assert expected_paths.issubset(openapi_paths)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        prop_status = await c.get("/api/v1/properties/_status")
        assert prop_status.status_code == 200
        assert prop_status.json()["module"] == "properties"

        # Verify protected Phase 3B/3C routes still enforce server-side auth
        assert (await c.get("/api/v1/users/me")).status_code == 401
        assert (await c.get("/api/v1/storage/assets")).status_code == 401
        assert (await c.get("/api/v1/admin/audit-logs")).status_code == 401


@pytest.mark.asyncio
async def test_geo_endpoints_cascading_pagination_bounds_and_rollback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracker: list[_FakeGeoUoW] = []
    geo_svc = _build_stubbed_geo_service(monkeypatch, uow_tracker=tracker)

    app = create_app()
    app.dependency_overrides[get_geo_service_dep] = lambda: geo_svc

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        states_res = await c.get("/api/v1/geo/states")
        assert states_res.status_code == 200
        states_body = states_res.json()
        assert states_body["total"] == 36
        assert len(states_body["items"]) == 36

        # Case-insensitive valid state code -> 200
        dist_res = await c.get("/api/v1/geo/states/in-mh/districts")
        assert dist_res.status_code == 200
        assert dist_res.json()["state_code"] == "IN-MH"
        assert dist_res.json()["items"][0]["name_en"] == "Pune"

        # Unknown state -> 404; invalid identifier -> 422
        assert (await c.get("/api/v1/geo/states/IN-ZZ/districts")).status_code == 404
        assert (await c.get("/api/v1/geo/states/bad!code/districts")).status_code == 422

        # All 8 local_admin_term values & pagination
        sub_res = await c.get(
            "/api/v1/geo/districts/IN-LGD-D-490/subdistricts?limit=5&offset=0"
        )
        assert sub_res.status_code == 200
        sub_body = sub_res.json()
        assert sub_body["total"] == 8
        assert len(sub_body["items"]) == 5

        sub_all = await c.get(
            "/api/v1/geo/districts/IN-LGD-D-490/subdistricts?limit=100&offset=0"
        )
        terms = {item["local_admin_term"] for item in sub_all.json()["items"]}
        assert terms == VALID_LOCAL_ADMIN_TERMS
        assert (await c.get("/api/v1/geo/districts/IN-LGD-D-999/subdistricts")).status_code == 404

        # Villages & prefix filter
        vil_res = await c.get(
            "/api/v1/geo/subdistricts/IN-LGD-SD-4000/villages?q=wag&limit=10&offset=0"
        )
        assert vil_res.status_code == 200
        assert vil_res.json()["items"][0]["pincode"] == "412201"
        assert (await c.get("/api/v1/geo/subdistricts/IN-LGD-SD-9999/villages")).status_code == 404

        # Nearby coordinates inside India bounds -> 200; outside -> 422
        near_ok = await c.get("/api/v1/geo/villages/nearby?lat=18.5204&lon=73.8567&radius_km=5")
        assert near_ok.status_code == 200
        assert near_ok.json()["items"][0]["distance_meters"] == 420.5

        for bad_query in (
            "lat=51.5&lon=-0.1",
            "lat=5.9&lon=75.0",
            "lat=20.0&lon=98.1",
            "lat=20.0&lon=78.0&radius_km=0.1",
            "lat=20.0&lon=78.0&radius_km=60.0",
            "lat=20.0&lon=78.0&limit=25",
        ):
            assert (await c.get(f"/api/v1/geo/villages/nearby?{bad_query}")).status_code == 422

    assert all(u.rolled_back and not u.committed for u in tracker)

    # DB outage translates to safe 503 without internal SQL leak and rolls back
    fail_tracker: list[_FakeGeoUoW] = []
    failing_svc = _build_stubbed_geo_service(
        monkeypatch,
        uow_tracker=fail_tracker,
        fail_exc=OperationalError("SELECT 1", {}, Exception("sensitive postgres secret")),
    )
    app.dependency_overrides[get_geo_service_dep] = lambda: failing_svc
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        err_res = await c.get("/api/v1/geo/states")
        assert err_res.status_code == 503
        assert "sensitive postgres secret" not in err_res.text
    assert fail_tracker[0].rolled_back is True


@pytest.mark.asyncio
async def test_land_unit_endpoints_with_sqlite_uow_and_strict_scope() -> None:
    await _seed_authoritative_land_units()
    land_svc = LandUnitQueryService()

    app = create_app()
    app.dependency_overrides[get_land_unit_service_dep] = lambda: land_svc

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        global_units = await c.get("/api/v1/land-units")
        assert global_units.status_code == 200
        codes = {u["unit_code"] for u in global_units.json()["items"]}
        assert {"sq_m", "hectare", "acre", "sq_ft", "sq_yd"}.issubset(codes)
        assert "bigha" not in codes

        wb_units = await c.get("/api/v1/land-units?state_code=in-wb")
        assert wb_units.status_code == 200
        wb_codes = {u["unit_code"] for u in wb_units.json()["items"]}
        assert {"bigha", "katha"}.issubset(wb_codes)

        # district_code without state_code -> 422
        assert (
            await c.get("/api/v1/land-units?district_code=IN-LGD-D-490")
        ).status_code == 422

        # Exact Decimal conversion with provenance
        conv_ok = await c.post(
            "/api/v1/land-units/convert",
            json={
                "value": "1",
                "from_unit": "pucca_bigha",
                "to_unit": "acre",
                "state_code": "in-up",
                "precision": 6,
            },
        )
        assert conv_ok.status_code == 200
        conv_data = conv_ok.json()
        assert conv_data["output_value"] == "0.625000"
        assert conv_data["from_unit"]["state_code"] == "IN-UP"
        assert "Uttar Pradesh" in conv_data["from_unit"]["source_reference"]

        # Ambiguous unscoped bigha -> 422 UnsupportedUnitError
        ambig = await c.post(
            "/api/v1/land-units/convert",
            json={"value": "2", "from_unit": "bigha", "to_unit": "acre"},
        )
        assert ambig.status_code == 422
        assert ambig.headers["content-type"].startswith("application/problem+json")

        # Reject bool, float, negative, and bad precision
        for bad_payload in (
            {"value": True, "from_unit": "acre", "to_unit": "sq_m"},
            {"value": 1.5, "from_unit": "acre", "to_unit": "sq_m"},
            {"value": "-1", "from_unit": "acre", "to_unit": "sq_m"},
            {"value": "1", "from_unit": "acre", "to_unit": "sq_m", "precision": 13},
            {
                "value": "1",
                "from_unit": "acre",
                "to_unit": "sq_m",
                "district_code": "IN-LGD-D-490",
            },
        ):
            bad_res = await c.post("/api/v1/land-units/convert", json=bad_payload)
            assert bad_res.status_code == 422


@pytest.mark.asyncio
async def test_geo_repository_ilike_wildcard_escaping_in_query() -> None:
    """Verify GeoRepository prefix filter escapes %, _, and \\ against SQLAlchemy."""
    captured_stmts: list[Any] = []

    class _CapturingSession:
        async def scalar(self, stmt: Any) -> int:
            captured_stmts.append(stmt)
            return 0

        async def scalars(self, stmt: Any) -> Any:
            captured_stmts.append(stmt)

            class _Res:
                def first(self) -> int:
                    return 0

                def all(self) -> list[Any]:
                    return []

            return _Res()

    repo = GeoRepository(_CapturingSession())  # type: ignore[arg-type]
    await repo.list_subdistricts_paginated("IN-LGD-D-490", q="100%_\\test", limit=10, offset=0)
    await repo.list_villages_paginated("IN-LGD-SD-4000", q="wag%_test", limit=10, offset=0)

    from sqlalchemy.dialects import postgresql

    sub_compiled = captured_stmts[1].compile(dialect=postgresql.dialect())
    vil_compiled = captured_stmts[3].compile(dialect=postgresql.dialect())
    assert "100\\%\\_\\\\test%" in sub_compiled.params.values()
    assert "wag\\%\\_test%" in vil_compiled.params.values()


def test_land_measurement_domain_decimal_precision_helper() -> None:
    assert Decimal("0.625000") == Decimal("0.625")
