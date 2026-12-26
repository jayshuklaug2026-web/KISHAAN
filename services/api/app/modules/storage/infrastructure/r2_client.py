"""Boto3/Botocore Cloudflare R2 adapter complying with T3-3C-01 checksum semantics."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
from collections.abc import AsyncIterator
from pathlib import PurePosixPath
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import Settings
from app.core.errors import (
    ConflictError,
    DomainValidationError,
    ExternalServiceUnavailableError,
    NotFoundError,
)
from app.core.logging import get_logger
from app.modules.storage.domain.policies import (
    format_content_disposition_attachment,
    sha256_hex_to_base64,
)
from app.modules.storage.domain.storage_client import (
    ObjectHeadMetadata,
    PresignedUploadData,
    PutObjectMetadata,
)

logger = get_logger(__name__)


def _client_error_status_and_code(exc: ClientError) -> tuple[int | None, str]:
    response: dict[str, Any] = getattr(exc, "response", {}) or {}
    meta = response.get("ResponseMetadata", {})
    err = response.get("Error", {})
    status_code = meta.get("HTTPStatusCode")
    code = str(err.get("Code", ""))
    return (int(status_code) if status_code is not None else None), code


class Boto3R2ObjectStorageClient:
    """Production Cloudflare R2 S3-compatible client backed by pinned boto3/botocore."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        region_name: str,
        access_key_id: str,
        secret_access_key: str,
        boto_client: Any | None = None,
    ) -> None:
        if boto_client is not None:
            self._client = boto_client
        else:
            config = Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=2,
                read_timeout=5,
                retries={"max_attempts": 0},
            )
            self._client = boto3.client(
                "s3",
                endpoint_url=endpoint_url,
                region_name=region_name,
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
                config=config,
            )

    def generate_presigned_put(
        self,
        *,
        bucket: str,
        key: str,
        content_type: str,
        expires_in_seconds: int,
        checksum_sha256_b64: str | None = None,
    ) -> PresignedUploadData:
        # Pure in-memory CPU signing (no blocking network call).
        # T3-3C-01: never pass ChecksumType="FULL_OBJECT" with SHA256 on Cloudflare R2.
        params: dict[str, Any] = {
            "Bucket": bucket,
            "Key": key,
            "ContentType": content_type,
        }
        required_headers: dict[str, str] = {"Content-Type": content_type}
        if checksum_sha256_b64 is not None:
            params["ChecksumSHA256"] = checksum_sha256_b64
            required_headers["x-amz-checksum-sha256"] = checksum_sha256_b64

        url = str(
            self._client.generate_presigned_url(
                "put_object",
                Params=params,
                ExpiresIn=expires_in_seconds,
                HttpMethod="PUT",
            )
        )
        return PresignedUploadData(upload_url=url, required_headers=required_headers)

    def generate_presigned_get(
        self,
        *,
        bucket: str,
        key: str,
        filename: str,
        content_type: str,
        expires_in_seconds: int,
    ) -> str:
        disposition = format_content_disposition_attachment(filename)
        params: dict[str, Any] = {
            "Bucket": bucket,
            "Key": key,
            "ResponseContentDisposition": disposition,
            "ResponseContentType": content_type,
        }
        return str(
            self._client.generate_presigned_url(
                "get_object",
                Params=params,
                ExpiresIn=expires_in_seconds,
                HttpMethod="GET",
            )
        )

    async def head_object(self, *, bucket: str, key: str) -> ObjectHeadMetadata | None:
        def _run() -> dict[str, Any]:
            result: dict[str, Any] = self._client.head_object(
                Bucket=bucket,
                Key=key,
                ChecksumMode="ENABLED",
            )
            return result

        try:
            resp = await asyncio.to_thread(_run)
        except ClientError as exc:
            status_code, code = _client_error_status_and_code(exc)
            if status_code == 404 or code in {"404", "NoSuchKey", "NotFound"}:
                return None
            logger.error(
                "storage_r2_api_error", operation="head", status_code=status_code, code=code
            )
            raise ExternalServiceUnavailableError("Object storage inspection failed.") from None
        except BotoCoreError as exc:
            logger.error("storage_r2_api_error", operation="head", error_type=type(exc).__name__)
            raise ExternalServiceUnavailableError("Object storage service unavailable.") from None

        raw_etag = str(resp.get("ETag", "")).strip('"')
        checksum_b64 = resp.get("ChecksumSHA256")
        return ObjectHeadMetadata(
            content_length=int(resp.get("ContentLength", 0)),
            etag=raw_etag,
            checksum_sha256_b64=str(checksum_b64) if checksum_b64 else None,
        )

    async def get_object_range(
        self,
        *,
        bucket: str,
        key: str,
        byte_start: int = 0,
        byte_end: int = 8191,
    ) -> bytes:
        def _run() -> bytes:
            resp = self._client.get_object(
                Bucket=bucket,
                Key=key,
                Range=f"bytes={byte_start}-{byte_end}",
            )
            body = resp["Body"]
            try:
                data: bytes = body.read(byte_end - byte_start + 1)
                return data
            finally:
                close_fn = getattr(body, "close", None)
                if callable(close_fn):
                    close_fn()

        try:
            return await asyncio.to_thread(_run)
        except ClientError as exc:
            status_code, code = _client_error_status_and_code(exc)
            if status_code == 404 or code in {"404", "NoSuchKey", "NotFound"}:
                raise NotFoundError("Uploaded binary no longer present in quarantine.") from None
            logger.error(
                "storage_r2_api_error", operation="range_get", status_code=status_code, code=code
            )
            raise ExternalServiceUnavailableError(
                "Object storage range inspection failed."
            ) from None
        except BotoCoreError as exc:
            logger.error(
                "storage_r2_api_error", operation="range_get", error_type=type(exc).__name__
            )
            raise ExternalServiceUnavailableError("Object storage service unavailable.") from None

    async def get_object_stream(
        self,
        *,
        bucket: str,
        key: str,
        max_bytes: int,
        chunk_size: int = 65_536,
    ) -> AsyncIterator[bytes]:
        """Yield bounded object chunks without materializing the full object in memory."""
        if max_bytes <= 0 or chunk_size <= 0:
            raise DomainValidationError("Object stream size and chunk limits must be positive.")

        def _open_stream() -> Any:
            return self._client.get_object(Bucket=bucket, Key=key)

        try:
            resp = await asyncio.to_thread(_open_stream)
        except ClientError as exc:
            status_code, code = _client_error_status_and_code(exc)
            if status_code == 404 or code in {"404", "NoSuchKey", "NotFound"}:
                raise NotFoundError("Target storage object no longer exists.") from None
            logger.error(
                "storage_r2_api_error", operation="stream_get", status_code=status_code, code=code
            )
            raise ExternalServiceUnavailableError(
                "Object storage stream retrieval failed."
            ) from None
        except BotoCoreError as exc:
            logger.error(
                "storage_r2_api_error", operation="stream_get", error_type=type(exc).__name__
            )
            raise ExternalServiceUnavailableError("Object storage service unavailable.") from None

        body = resp["Body"]
        total_read = 0
        try:
            while True:
                remaining_plus_one = (max_bytes + 1) - total_read
                if remaining_plus_one <= 0:
                    raise DomainValidationError("Streamed object exceeded maximum byte limit.")
                to_read = min(chunk_size, remaining_plus_one)
                try:
                    chunk = await asyncio.to_thread(body.read, to_read)
                except ClientError as exc:
                    status_code, code = _client_error_status_and_code(exc)
                    logger.error(
                        "storage_r2_api_error",
                        operation="stream_read",
                        status_code=status_code,
                        code=code,
                    )
                    raise ExternalServiceUnavailableError(
                        "Object storage stream read failed."
                    ) from None
                except BotoCoreError as exc:
                    logger.error(
                        "storage_r2_api_error",
                        operation="stream_read",
                        error_type=type(exc).__name__,
                    )
                    raise ExternalServiceUnavailableError(
                        "Object storage service unavailable."
                    ) from None

                if not chunk:
                    break
                total_read += len(chunk)
                if total_read > max_bytes:
                    raise DomainValidationError("Streamed object exceeded maximum byte limit.")
                yield bytes(chunk)
        finally:
            close_fn = getattr(body, "close", None)
            if callable(close_fn):
                with contextlib.suppress(Exception):
                    close_fn()

    async def copy_object(
        self,
        *,
        bucket: str,
        source_key: str,
        dest_key: str,
        expected_etag: str,
        checksum_algorithm: str | None = None,
    ) -> None:
        def _run() -> None:
            kwargs: dict[str, Any] = {
                "Bucket": bucket,
                "Key": dest_key,
                "CopySource": {"Bucket": bucket, "Key": source_key},
                "CopySourceIfMatch": expected_etag,
                "MetadataDirective": "COPY",
            }
            if checksum_algorithm is not None:
                kwargs["ChecksumAlgorithm"] = checksum_algorithm
            self._client.copy_object(**kwargs)

        try:
            await asyncio.to_thread(_run)
        except ClientError as exc:
            status_code, code = _client_error_status_and_code(exc)
            if status_code == 412 or code == "PreconditionFailed":
                raise ConflictError("Quarantine object changed during verification.") from None
            if status_code == 404 or code in {"404", "NoSuchKey", "NotFound"}:
                raise NotFoundError("Quarantine object disappeared before promotion.") from None
            logger.error(
                "storage_r2_api_error", operation="copy", status_code=status_code, code=code
            )
            raise ExternalServiceUnavailableError("Object promotion failed.") from None
        except BotoCoreError as exc:
            logger.error("storage_r2_api_error", operation="copy", error_type=type(exc).__name__)
            raise ExternalServiceUnavailableError("Object storage service unavailable.") from None

    async def put_object(
        self,
        *,
        bucket: str,
        key: str,
        source_key: str | None = None,
        data: bytes,
        content_type: str,
        checksum_sha256_b64: str | None = None,
    ) -> PutObjectMetadata:
        if not key.startswith("private/") or ".." in PurePosixPath(key).parts:
            raise DomainValidationError(
                "Sanitized put_object destination key must reside strictly under private/."
            )
        if source_key is not None and key == source_key:
            raise DomainValidationError(
                "Sanitized destination key must differ from pre-sanitized source key."
            )
        if not data:
            raise DomainValidationError("Cannot persist empty sanitized object payload.")

        computed_b64 = sha256_hex_to_base64(hashlib.sha256(data).hexdigest())
        if checksum_sha256_b64 is not None and checksum_sha256_b64 != computed_b64:
            raise DomainValidationError("Sanitized object SHA-256 checksum mismatch.")

        def _run() -> dict[str, Any]:
            result: dict[str, Any] = self._client.put_object(
                Bucket=bucket,
                Key=key,
                Body=data,
                ContentType=content_type,
                ChecksumSHA256=computed_b64,
            )
            return result

        try:
            resp = await asyncio.to_thread(_run)
        except ClientError as exc:
            status_code, code = _client_error_status_and_code(exc)
            logger.error(
                "storage_r2_api_error", operation="put", status_code=status_code, code=code
            )
            raise ExternalServiceUnavailableError("Sanitized object persistence failed.") from None
        except BotoCoreError as exc:
            logger.error("storage_r2_api_error", operation="put", error_type=type(exc).__name__)
            raise ExternalServiceUnavailableError("Object storage service unavailable.") from None

        etag = str(resp.get("ETag", "")).strip().strip('"')
        if not etag:
            raise ExternalServiceUnavailableError(
                "Object storage did not confirm ETag after sanitized PutObject."
            )
        return PutObjectMetadata(
            content_length=len(data),
            etag=etag,
            checksum_sha256_b64=computed_b64,
        )

    async def delete_object(self, *, bucket: str, key: str) -> None:
        def _run() -> None:
            self._client.delete_object(Bucket=bucket, Key=key)

        try:
            await asyncio.to_thread(_run)
        except ClientError as exc:
            status_code, code = _client_error_status_and_code(exc)
            if status_code == 404 or code in {"404", "NoSuchKey", "NotFound"}:
                return
            logger.error(
                "storage_r2_api_error", operation="delete", status_code=status_code, code=code
            )
            raise ExternalServiceUnavailableError("Object storage delete failed.") from None
        except BotoCoreError as exc:
            logger.error("storage_r2_api_error", operation="delete", error_type=type(exc).__name__)
            raise ExternalServiceUnavailableError("Object storage service unavailable.") from None


