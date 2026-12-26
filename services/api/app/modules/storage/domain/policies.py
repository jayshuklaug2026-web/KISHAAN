"""Domain policies, MIME/size rules, filename normalization, and magic-byte validators."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from urllib.parse import quote

from app.core.errors import DomainValidationError

MAX_HEADER_INSPECTION_BYTES = 8192
MIN_REPLAY_TTL_SECONDS = 15
VERIFYING_LEASE_SECONDS = 30
QUOTA_MAX_ACTIVE_ASSETS = 100
QUOTA_MAX_ACTIVE_BYTES = 500 * 1024 * 1024

ALLOWED_UPLOAD_ROLES: frozenset[str] = frozenset(
    {"farmer", "landowner", "business", "verifier", "admin"}
)

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_PDF_MAGIC_RE = re.compile(rb"^%PDF-[12]\.[0-9]")
_BIDI_AND_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


@dataclass(frozen=True, slots=True)
class CategoryPolicy:
    """Validation policy for an allowed asset category."""

    code: str
    allowed_mimes: frozenset[str]
    max_size_bytes: int


CATEGORY_POLICIES: dict[str, CategoryPolicy] = {
    "farmer_profile_image": CategoryPolicy(
        code="farmer_profile_image",
        allowed_mimes=frozenset({"image/jpeg", "image/png", "image/webp"}),
        max_size_bytes=5 * 1024 * 1024,
    ),
    "crop_farm_photo": CategoryPolicy(
        code="crop_farm_photo",
        allowed_mimes=frozenset({"image/jpeg", "image/png", "image/webp"}),
        max_size_bytes=8 * 1024 * 1024,
    ),
    "land_ownership_document": CategoryPolicy(
        code="land_ownership_document",
        allowed_mimes=frozenset({"application/pdf", "image/jpeg", "image/png"}),
        max_size_bytes=15 * 1024 * 1024,
    ),
    "agricultural_document": CategoryPolicy(
        code="agricultural_document",
        allowed_mimes=frozenset({"application/pdf", "image/jpeg", "image/png"}),
        max_size_bytes=15 * 1024 * 1024,
    ),
    "identity_verification_evidence": CategoryPolicy(
        code="identity_verification_evidence",
        allowed_mimes=frozenset({"application/pdf", "image/jpeg", "image/png"}),
        max_size_bytes=10 * 1024 * 1024,
    ),
    "application_supporting_document": CategoryPolicy(
        code="application_supporting_document",
        allowed_mimes=frozenset({"application/pdf", "image/jpeg", "image/png"}),
        max_size_bytes=15 * 1024 * 1024,
    ),
    "general_attachment": CategoryPolicy(
        code="general_attachment",
        allowed_mimes=frozenset({"application/pdf", "image/jpeg", "image/png", "image/webp"}),
        max_size_bytes=10 * 1024 * 1024,
    ),
}


def validate_category_and_upload_declaration(
    *, category: str, declared_content_type: str, declared_size_bytes: int
) -> CategoryPolicy:
    """Validate category, declared MIME allowlist, and single-part size bounds."""
    policy = CATEGORY_POLICIES.get(category)
    if policy is None:
        raise DomainValidationError(f"Unsupported storage asset category: '{category}'.")
    normalized_mime = declared_content_type.strip().lower()
    if normalized_mime not in policy.allowed_mimes:
        raise DomainValidationError(
            f"Content type '{normalized_mime}' is not allowed for category '{category}'."
        )
    if declared_size_bytes <= 0 or declared_size_bytes > policy.max_size_bytes:
        raise DomainValidationError(
            f"File size must be between 1 and {policy.max_size_bytes} bytes for '{category}'."
        )
    return policy


def sanitize_original_filename(raw_filename: str) -> str:
    """Strip path traversal, null bytes, control/bidi chars, and clamp basename to 120 chars."""
    normalized = unicodedata.normalize("NFC", raw_filename)
    cleaned = _BIDI_AND_CONTROL_RE.sub("", normalized)
    cleaned = cleaned.replace("\\", "/")
    basename = PurePosixPath(cleaned).name
    basename = basename.lstrip(".").strip()
    basename = re.sub(r'["\';]', "_", basename)
    if not basename or basename in {".", ".."}:
        return "upload.bin"
    if len(basename) > 120:
        stem = basename[:100].rstrip(".")
        suffix = PurePosixPath(basename).suffix[:19]
        return f"{stem}{suffix}" if stem else basename[:120]
    return basename


def format_content_disposition_attachment(raw_filename: str) -> str:
    """Format RFC 6266 / RFC 5987 ASCII-safe Content-Disposition attachment header."""
    clean_name = sanitize_original_filename(raw_filename)
    ascii_chars = [
        ch if 32 <= ord(ch) <= 126 and ch not in {'"', ";", "\\"} else "_" for ch in clean_name
    ]
    ascii_fallback = "".join(ascii_chars).strip("_.")
    suffix = PurePosixPath(clean_name).suffix
    ascii_suffix = "".join(
        ch if 32 <= ord(ch) <= 126 and ch not in {'"', ";", "\\"} else "" for ch in suffix
    )
    if not ascii_fallback or set(ascii_chars) <= {"_", "."}:
        ascii_fallback = f"download{ascii_suffix}" if ascii_suffix else "download.bin"
    elif ascii_suffix and not ascii_fallback.endswith(ascii_suffix):
        ascii_fallback = f"{ascii_fallback}{ascii_suffix}"

    if clean_name == ascii_fallback:
        return f'attachment; filename="{ascii_fallback}"'

    utf8_quoted = quote(clean_name, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{utf8_quoted}"


def generate_quarantine_key(*, now: datetime, asset_id: uuid.UUID) -> str:
    """Generate zero-PII opaque quarantine object key."""
    return f"quarantine/{now:%Y/%m}/{asset_id.hex}"


def generate_private_dest_key(
    *, category: str, now: datetime, asset_id: uuid.UUID, lease_token: uuid.UUID
) -> str:
    """Generate lease-isolated opaque private object key (S2-3C-01)."""
    return f"private/{category}/{now:%Y/%m}/{asset_id}/{lease_token.hex}"


def detect_magic_content_type(header_bytes: bytes) -> str | None:
    """Verify binary format magic bytes on <=8 KB header slice only (P3C-F02)."""
    if len(header_bytes) >= 3 and header_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(header_bytes) >= 8 and header_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(header_bytes) >= 12 and header_bytes[:4] == b"RIFF" and header_bytes[8:12] == b"WEBP":
        return "image/webp"
    if _PDF_MAGIC_RE.match(header_bytes):
        return "application/pdf"
    return None


def validate_sha256_hex(declared_sha256: str | None) -> str | None:
    """Validate optional 64-char lowercase hex SHA-256 string."""
    if declared_sha256 is None:
        return None
    cleaned = declared_sha256.strip().lower()
    if not _SHA256_HEX_RE.match(cleaned):
        raise DomainValidationError("declared_sha256 must be a 64-character lowercase hex digest.")
    return cleaned


def sha256_hex_to_base64(sha256_hex: str) -> str:
    """Convert 64-char hex SHA-256 to Base64 digest for S3/R2 x-amz-checksum-sha256."""
    return base64.b64encode(bytes.fromhex(sha256_hex)).decode("ascii")


def sha256_base64_to_hex(checksum_b64: str) -> str:
    """Decode Base64 S3 ChecksumSHA256 back to lowercase 64-char hex."""
    raw = base64.b64decode(checksum_b64, validate=True)
    if len(raw) != 32:
        raise ValueError("Invalid SHA-256 Base64 digest length.")
    return raw.hex()


def compute_initiation_payload_hash(
    *,
    category: str,
    declared_content_type: str,
    declared_size_bytes: int,
    declared_sha256: str | None,
) -> str:
    """Compute canonical SHA-256 over immutable initiation fields for idempotency mismatch."""
    canonical = json.dumps(
        {
            "category": category,
            "declared_content_type": declared_content_type.strip().lower(),
            "declared_size_bytes": declared_size_bytes,
            "declared_sha256": declared_sha256,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def hash_idempotency_key(*, owner_user_id: uuid.UUID, idempotency_key: str) -> str:
    """Compute SHA-256 scoped to (owner_user_id + Idempotency-Key)."""
    raw = f"{owner_user_id}:{idempotency_key.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def make_scan_job_idempotency_key(asset_id: uuid.UUID, etag: str | None) -> str:
    """Compute bounded <=128-char scan idempotency key preserving asset prefix for cancellation."""
    digest = hashlib.sha256((etag or "").encode("utf-8")).hexdigest()[:24]
    return f"scan:{asset_id}:{digest}"


def make_purge_job_idempotency_key(bucket: str, object_key: str) -> str:
    """Compute fixed-length opaque idempotency key for purge_r2_object worker jobs."""
    digest = hashlib.sha256(f"{bucket}:{object_key}".encode()).hexdigest()[:48]
    return f"purge:{digest}"


# Authoritative formal DPO retention policy registry (UD-3C-03).
# Remains strictly empty until formal signed DPO policy schedule records are approved.
FORMALLY_APPROVED_DPO_POLICY_RECORDS: frozenset[tuple[str, str]] = frozenset()

_APPROVAL_REF_PLACEHOLDERS: frozenset[str] = frozenset(
    {"", "placeholder", "todo", "tbd", "changeme", "none", "null", "false", "true"}
)


def parse_dpo_approval_metadata(
    *,
    approval_reference: str,
    approved_at_raw: str,
    approved_by_role: str,
    policy_sha256: str,
) -> tuple[str, datetime, str, str] | None:
    """Validate structural DPO approval metadata without implying authorization itself."""
    ref = approval_reference.strip()
    role = approved_by_role.strip()
    digest = policy_sha256.strip().lower()
    ts_raw = approved_at_raw.strip()
    if (
        len(ref) < 8
        or ref.lower() in _APPROVAL_REF_PLACEHOLDERS
        or not role
        or role.lower() in _APPROVAL_REF_PLACEHOLDERS
        or not _SHA256_HEX_RE.fullmatch(digest)
        or not ts_raw
    ):
        return None
    normalized_ts = ts_raw[:-1] + "+00:00" if ts_raw.endswith(("Z", "z")) else ts_raw
    try:
        parsed_dt = datetime.fromisoformat(normalized_ts)
    except ValueError:
        return None
    if parsed_dt.tzinfo is None:
        return None
    return ref, parsed_dt, role, digest


def is_superseded_original_purge_authorized(
    *,
    technical_flag_enabled: bool,
    approval_reference: str = "",
    approved_at_raw: str = "",
    approved_by_role: str = "",
    policy_sha256: str = "",
    verified_records: frozenset[tuple[str, str]] | None = None,
) -> bool:
    """Distinguish runtime enforcement from boolean config by requiring verified DPO evidence.

    Superseded-original deletion is permitted ONLY when ALL three barriers pass:
    1. Technical configuration enables the feature (``technical_flag_enabled=True``).
    2. Complete non-placeholder approval metadata parses cleanly.
    3. ``(approval_reference, policy_sha256)`` matches a formally registered approval record
       in ``verified_records`` (defaults strictly to ``FORMALLY_APPROVED_DPO_POLICY_RECORDS``).
    """
    if not technical_flag_enabled:
        return False
    parsed = parse_dpo_approval_metadata(
        approval_reference=approval_reference,
        approved_at_raw=approved_at_raw,
        approved_by_role=approved_by_role,
        policy_sha256=policy_sha256,
    )
    if parsed is None:
        return False
    ref, _approved_dt, _role, digest = parsed
    authority_set = (
        verified_records
        if verified_records is not None
        else FORMALLY_APPROVED_DPO_POLICY_RECORDS
    )
    return (ref, digest) in authority_set
