"""Canonical Pan-India geographic domain constants and official 28+8 State/UT registry.

All 28 States and 8 Union Territories follow ISO 3166-2:IN codes paired with
official Local Government Directory (LGD, https://lgdirectory.gov.in) numeric codes.
No district, subdistrict, or village codes are ever fabricated here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

INDIA_WGS84_SRID = 4326
INDIA_MIN_LAT = 6.0
INDIA_MAX_LAT = 38.0
INDIA_MIN_LON = 68.0
INDIA_MAX_LON = 98.0

INDIA_PINCODE_PATTERN = re.compile(r"^[1-9][0-9]{5}$")

STATE_UT_SOURCE_REFERENCE = (
    "ISO 3166-2:IN & Ministry of Panchayati Raj LGD State Directory (lgdirectory.gov.in)"
)

VALID_ENTITY_TYPES = frozenset({"state", "union_territory"})
VALID_LOCAL_ADMIN_TERMS = frozenset(
    {"tehsil", "taluka", "block", "mandal", "subdivision", "circle", "rev_circle", "other"}
)
VALID_LOCALITY_TYPES = frozenset({"village", "town", "ward", "urban_locality"})


@dataclass(frozen=True, slots=True)
class StateSeedRecord:
    """Immutable official State or Union Territory definition."""

    state_code: str
    lgd_code: int
    entity_type: Literal["state", "union_territory"]
    name_en: str


# Canonical 36 Jurisdictions: 28 States + 8 Union Territories (Government of India LGD).
ALL_INDIA_STATES_AND_UTS: tuple[StateSeedRecord, ...] = (
    # 28 States
    StateSeedRecord("IN-AP", 28, "state", "Andhra Pradesh"),
    StateSeedRecord("IN-AR", 12, "state", "Arunachal Pradesh"),
    StateSeedRecord("IN-AS", 18, "state", "Assam"),
    StateSeedRecord("IN-BR", 10, "state", "Bihar"),
    StateSeedRecord("IN-CG", 22, "state", "Chhattisgarh"),
    StateSeedRecord("IN-GA", 30, "state", "Goa"),
    StateSeedRecord("IN-GJ", 24, "state", "Gujarat"),
    StateSeedRecord("IN-HR", 6, "state", "Haryana"),
    StateSeedRecord("IN-HP", 2, "state", "Himachal Pradesh"),
    StateSeedRecord("IN-JH", 20, "state", "Jharkhand"),
    StateSeedRecord("IN-KA", 29, "state", "Karnataka"),
    StateSeedRecord("IN-KL", 32, "state", "Kerala"),
    StateSeedRecord("IN-MP", 23, "state", "Madhya Pradesh"),
    StateSeedRecord("IN-MH", 27, "state", "Maharashtra"),
    StateSeedRecord("IN-MN", 14, "state", "Manipur"),
    StateSeedRecord("IN-ML", 17, "state", "Meghalaya"),
    StateSeedRecord("IN-MZ", 15, "state", "Mizoram"),
    StateSeedRecord("IN-NL", 13, "state", "Nagaland"),
    StateSeedRecord("IN-OD", 21, "state", "Odisha"),
    StateSeedRecord("IN-PB", 3, "state", "Punjab"),
    StateSeedRecord("IN-RJ", 8, "state", "Rajasthan"),
    StateSeedRecord("IN-SK", 11, "state", "Sikkim"),
    StateSeedRecord("IN-TN", 33, "state", "Tamil Nadu"),
    StateSeedRecord("IN-TG", 36, "state", "Telangana"),
    StateSeedRecord("IN-TR", 16, "state", "Tripura"),
    StateSeedRecord("IN-UP", 9, "state", "Uttar Pradesh"),
    StateSeedRecord("IN-UT", 5, "state", "Uttarakhand"),
    StateSeedRecord("IN-WB", 19, "state", "West Bengal"),
    # 8 Union Territories
    StateSeedRecord("IN-AN", 35, "union_territory", "Andaman And Nicobar Islands"),
    StateSeedRecord("IN-CH", 4, "union_territory", "Chandigarh"),
    StateSeedRecord(
        "IN-DH", 38, "union_territory", "The Dadra And Nagar Haveli And Daman And Diu"
    ),
    StateSeedRecord("IN-DL", 7, "union_territory", "Delhi"),
    StateSeedRecord("IN-JK", 1, "union_territory", "Jammu And Kashmir"),
    StateSeedRecord("IN-LA", 37, "union_territory", "Ladakh"),
    StateSeedRecord("IN-LD", 31, "union_territory", "Lakshadweep"),
    StateSeedRecord("IN-PY", 34, "union_territory", "Puducherry"),
)

STATE_BY_LGD_CODE: dict[int, StateSeedRecord] = {
    rec.lgd_code: rec for rec in ALL_INDIA_STATES_AND_UTS
}
STATE_BY_ISO_CODE: dict[str, StateSeedRecord] = {
    rec.state_code: rec for rec in ALL_INDIA_STATES_AND_UTS
}


def validate_india_coordinates(lat: float, lon: float) -> bool:
    """Return True iff coordinates lie inside India's coarse WGS84 bounding box."""
    return (INDIA_MIN_LAT <= lat <= INDIA_MAX_LAT) and (INDIA_MIN_LON <= lon <= INDIA_MAX_LON)


def format_point_wkt(lat: float, lon: float) -> str:
    """Format validated lat/lon into EWKT for WGS84 SRID 4326."""
    if not validate_india_coordinates(lat, lon):
        raise ValueError(
            f"Coordinates ({lat}, {lon}) fall outside India WGS84 bounding box "
            f"[{INDIA_MIN_LAT}..{INDIA_MAX_LAT}, {INDIA_MIN_LON}..{INDIA_MAX_LON}]."
        )
    return f"SRID={INDIA_WGS84_SRID};POINT({lon} {lat})"
