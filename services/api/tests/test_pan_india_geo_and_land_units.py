"""Unit tests for Pan-India 28+8 State/UT registry, geo validation, and land units."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from app.core.errors import DomainValidationError, UnsupportedUnitError
from app.modules.properties.application.lgd_seeder import load_lgd_dataset_from_files
from app.modules.properties.domain.geo import (
    ALL_INDIA_STATES_AND_UTS,
    INDIA_PINCODE_PATTERN,
    format_point_wkt,
    validate_india_coordinates,
)
from app.modules.properties.domain.land_units import (
    LandUnitRegistry,
    UnitDefinition,
)


def test_all_36_indian_states_and_uts_present_without_duplicates() -> None:
    assert len(ALL_INDIA_STATES_AND_UTS) == 36
    states = [s for s in ALL_INDIA_STATES_AND_UTS if s.entity_type == "state"]
    uts = [s for s in ALL_INDIA_STATES_AND_UTS if s.entity_type == "union_territory"]
    assert len(states) == 28
    assert len(uts) == 8

    assert len({s.state_code for s in ALL_INDIA_STATES_AND_UTS}) == 36
    assert len({s.lgd_code for s in ALL_INDIA_STATES_AND_UTS}) == 36
    assert len({s.name_en for s in ALL_INDIA_STATES_AND_UTS}) == 36

    iso_codes = {s.state_code for s in ALL_INDIA_STATES_AND_UTS}
    # Verify post-2019/2020 reorganized jurisdictions exist cleanly
    assert {"IN-TG", "IN-JK", "IN-LA", "IN-DH"}.issubset(iso_codes)


def test_india_wgs84_bounds_and_pincode_validation() -> None:
    assert validate_india_coordinates(26.8467, 80.9462) is True  # Lucknow
    assert validate_india_coordinates(8.0883, 77.5385) is True  # Kanniyakumari
    assert validate_india_coordinates(34.1526, 77.5771) is True  # Leh
    assert format_point_wkt(18.5204, 73.8567) == "SRID=4326;POINT(73.8567 18.5204)"

    assert validate_india_coordinates(51.5074, -0.1278) is False
    assert validate_india_coordinates(0.0, 0.0) is False
    with pytest.raises(ValueError):
        format_point_wkt(51.5074, -0.1278)

    assert INDIA_PINCODE_PATTERN.match("110001") is not None
    assert INDIA_PINCODE_PATTERN.match("412201") is not None
    assert INDIA_PINCODE_PATTERN.match("012345") is None
    assert INDIA_PINCODE_PATTERN.match("11001") is None


def test_standard_metric_and_acre_land_conversions_exact_decimal() -> None:
    reg = LandUnitRegistry.default()

    r1 = reg.convert("1", "hectare", "sq_m")
    assert r1.output_value == Decimal("10000.000000")

    r2 = reg.convert("1", "sq_km", "hectare")
    assert r2.output_value == Decimal("100.000000")

    r3 = reg.convert("1", "acre", "sq_ft")
    assert r3.output_value == Decimal("43560.000000")

    r4 = reg.convert("1", "acre", "sq_yd")
    assert r4.output_value == Decimal("4840.000000")

    r5 = reg.convert("1", "acre", "hectare", precision=8)
    assert r5.output_value == Decimal("0.40468564")

    r6 = reg.convert("100", "gaj", "sq_ft")
    assert r6.output_value == Decimal("900.000000")
    assert "Gaj" in r6.from_unit.display_name


def test_state_scoped_indian_land_conversions() -> None:
    reg = LandUnitRegistry.default()

    # Maharashtra: 40 Guntha = 1 Acre
    assert reg.convert("40", "guntha", "acre", state_code="IN-MH").output_value == Decimal(
        "1.000000"
    )
    # Kerala: 100 Cent = 1 Acre
    assert reg.convert("100", "cent", "acre", state_code="IN-KL").output_value == Decimal(
        "1.000000"
    )
    # Punjab / Haryana: 8 Kanal = 1 Acre; 20 Marla = 1 Kanal
    assert reg.convert("8", "kanal", "acre", state_code="IN-PB").output_value == Decimal(
        "1.000000"
    )
    assert reg.convert("20", "marla", "kanal", state_code="IN-HR").output_value == Decimal(
        "1.000000"
    )
    # Tamil Nadu: 1 Ground = 2,400 sq ft
    assert reg.convert("1", "ground", "sq_ft", state_code="IN-TN").output_value == Decimal(
        "2400.000000"
    )
    # West Bengal: 1 Bigha = 20 Katha = 14,400 sq ft
    assert reg.convert("1", "bigha", "katha", state_code="IN-WB").output_value == Decimal(
        "20.000000"
    )
    assert reg.convert("1", "bigha", "sq_ft", state_code="IN-WB").output_value == Decimal(
        "14400.000000"
    )
    # Uttar Pradesh: 1 Pucca Bigha = 20 Biswa = 27,225 sq ft = 0.625 Acre
    assert reg.convert("1", "pucca_bigha", "biswa", state_code="IN-UP").output_value == Decimal(
        "20.000000"
    )
    assert reg.convert("1", "pucca_bigha", "acre", state_code="IN-UP").output_value == Decimal(
        "0.625000"
    )


def test_bigha_and_regional_units_never_assume_global_factor() -> None:
    reg = LandUnitRegistry.default()

    # Unscoped bigha MUST fail with UnsupportedUnitError
    with pytest.raises(UnsupportedUnitError):
        reg.convert("5", "bigha", "acre")

    # UP bigha without pucca/district disambiguation MUST fail with UnsupportedUnitError
    with pytest.raises(UnsupportedUnitError):
        reg.convert("5", "bigha", "acre", state_code="IN-UP")

    # Rajasthan unseeded bigha MUST fail
    with pytest.raises(UnsupportedUnitError):
        reg.convert("2", "bigha", "sq_m", state_code="IN-RJ")

    # Guntha is invalid in Punjab
    with pytest.raises(UnsupportedUnitError):
        reg.convert("1", "guntha", "acre", state_code="IN-PB")

    # Unknown unit raises UnsupportedUnitError
    with pytest.raises(UnsupportedUnitError):
        reg.convert("1", "furlong_magic", "acre")


def test_district_override_precedence_and_input_validation() -> None:
    custom = LandUnitRegistry(
        [
            UnitDefinition("sq_m", "Square Metre", Decimal("1"), "SI"),
            UnitDefinition("acre", "Acre", Decimal("4046.8564224"), "Intl"),
            UnitDefinition("bigha", "State Bigha", Decimal("2000"), "State Gazette", "IN-RJ"),
            UnitDefinition(
                "bigha",
                "District Override Bigha",
                Decimal("2500"),
                "District Revenue Record",
                "IN-RJ",
                "IN-LGD-D-110",
            ),
        ]
    )

    assert custom.convert("1", "bigha", "sq_m", state_code="IN-RJ").output_value == Decimal(
        "2000.000000"
    )
    assert custom.convert(
        "1",
        "bigha",
        "sq_m",
        state_code="IN-RJ",
        district_code="IN-LGD-D-110",
    ).output_value == Decimal("2500.000000")

    with pytest.raises(DomainValidationError):
        custom.convert("-1", "acre", "sq_m")
    with pytest.raises(DomainValidationError):
        custom.convert("NaN", "acre", "sq_m")
    with pytest.raises(DomainValidationError):
        custom.convert(True, "acre", "sq_m")  # type: ignore[arg-type]
    with pytest.raises(DomainValidationError):
        custom.convert("1", "acre", "sq_m", district_code="IN-LGD-D-110")


def test_lgd_file_loader_requires_source_and_hashes_inputs(tmp_path: Path) -> None:
    csv_file = tmp_path / "districts.csv"
    csv_file.write_text(
        "lgd_code,state_lgd_code,name_en,agro_climatic_zone\n490,27,Pune,Western Plateau\n",
        encoding="utf-8",
    )

    with pytest.raises(DomainValidationError):
        load_lgd_dataset_from_files(source_reference="   ", districts_path=csv_file)

    payload = load_lgd_dataset_from_files(
        source_reference="lgdirectory.gov.in export 2026-12",
        districts_path=csv_file,
    )
    assert len(payload.districts) == 1
    assert payload.districts[0].lgd_code == 490
    assert payload.districts[0].state_lgd_code == 27
    assert len(payload.input_sha256) == 64
