"""State/district-aware Indian agricultural land measurement conversion engine.

Uses exact Decimal arithmetic and cited statutory/revenue conversion factors.
Regional units whose multipliers vary by jurisdiction (such as Bigha) NEVER have
a single pan-India fallback factor and raise UnsupportedUnitError without valid scope.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Final

from app.core.errors import DomainValidationError, UnsupportedUnitError

DecimalInput = Decimal | int | str

_QUANTIZE_PLACES_MAX = 12
_SOURCE_SI = "SI / Legal Metrology Act 2009 (India)"
_SOURCE_ACRE = "International Yard and Pound Agreement 1959 (1 ft = 0.3048 m exact; 43,560 sq ft)"
_SOURCE_NORTH_SETTLEMENT = (
    "Punjab/Haryana/HP/J&K/Chandigarh Settlement Standard (1 Kanal = 1/8 Acre = 5,445 sq ft)"
)
_SOURCE_GUNTHA = (
    "Maharashtra/Karnataka/Gujarat/Telangana/AP/Goa Revenue Standard (1 Guntha = 1/40 Acre)"
)
_SOURCE_CENT = (
    "South India Land Survey Standard (Kerala/TN/AP/Telangana/Karnataka/Puducherry: 1/100 Acre)"
)
_SOURCE_WB_REVENUE = (
    "West Bengal Land Reforms / Banglarbhumi Standard (1 Bigha = 14,400 sq ft = 20 Katha)"
)
_SOURCE_UP_REVENUE = (
    "Uttar Pradesh Revenue Code / Khatauni Standard (1 Pucca Bigha = 27,225 sq ft = 20 Biswa)"
)
_SOURCE_TN_GROUND = "Tamil Nadu / Chennai Urban Survey Standard (1 Ground = 2,400 sq ft)"


@dataclass(frozen=True, slots=True)
class UnitDefinition:
    """Authoritative definition mapping a unit (optionally state/district scoped) to sq metres."""

    unit_code: str
    display_name: str
    sq_meters_factor: Decimal
    source_reference: str
    state_code: str | None = None
    district_code: str | None = None
    notes: str | None = None
    is_active: bool = True

    @property
    def scope_rank(self) -> int:
        if self.district_code is not None:
            return 3
        if self.state_code is not None:
            return 2
        return 1


@dataclass(frozen=True, slots=True)
class ConversionResult:
    """Structured output of a land measurement conversion with full unit provenance."""

    input_value: Decimal
    output_value: Decimal
    canonical_sq_meters: Decimal
    from_unit: UnitDefinition
    to_unit: UnitDefinition


AUTHORITATIVE_LAND_UNITS: Final[tuple[UnitDefinition, ...]] = (
    # Pan-India Standard SI & Statutory International Acre Units
    UnitDefinition("sq_m", "Square Metre", Decimal("1.000000000"), _SOURCE_SI),
    UnitDefinition("sq_km", "Square Kilometre", Decimal("1000000.000000000"), _SOURCE_SI),
    UnitDefinition("hectare", "Hectare", Decimal("10000.000000000"), _SOURCE_SI),
    UnitDefinition("acre", "Acre", Decimal("4046.856422400"), _SOURCE_ACRE),
    UnitDefinition("sq_ft", "Square Foot", Decimal("0.092903040"), _SOURCE_ACRE),
    UnitDefinition(
        "sq_yd",
        "Square Yard (Standard Gaj)",
        Decimal("0.836127360"),
        _SOURCE_ACRE,
        notes=(
            "1 sq yd = 9 sq ft; matches standardized modern Indian urban Gaj "
            "(historical regional/Mughal Gaj varied and requires local revenue rules)"
        ),
    ),
    # Northern India Settlement Units (State-scoped)
    *(
        UnitDefinition(
            "kanal",
            "Kanal",
            Decimal("505.857052800"),
            _SOURCE_NORTH_SETTLEMENT,
            state_code=st,
            notes="1 Kanal = 20 Marlas = 5,445 sq ft = 1/8 Acre",
        )
        for st in ("IN-PB", "IN-HR", "IN-HP", "IN-JK", "IN-CH")
    ),
    *(
        UnitDefinition(
            "marla",
            "Marla",
            Decimal("25.292852640"),
            _SOURCE_NORTH_SETTLEMENT,
            state_code=st,
            notes=(
                "Standard agricultural settlement Marla = 272.25 sq ft = 1/160 Acre "
                "(select urban planned estates using 225 sq ft require municipal overrides)"
            ),
        )
        for st in ("IN-PB", "IN-HR", "IN-HP", "IN-JK", "IN-CH")
    ),
    # Western & Deccan Guntha (State-scoped)
    *(
        UnitDefinition(
            "guntha",
            "Guntha (Gunta)",
            Decimal("101.171410560"),
            _SOURCE_GUNTHA,
            state_code=st,
            notes="1 Guntha = 1,089 sq ft = 1/40 Acre",
        )
        for st in ("IN-MH", "IN-KA", "IN-GJ", "IN-TG", "IN-AP", "IN-GA")
    ),
    # South India Cent (State-scoped)
    *(
        UnitDefinition(
            "cent",
            "Cent",
            Decimal("40.468564224"),
            _SOURCE_CENT,
            state_code=st,
            notes="1 Cent = 435.6 sq ft = 1/100 Acre",
        )
        for st in ("IN-KL", "IN-TN", "IN-AP", "IN-TG", "IN-KA", "IN-PY")
    ),
    UnitDefinition(
        "ground",
        "Ground",
        Decimal("222.967296000"),
        _SOURCE_TN_GROUND,
        state_code="IN-TN",
        notes="1 Ground = 2,400 sq ft (Chennai / TN urban survey standard)",
    ),
    # West Bengal Standardized Revenue Units (14,400 sq ft Bigha)
    UnitDefinition(
        "bigha",
        "Bigha (Bengal Standard)",
        Decimal("1337.803776000"),
        _SOURCE_WB_REVENUE,
        state_code="IN-WB",
        notes="1 Bengal Bigha = 20 Katha = 14,400 sq ft; differs from North India Bigha",
    ),
    UnitDefinition(
        "katha",
        "Katha (Bengal Standard)",
        Decimal("66.890188800"),
        _SOURCE_WB_REVENUE,
        state_code="IN-WB",
        notes="1 Bengal Katha = 720 sq ft",
    ),
    UnitDefinition(
        "decimal",
        "Decimal (Satak)",
        Decimal("40.468564224"),
        _SOURCE_WB_REVENUE,
        state_code="IN-WB",
        notes="1 Decimal = 1/100 Acre = 435.6 sq ft",
    ),
    # Uttar Pradesh Statutory Pucca Bigha / Biswa (District Kachcha Bigha varies; unseeded globally)
    UnitDefinition(
        "pucca_bigha",
        "Pucca Bigha (Uttar Pradesh)",
        Decimal("2529.285264000"),
        _SOURCE_UP_REVENUE,
        state_code="IN-UP",
        notes="1 UP Pucca Bigha = 20 Biswa = 27,225 sq ft = 5/8 Acre",
    ),
    UnitDefinition(
        "biswa",
        "Biswa (UP Pucca Standard)",
        Decimal("126.464263200"),
        _SOURCE_UP_REVENUE,
        state_code="IN-UP",
        notes="1 UP Pucca Biswa = 1,361.25 sq ft",
    ),
)

_UNIT_ALIASES: Final[dict[str, str]] = {
    "sqm": "sq_m",
    "m2": "sq_m",
    "square_metre": "sq_m",
    "square_meter": "sq_m",
    "sqkm": "sq_km",
    "km2": "sq_km",
    "square_kilometre": "sq_km",
    "square_kilometer": "sq_km",
    "ha": "hectare",
    "hectares": "hectare",
    "ac": "acre",
    "acres": "acre",
    "sqft": "sq_ft",
    "sqyd": "sq_yd",
    "gaj": "sq_yd",
    "guntha": "guntha",
    "gunta": "guntha",
    "cents": "cent",
    "satak": "decimal",
}


def normalize_unit_code(raw_unit: str) -> str:
    """Normalize a user-provided unit name to a canonical snake_case code."""
    cleaned = raw_unit.strip().lower().replace("-", "_").replace(" ", "_")
    if not cleaned:
        raise UnsupportedUnitError("Land measurement unit code must not be empty.")
    return _UNIT_ALIASES.get(cleaned, cleaned)


def parse_decimal_area(value: DecimalInput) -> Decimal:
    """Parse non-negative finite decimal area without binary float inaccuracy."""
    if isinstance(value, bool):
        raise DomainValidationError("Area value must be a non-negative number.")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise DomainValidationError("Invalid numeric land area value provided.") from exc
    if not dec.is_finite() or dec < Decimal("0"):
        raise DomainValidationError("Land area must be finite and zero or greater.")
    return dec


class LandUnitRegistry:
    """State/district-scoped land unit conversion registry."""

    def __init__(self, definitions: Iterable[UnitDefinition] = AUTHORITATIVE_LAND_UNITS) -> None:
        self._by_key: dict[tuple[str, str | None, str | None], UnitDefinition] = {}
        self._state_scoped_units: set[str] = set()
        for definition in definitions:
            if not definition.is_active:
                continue
            if definition.sq_meters_factor <= Decimal("0"):
                raise DomainValidationError(
                    f"sq_meters_factor must be positive for unit '{definition.unit_code}'."
                )
            key = (
                definition.unit_code.lower(),
                definition.state_code.upper() if definition.state_code else None,
                definition.district_code.upper() if definition.district_code else None,
            )
            self._by_key[key] = definition
            if key[1] is not None or key[2] is not None:
                self._state_scoped_units.add(key[0])

    @classmethod
    def default(cls) -> LandUnitRegistry:
        """Build the authoritative default Phase 3A conversion registry."""
        return cls(AUTHORITATIVE_LAND_UNITS)

    def resolve(
        self,
        unit_code: str,
        *,
        state_code: str | None = None,
        district_code: str | None = None,
    ) -> UnitDefinition:
        """Resolve unit conversion using strict hierarchy: district -> state -> global.

        Never guesses a regional unit like Bigha without a matching state/district rule.
        """
        normalized = normalize_unit_code(unit_code)
        norm_state = state_code.strip().upper() if state_code else None
        norm_district = district_code.strip().upper() if district_code else None

        if norm_district is not None and norm_state is None:
            raise DomainValidationError(
                "district_code requires state_code when resolving regional land units."
            )

        candidates: list[tuple[str, str | None, str | None]] = []
        if norm_state is not None and norm_district is not None:
            candidates.append((normalized, norm_state, norm_district))
        if norm_state is not None:
            candidates.append((normalized, norm_state, None))
        candidates.append((normalized, None, None))

        for candidate in candidates:
            found = self._by_key.get(candidate)
            if found is not None:
                return found

        if normalized in self._state_scoped_units:
            scope_desc = norm_state or "an unspecified state"
            raise UnsupportedUnitError(
                f"Unit '{normalized}' varies by Indian state/district revenue code and has no "
                f"authoritative conversion seeded for {scope_desc}."
            )

        raise UnsupportedUnitError(f"Unsupported land measurement unit: '{normalized}'.")

    def list_supported_units(
        self, *, state_code: str | None = None, district_code: str | None = None
    ) -> Sequence[UnitDefinition]:
        """Return effective active unit definitions sorted deterministically."""
        norm_state = state_code.strip().upper() if state_code else None
        norm_district = district_code.strip().upper() if district_code else None
        effective: dict[str, UnitDefinition] = {}

        # Apply from lowest specificity (global) -> highest specificity (district)
        for defn in sorted(self._by_key.values(), key=lambda d: d.scope_rank):
            is_global = defn.state_code is None and defn.district_code is None
            is_state_match = (
                norm_state is not None
                and defn.state_code == norm_state
                and defn.district_code is None
            )
            is_district_match = (
                norm_state is not None
                and norm_district is not None
                and defn.state_code == norm_state
                and defn.district_code == norm_district
            )
            if is_global or is_state_match or is_district_match:
                effective[defn.unit_code] = defn

        return tuple(sorted(effective.values(), key=lambda d: d.unit_code))

    def convert(
        self,
        value: DecimalInput,
        from_unit: str,
        to_unit: str,
        *,
        state_code: str | None = None,
        district_code: str | None = None,
        precision: int = 6,
    ) -> ConversionResult:
        """Convert area between any two resolved units using exact Decimal arithmetic."""
        if precision < 0 or precision > _QUANTIZE_PLACES_MAX:
            raise DomainValidationError(
                f"precision must be between 0 and {_QUANTIZE_PLACES_MAX}."
            )

        amount = parse_decimal_area(value)
        src = self.resolve(from_unit, state_code=state_code, district_code=district_code)
        dst = self.resolve(to_unit, state_code=state_code, district_code=district_code)

        canonical_sqm = amount * src.sq_meters_factor
        raw_output = canonical_sqm / dst.sq_meters_factor
        quant = Decimal("1") if precision == 0 else Decimal(f"1e-{precision}")
        rounded_output = raw_output.quantize(quant, rounding=ROUND_HALF_EVEN)

        return ConversionResult(
            input_value=amount,
            output_value=rounded_output,
            canonical_sq_meters=canonical_sqm,
            from_unit=src,
            to_unit=dst,
        )