class DisabledR2ObjectStorageClient:
    """Fail-closed placeholder when R2 is disabled or credentials are missing."""

    def generate_presigned_put(
        self,
        *,
        bucket: str,
        key: str,
        content_type: str,
        expires_in_seconds: int,
        checksum_sha256_b64: str | None = None,
    ) -> PresignedUploadData:
        raise ExternalServiceUnavailableError("Object storage is disabled or not configured.")

    def generate_presigned_get(
        self,
        *,
        bucket: str,
        key: str,
        filename: str,
        content_type: str,
        expires_in_seconds: int,
    ) -> str:
        raise ExternalServiceUnavailableError("Object storage is disabled or not configured.")

    async def head_object(self, *, bucket: str, key: str) -> ObjectHeadMetadata | None:
        raise ExternalServiceUnavailableError("Object storage is disabled or not configured.")

    async def get_object_range(
        self,
        *,
        bucket: str,
        key: str,
        byte_start: int = 0,
        byte_end: int = 8191,
    ) -> bytes:
        raise ExternalServiceUnavailableError("Object storage is disabled or not configured.")

    async def get_object_stream(
        self,
        *,
        bucket: str,
        key: str,
        max_bytes: int,
        chunk_size: int = 65_536,
    ) -> AsyncIterator[bytes]:
        _ = (bucket, key, max_bytes, chunk_size)
        raise ExternalServiceUnavailableError("Object storage is disabled or not configured.")
        yield b""  # pragma: no cover - typed async generator marker

    async def copy_object(
        self,
        *,
        bucket: str,
        source_key: str,
        dest_key: str,
        expected_etag: str,
        checksum_algorithm: str | None = None,
    ) -> None:
        raise ExternalServiceUnavailableError("Object storage is disabled or not configured.")

    async def put_object(
        self,
        *,
        bucket: str,
        key: str,
        source_key: str | None = None,
        data: bytes,
        content_type: str,
        checksum_sha256_b64: str | None = None,
    ) -> PutObjectMetadata:
        raise ExternalServiceUnavailableError("Object storage is disabled or not configured.")

    async def delete_object(self, *, bucket: str, key: str) -> None:
        raise ExternalServiceUnavailableError("Object storage is disabled or not configured.")


def build_r2_storage_client(
    settings: Settings,
) -> Boto3R2ObjectStorageClient | DisabledR2ObjectStorageClient:
    """Return configured R2 client or fail-closed disabled adapter."""
    if (
        not settings.object_storage_enabled
        or not settings.object_storage_endpoint.strip()
        or not settings.object_storage_access_key_id.strip()
        or not settings.object_storage_secret_access_key.strip()
    ):
        return DisabledR2ObjectStorageClient()

    return Boto3R2ObjectStorageClient(
        endpoint_url=settings.object_storage_endpoint.strip(),
        region_name=settings.object_storage_region.strip() or "auto",
        access_key_id=settings.object_storage_access_key_id.strip(),
        secret_access_key=settings.object_storage_secret_access_key.strip(),
    )
