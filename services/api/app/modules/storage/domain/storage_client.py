"""Domain protocol and typed DTOs for S3/Cloudflare R2 object storage operations."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class PresignedUploadData:
    """Presigned single-part PUT URL and browser-safe required headers."""

    upload_url: str
    required_headers: dict[str, str]


@dataclass(frozen=True, slots=True)
class ObjectHeadMetadata:
    """Verified metadata returned from HeadObject(ChecksumMode='ENABLED')."""

    content_length: int
    etag: str
    checksum_sha256_b64: str | None = None


@dataclass(frozen=True, slots=True)
class PutObjectMetadata:
    """Verified metadata returned from sanitized PutObject."""

    content_length: int
    etag: str
    checksum_sha256_b64: str | None = None


class ObjectStorageClient(Protocol):
    """Abstract S3-compatible client boundary isolating boto3/R2 network operations."""

    def generate_presigned_put(
        self,
        *,
        bucket: str,
        key: str,
        content_type: str,
        expires_in_seconds: int,
        checksum_sha256_b64: str | None = None,
    ) -> PresignedUploadData: ...

    def generate_presigned_get(
        self,
        *,
        bucket: str,
        key: str,
        filename: str,
        content_type: str,
        expires_in_seconds: int,
    ) -> str: ...

    async def head_object(self, *, bucket: str, key: str) -> ObjectHeadMetadata | None: ...

    async def get_object_range(
        self,
        *,
        bucket: str,
        key: str,
        byte_start: int = 0,
        byte_end: int = 8191,
    ) -> bytes: ...

    def get_object_stream(
        self,
        *,
        bucket: str,
        key: str,
        max_bytes: int,
        chunk_size: int = 65_536,
    ) -> AsyncIterator[bytes]: ...

    async def copy_object(
        self,
        *,
        bucket: str,
        source_key: str,
        dest_key: str,
        expected_etag: str,
        checksum_algorithm: str | None = None,
    ) -> None: ...

    async def put_object(
        self,
        *,
        bucket: str,
        key: str,
        source_key: str | None = None,
        data: bytes,
        content_type: str,
        checksum_sha256_b64: str | None = None,
    ) -> PutObjectMetadata: ...

    async def delete_object(self, *, bucket: str, key: str) -> None: ...
