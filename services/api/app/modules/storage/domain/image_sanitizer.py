"""Domain protocols and typed outcomes for server-side image sanitization."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class SanitizedImageResult:
    """Verified metadata-stripped re-encoded image payload."""

    data: bytes
    content_type: str
    sha256_hex: str
    sha256_b64: str
    size_bytes: int
    width: int
    height: int
    verified_clean_metadata: bool = True


class ImageSanitizationError(Exception):
    """Fail-closed non-PII exception raised on invalid or unsafe image payloads."""

    def __init__(
        self,
        error_code: str,
        safe_summary: str,
        *,
        permanent: bool = True,
    ) -> None:
        super().__init__(safe_summary)
        self.error_code = error_code.strip().upper()[:64] or "IMAGE_SANITIZATION_FAILED"
        self.safe_summary = safe_summary
        self.permanent = permanent


class ImageSanitizer(Protocol):
    """Abstract image decoder, EXIF/GPS stripper, and re-encoder."""

    async def sanitize(
        self,
        data: bytes,
        *,
        expected_content_type: str,
        max_size_bytes: int,
    ) -> SanitizedImageResult:
        """Validate, strip metadata, re-encode, and verify an untrusted image payload."""
        ...
