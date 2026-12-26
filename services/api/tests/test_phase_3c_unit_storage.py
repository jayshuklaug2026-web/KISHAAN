"""Comprehensive Phase 3C unit, security, fencing, and boto3 contract tests (Scenarios 1-31)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.core.database import Base, get_engine
from app.core.errors import DomainValidationError, NotFoundError
from app.core.logging import redact_pii_processor
from app.core.security import create_access_token
from app.core.uow import AsyncUnitOfWork, SqlAlchemyUnitOfWork
from app.main import create_app
from app.modules.admin.infrastructure.models import AdministrativeRecord
from app.modules.auth.infrastructure.models import AuthAuditLog, RefreshToken
from app.modules.notifications.infrastructure.models import OutboxEvent
from app.modules.storage.application.service import (
    ReconcileSummary,
    StorageService,
    get_storage_service_dep,
)
from app.modules.storage.domain.policies import (
    format_content_disposition_attachment,
    sha256_hex_to_base64,
)
from app.modules.storage.domain.storage_client import (
    ObjectHeadMetadata,
    PresignedUploadData,
    PutObjectMetadata,
)
from app.modules.storage.infrastructure.models import StorageAccessLog, StorageObject
from app.modules.storage.infrastructure.r2_client import Boto3R2ObjectStorageClient
from app.modules.storage.infrastructure.rate_limiter import StorageRateLimiter
from app.modules.users.application.service import (
    UserProfileService,
    get_user_profile_service_dep,
)
from app.modules.users.infrastructure.models import Role, User, UserProfile, UserRole
from app.modules.worker.infrastructure.models import WorkerJob


async def _init_sqlite_storage_schema() -> None:
    """Create Phase 3B + 3C tables inside per-test isolated SQLite DB."""
    target_tables = [
        Role.__table__,
        User.__table__,
        UserRole.__table__,
        UserProfile.__table__,
        RefreshToken.__table__,
        AuthAuditLog.__table__,
        AdministrativeRecord.__table__,
        OutboxEvent.__table__,
        WorkerJob.__table__,
        StorageObject.__table__,
        StorageAccessLog.__table__,
    ]
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, target_tables))


@dataclass
class _StoredBlob:
    data: bytes
    etag: str
    checksum_sha256_b64: str | None = None
    content_type: str = "application/octet-stream"


class FakeR2StorageClient:
    """Deterministic in-memory S3/R2 stub supporting barriers and fault injection."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], _StoredBlob] = {}
        self.put_calls: list[dict[str, Any]] = []
        self.put_object_calls: list[dict[str, Any]] = []
        self.get_calls: list[dict[str, Any]] = []
        self.head_calls: list[dict[str, Any]] = []
        self.copy_calls: list[dict[str, Any]] = []
        self.delete_calls: list[dict[str, Any]] = []
        self.streams_opened = 0
        self.streams_closed = 0
        self.fail_head = False
        self.fail_copy = False
        self.fail_put = False
        self.fail_delete = False
        self.head_delay_seconds = 0.0
        self.head_entered_event: asyncio.Event | None = None
        self.head_pause_event: asyncio.Event | None = None
        self.pause_first_head_only = True
        self._head_counter = 0
        self.copy_pause_event: asyncio.Event | None = None
        self.copy_entered_event: asyncio.Event | None = None
        self.pause_after_copy = False
        self.pause_first_copy_only = True
        self._copy_counter = 0

    def seed_object(
        self,
        *,
        bucket: str,
        key: str,
        data: bytes,
        include_sha256: bool = True,
        override_sha256_b64: str | None = None,
    ) -> None:
        etag = hashlib.md5(data, usedforsecurity=False).hexdigest()
        sha256_b64 = (
            sha256_hex_to_base64(hashlib.sha256(data).hexdigest()) if include_sha256 else None
        )
        b64 = override_sha256_b64 if override_sha256_b64 is not None else sha256_b64
        self.objects[(bucket, key)] = _StoredBlob(data=data, etag=etag, checksum_sha256_b64=b64)

    def generate_presigned_put(
        self,
        *,
        bucket: str,
        key: str,
        content_type: str,
        expires_in_seconds: int,
        checksum_sha256_b64: str | None = None,
    ) -> PresignedUploadData:
        self.put_calls.append(
            {
                "bucket": bucket,
                "key": key,
                "content_type": content_type,
                "expires_in": expires_in_seconds,
                "checksum_sha256_b64": checksum_sha256_b64,
            }
        )
        headers: dict[str, str] = {"Content-Type": content_type}
        if checksum_sha256_b64 is not None:
            headers["x-amz-checksum-sha256"] = checksum_sha256_b64
        url = (
            f"https://acct.r2.cloudflarestorage.com/{bucket}/{key}"
            f"?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires={expires_in_seconds}"
            "&X-Amz-Signature=deadbeefsecret"
        )
        return PresignedUploadData(upload_url=url, required_headers=headers)

    def generate_presigned_get(
        self,
        *,
        bucket: str,
        key: str,
        filename: str,
        content_type: str,
        expires_in_seconds: int,
    ) -> str:
        self.get_calls.append(
            {
                "bucket": bucket,
                "key": key,
                "filename": filename,
                "content_type": content_type,
                "expires_in": expires_in_seconds,
            }
        )
        return (
            f"https://acct.r2.cloudflarestorage.com/{bucket}/{key}"
            f"?response-content-disposition=attachment%3B%20filename%3D%22{filename}%22"
            f"&X-Amz-Expires={expires_in_seconds}&X-Amz-Signature=deadbeefsecret"
        )

    async def head_object(self, *, bucket: str, key: str) -> ObjectHeadMetadata | None:
        from app.core.errors import ExternalServiceUnavailableError

        self._head_counter += 1
        call_num = self._head_counter
        self.head_calls.append({"bucket": bucket, "key": key, "checksum_mode": "ENABLED"})
        if self.head_pause_event is not None and (not self.pause_first_head_only or call_num == 1):
            if self.head_entered_event is not None:
                self.head_entered_event.set()
            await self.head_pause_event.wait()
        if self.head_delay_seconds > 0:
            await asyncio.sleep(self.head_delay_seconds)
        if self.fail_head:
            raise ExternalServiceUnavailableError("Simulated R2 HeadObject outage.")
        blob = self.objects.get((bucket, key))
        if blob is None:
            return None
        return ObjectHeadMetadata(
            content_length=len(blob.data),
            etag=blob.etag,
            checksum_sha256_b64=blob.checksum_sha256_b64,
        )

    async def get_object_range(
        self,
        *,
        bucket: str,
        key: str,
        byte_start: int = 0,
        byte_end: int = 8191,
    ) -> bytes:
        blob = self.objects.get((bucket, key))
        if blob is None:
            raise NotFoundError("Missing object in stub R2.")
        return blob.data[byte_start : byte_end + 1]

    async def get_object_stream(
        self,
        *,
        bucket: str,
        key: str,
        max_bytes: int,
        chunk_size: int = 65_536,
    ) -> AsyncIterator[bytes]:
        blob = self.objects.get((bucket, key))
        if blob is None:
            raise NotFoundError("Missing object in stub R2.")
        self.streams_opened += 1
        total = 0
        try:
            for offset in range(0, len(blob.data), chunk_size):
                piece = blob.data[offset : offset + chunk_size]
                total += len(piece)
                if total > max_bytes:
                    raise DomainValidationError("Streamed object exceeded maximum byte limit.")
                yield piece
        finally:
            self.streams_closed += 1

    async def copy_object(
        self,
        *,
        bucket: str,
        source_key: str,
        dest_key: str,
        expected_etag: str,
        checksum_algorithm: str | None = None,
    ) -> None:
        from app.core.errors import ConflictError, ExternalServiceUnavailableError, NotFoundError

        self._copy_counter += 1
        call_num = self._copy_counter
        self.copy_calls.append(
            {
                "bucket": bucket,
                "source_key": source_key,
                "dest_key": dest_key,
                "expected_etag": expected_etag,
                "checksum_algorithm": checksum_algorithm,
            }
        )
        if (
            self.copy_pause_event is not None
            and not self.pause_after_copy
            and (not self.pause_first_copy_only or call_num == 1)
        ):
            if self.copy_entered_event is not None:
                self.copy_entered_event.set()
            await self.copy_pause_event.wait()

        if self.fail_copy:
            raise ExternalServiceUnavailableError("Simulated R2 CopyObject outage.")
        src = self.objects.get((bucket, source_key))
        if src is None:
            raise NotFoundError("Missing quarantine object during copy.")
        if src.etag != expected_etag:
            raise ConflictError("ETag mismatch during CopyObject.")
        self.objects[(bucket, dest_key)] = _StoredBlob(
            data=src.data,
            etag=src.etag,
            checksum_sha256_b64=src.checksum_sha256_b64,
            content_type=src.content_type,
        )
        if (
            self.copy_pause_event is not None
            and self.pause_after_copy
            and (not self.pause_first_copy_only or call_num == 1)
        ):
            if self.copy_entered_event is not None:
                self.copy_entered_event.set()
            await self.copy_pause_event.wait()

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
        from app.core.errors import ExternalServiceUnavailableError

        self.put_object_calls.append(
            {
                "bucket": bucket,
                "key": key,
                "source_key": source_key,
                "size_bytes": len(data),
                "content_type": content_type,
                "checksum_sha256_b64": checksum_sha256_b64,
            }
        )
        if self.fail_put:
            raise ExternalServiceUnavailableError("Simulated R2 PutObject outage.")
        if not key.startswith("private/") or (source_key is not None and key == source_key):
            raise DomainValidationError("Invalid sanitized destination key.")
        etag = hashlib.md5(data, usedforsecurity=False).hexdigest()
        b64 = checksum_sha256_b64 or sha256_hex_to_base64(hashlib.sha256(data).hexdigest())
        self.objects[(bucket, key)] = _StoredBlob(
            data=data,
            etag=etag,
            checksum_sha256_b64=b64,
            content_type=content_type,
        )
        return PutObjectMetadata(
            content_length=len(data),
            etag=etag,
            checksum_sha256_b64=b64,
        )

    async def delete_object(self, *, bucket: str, key: str) -> None:
        from app.core.errors import ExternalServiceUnavailableError

        self.delete_calls.append({"bucket": bucket, "key": key})
        if self.fail_delete:
            raise ExternalServiceUnavailableError("Simulated R2 DeleteObject failure.")
        self.objects.pop((bucket, key), None)


class FakeStorageRateLimiter(StorageRateLimiter):
    """In-memory rate limiter avoiding live Redis during SQLite unit tests."""

    def __init__(self, *, max_uploads_user: int = 20, max_downloads_user: int = 120) -> None:
        super().__init__(client=None)
        self.upload_counts: dict[uuid.UUID, int] = {}
        self.download_counts: dict[uuid.UUID, int] = {}
        self.max_uploads_user = max_uploads_user
        self.max_downloads_user = max_downloads_user
        self.fail_redis = False

    async def enforce_upload_limits(self, *, user_id: uuid.UUID, ip_hash: str) -> None:
        del ip_hash
        from app.core.errors import ExternalServiceUnavailableError, TooManyRequestsError

        if self.fail_redis:
            raise ExternalServiceUnavailableError("Redis unavailable.")
        count = self.upload_counts.get(user_id, 0) + 1
        if count > self.max_uploads_user:
            raise TooManyRequestsError("Upload limit exceeded.", headers={"Retry-After": "3600"})
        self.upload_counts[user_id] = count

    async def enforce_download_limit(self, *, user_id: uuid.UUID) -> None:
        from app.core.errors import ExternalServiceUnavailableError, TooManyRequestsError

        if self.fail_redis:
            raise ExternalServiceUnavailableError("Redis unavailable.")
        count = self.download_counts.get(user_id, 0) + 1
        if count > self.max_downloads_user:
            raise TooManyRequestsError("Download limit exceeded.", headers={"Retry-After": "3600"})
        self.download_counts[user_id] = count


@dataclass
class _ClockController:
    now: datetime = field(default_factory=lambda: datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC))

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


async def _seed_user(
    role_codes: tuple[str, ...], *, is_active: bool = True
) -> tuple[uuid.UUID, str]:
    uid = uuid.uuid4()
    async with AsyncUnitOfWork() as uow:
        for code in ("farmer", "landowner", "business", "verifier", "admin"):
            if await uow.repo_session.get(Role, code) is None:
                uow.repo_session.add(Role(role_code=code, description=code))
        uow.repo_session.add(
            User(
                id=uid,
                phone_e164=f"+919{str(uid.int % 10**9).zfill(9)}",
                is_active=is_active,
                token_version=1,
            )
        )
        uow.repo_session.add(
            UserProfile(user_id=uid, full_name="Farmer Test", preferred_language="hi")
        )
        for role_code in role_codes:
            uow.repo_session.add(
                UserRole(
                    id=uuid.uuid4(),
                    user_id=uid,
                    role_code=role_code,
                    assigned_by=uid,
                    assigned_reason="test fixture assignment",
                )
            )
        await uow.commit()
    token = create_access_token(str(uid), list(role_codes), token_version=1)
    return uid, token


def _make_wired_app(
    *,
    fake_r2: FakeR2StorageClient,
    limiter: FakeStorageRateLimiter | None = None,
    clock: _ClockController | None = None,
    uow_factory: Callable[[], SqlAlchemyUnitOfWork] | None = None,
) -> FastAPI:
    app = create_app()
    rate_lim = limiter or FakeStorageRateLimiter()
    clk = clock or _ClockController()
    storage_svc = StorageService(
        storage_client=fake_r2,
        rate_limiter=rate_lim,
        uow_factory=uow_factory,
        clock=clk,
    )
    user_svc = UserProfileService(
        storage_client=fake_r2,
        uow_factory=uow_factory,
        clock=clk,
    )
    app.dependency_overrides[get_storage_service_dep] = lambda: storage_svc
    app.dependency_overrides[get_user_profile_service_dep] = lambda: user_svc
    return app


def _valid_pdf_bytes(version: str = "1.7") -> bytes:
    return f"%PDF-{version}\n1 0 obj\n<< /Type /Catalog >>\nendobj\n".encode("ascii")


def _valid_png_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake_png_body"


def _valid_jpeg_bytes() -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF_fake_jpeg"


def _valid_webp_bytes() -> bytes:
    return b"RIFF\x24\x00\x00\x00WEBP_fake_webp_payload"


async def _initiate_and_seed(
    client: AsyncClient,
    *,
    token: str,
    fake_r2: FakeR2StorageClient,
    category: str = "farmer_profile_image",
    mime: str = "image/png",
    data: bytes | None = None,
    filename: str = "avatar.png",
    idempotency_key: str | None = None,
    with_sha256: bool = False,
) -> dict[str, Any]:
    raw = data if data is not None else _valid_png_bytes()
    payload: dict[str, Any] = {
        "category": category,
        "declared_content_type": mime,
        "declared_size_bytes": len(raw),
        "original_filename": filename,
    }
    if with_sha256:
        payload["declared_sha256"] = hashlib.sha256(raw).hexdigest()
    headers = {"Authorization": f"Bearer {token}"}
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key

    resp = await client.post("/api/v1/storage/uploads", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    last_put = fake_r2.put_calls[-1]
    fake_r2.seed_object(
        bucket=last_put["bucket"],
        key=last_put["key"],
        data=raw,
        include_sha256=with_sha256,
    )
    return body


# ---------------------------------------------------------------------------
# Spec 28 + T3-3C-01: Real boto3 / botocore.stub.Stubber Verification
# ---------------------------------------------------------------------------


async def test_spec28_boto3_client_presign_head_checksum_and_copy_contract() -> None:
    """Verify real boto3/botocore sends ChecksumMode=ENABLED and never ChecksumType=FULL_OBJECT."""
    s3 = boto3.client(
        "s3",
        endpoint_url="https://acct123.r2.cloudflarestorage.com",
        region_name="auto",
        aws_access_key_id="test-key",
        aws_secret_access_key="test-secret",
    )
    adapter = Boto3R2ObjectStorageClient(
        endpoint_url="https://acct123.r2.cloudflarestorage.com",
        region_name="auto",
        access_key_id="test-key",
        secret_access_key="test-secret",
        boto_client=s3,
    )

    sample = _valid_png_bytes()
    b64 = sha256_hex_to_base64(hashlib.sha256(sample).hexdigest())
    presigned_put = adapter.generate_presigned_put(
        bucket="kishaan-private-dev",
        key="quarantine/2026/12/abc",
        content_type="image/png",
        expires_in_seconds=300,
        checksum_sha256_b64=b64,
    )
    assert "Content-Length" not in presigned_put.required_headers
    assert presigned_put.required_headers["x-amz-checksum-sha256"] == b64
    assert "FULL_OBJECT" not in presigned_put.upload_url

    presigned_get = adapter.generate_presigned_get(
        bucket="kishaan-private-dev",
        key="private/farmer_profile_image/2026/12/abc/tok",
        filename="my pic.png",
        content_type="image/png",
        expires_in_seconds=90,
    )
    assert "response-content-disposition=attachment" in presigned_get
    assert "X-Amz-Expires=90" in presigned_get

    with Stubber(s3) as stubber:
        stubber.add_response(
            "head_object",
            {"ContentLength": len(sample), "ETag": '"etag-1"', "ChecksumSHA256": b64},
            {
                "Bucket": "kishaan-private-dev",
                "Key": "quarantine/2026/12/abc",
                "ChecksumMode": "ENABLED",
            },
        )
        head = await adapter.head_object(bucket="kishaan-private-dev", key="quarantine/2026/12/abc")
        assert head is not None
        assert head.content_length == len(sample)
        assert head.etag == "etag-1"
        assert head.checksum_sha256_b64 == b64

        body_stream = io.BytesIO(sample[:16])
        stubber.add_response(
            "get_object",
            {"Body": body_stream},
            {
                "Bucket": "kishaan-private-dev",
                "Key": "quarantine/2026/12/abc",
                "Range": "bytes=0-8191",
            },
        )
        chunk = await adapter.get_object_range(
            bucket="kishaan-private-dev", key="quarantine/2026/12/abc"
        )
        assert chunk == sample[:16]

        stubber.add_response(
            "copy_object",
            {},
            {
                "Bucket": "kishaan-private-dev",
                "Key": "private/farmer_profile_image/2026/12/id/tok",
                "CopySource": {"Bucket": "kishaan-private-dev", "Key": "quarantine/2026/12/abc"},
                "CopySourceIfMatch": "etag-1",
                "MetadataDirective": "COPY",
                "ChecksumAlgorithm": "SHA256",
            },
        )
        await adapter.copy_object(
            bucket="kishaan-private-dev",
            source_key="quarantine/2026/12/abc",
            dest_key="private/farmer_profile_image/2026/12/id/tok",
            expected_etag="etag-1",
            checksum_algorithm="SHA256",
        )


# ---------------------------------------------------------------------------
# Scenarios 1 - 8: Auth, Verifier BOLA (P3C-F03), IDOR, Size/MIME/Magic, Expiry
# ---------------------------------------------------------------------------


async def test_scenarios_1_2_3_auth_verifier_bola_and_idor() -> None:
    """Scenarios 1, 2, 3: 401 auth, verifier BOLA blocked 403, cross-user IDOR blocked."""
    await _init_sqlite_storage_schema()
    owner_id, owner_tok = await _seed_user(("farmer",))
    other_id, other_tok = await _seed_user(("farmer",))
    _ver_id, verifier_tok = await _seed_user(("verifier",))
    fake_r2 = FakeR2StorageClient()
    app = _make_wired_app(fake_r2=fake_r2)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        # Scenario 1: unauthenticated upload -> 401
        r1 = await c.post(
            "/api/v1/storage/uploads",
            json={
                "category": "farmer_profile_image",
                "declared_content_type": "image/png",
                "declared_size_bytes": 100,
                "original_filename": "a.png",
            },
        )
        assert r1.status_code == 401

        # Owner initiates & completes private land_ownership_document
        init = await _initiate_and_seed(
            c,
            token=owner_tok,
            fake_r2=fake_r2,
            category="land_ownership_document",
            mime="application/pdf",
            data=_valid_pdf_bytes("2.0"),
            filename="7_12_deed.pdf",
        )
        asset_id = init["asset_id"]
        comp = await c.post(
            f"/api/v1/storage/uploads/{asset_id}/complete",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert comp.status_code == 200
        assert comp.json()["scan_status"] == "pending"

        # Scenario 2: unauthenticated & unassigned verifier BOLA blocked 401 / 403
        assert (await c.get(f"/api/v1/storage/assets/{asset_id}/download-url")).status_code == 401
        v_dl = await c.get(
            f"/api/v1/storage/assets/{asset_id}/download-url",
            headers={"Authorization": f"Bearer {verifier_tok}"},
        )
        assert v_dl.status_code == 403
        v_meta = await c.get(
            f"/api/v1/storage/assets/{asset_id}",
            headers={"Authorization": f"Bearer {verifier_tok}"},
        )
        assert v_meta.status_code == 403

        # Scenario 3: User B IDOR attempts across all asset routes & PATCH /users/me
        assert (
            await c.post(
                f"/api/v1/storage/uploads/{asset_id}/complete",
                headers={"Authorization": f"Bearer {other_tok}"},
            )
        ).status_code == 403
        assert (
            await c.post(
                f"/api/v1/storage/uploads/{asset_id}/cancel",
                headers={"Authorization": f"Bearer {other_tok}"},
            )
        ).status_code == 403
        assert (
            await c.get(
                f"/api/v1/storage/assets/{asset_id}",
                headers={"Authorization": f"Bearer {other_tok}"},
            )
        ).status_code == 403
        assert (
            await c.delete(
                f"/api/v1/storage/assets/{asset_id}",
                headers={"Authorization": f"Bearer {other_tok}"},
            )
        ).status_code == 403
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": asset_id},
                headers={"Authorization": f"Bearer {other_tok}"},
            )
        ).status_code == 403
        # Owner linking PDF document (non-image category) as avatar -> 422
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": asset_id},
                headers={"Authorization": f"Bearer {owner_tok}"},
            )
        ).status_code == 422
        del owner_id, other_id


async def test_scenarios_4_5_6_7_8_validation_magic_and_expiry() -> None:
    """Scenarios 4-8: oversize, invalid MIME, spoofed extension, PDF-1.x/2.0, expiry 410."""
    await _init_sqlite_storage_schema()
    _uid, token = await _seed_user(("farmer",))
    fake_r2 = FakeR2StorageClient()
    clock = _ClockController()
    app = _make_wired_app(fake_r2=fake_r2, clock=clock)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        # Scenario 5: Banned MIME image/svg+xml -> 422, 0 R2 calls
        bad_mime = await c.post(
            "/api/v1/storage/uploads",
            json={
                "category": "farmer_profile_image",
                "declared_content_type": "image/svg+xml",
                "declared_size_bytes": 200,
                "original_filename": "xss.svg",
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert bad_mime.status_code == 422
        assert fake_r2.put_calls == []

        # Scenario 4a: Exceeds 5 MiB category max -> 422
        too_big = await c.post(
            "/api/v1/storage/uploads",
            json={
                "category": "farmer_profile_image",
                "declared_content_type": "image/png",
                "declared_size_bytes": 5 * 1024 * 1024 + 1,
                "original_filename": "big.png",
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert too_big.status_code == 422

        # Scenario 4b: Declared 100 bytes, actual R2 object 200 bytes -> 422 + quarantine deleted
        mismatch_sz = await c.post(
            "/api/v1/storage/uploads",
            json={
                "category": "farmer_profile_image",
                "declared_content_type": "image/png",
                "declared_size_bytes": 100,
                "original_filename": "sneaky.png",
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert mismatch_sz.status_code == 201
        put_sz = fake_r2.put_calls[-1]
        fake_r2.seed_object(
            bucket=put_sz["bucket"], key=put_sz["key"], data=_valid_png_bytes() + b"x" * 180
        )
        comp_sz = await c.post(
            f"/api/v1/storage/uploads/{mismatch_sz.json()['asset_id']}/complete",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert comp_sz.status_code == 422
        assert (put_sz["bucket"], put_sz["key"]) not in fake_r2.objects

        # Scenario 6: Spoofed HTML bytes pretending to be JPEG -> 422
        spoof = await _initiate_and_seed(
            c,
            token=token,
            fake_r2=fake_r2,
            category="farmer_profile_image",
            mime="image/jpeg",
            data=b"<html><script>alert(1)</script></html>",
            filename="land_deed.jpg",
        )
        comp_spoof = await c.post(
            f"/api/v1/storage/uploads/{spoof['asset_id']}/complete",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert comp_spoof.status_code == 422

        # Scenario 7: Valid PDF-1.7, PDF-2.0, JPEG, PNG, WebP advance cleanly
        for cat, mime, payload_bytes, fname in (
            ("land_ownership_document", "application/pdf", _valid_pdf_bytes("1.7"), "deed1.pdf"),
            ("land_ownership_document", "application/pdf", _valid_pdf_bytes("2.0"), "deed2.pdf"),
            ("crop_farm_photo", "image/jpeg", _valid_jpeg_bytes(), "crop.jpg"),
            ("crop_farm_photo", "image/webp", _valid_webp_bytes(), "crop.webp"),
        ):
            ok_init = await _initiate_and_seed(
                c,
                token=token,
                fake_r2=fake_r2,
                category=cat,
                mime=mime,
                data=payload_bytes,
                filename=fname,
            )
            ok_comp = await c.post(
                f"/api/v1/storage/uploads/{ok_init['asset_id']}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert ok_comp.status_code == 200
            assert ok_comp.json()["verification_status"] == "signature_verified"
            assert ok_comp.json()["scan_status"] == "pending"

        # Scenario 8: Expired upload session past 300s -> 410 Gone
        exp_init = await _initiate_and_seed(
            c, token=token, fake_r2=fake_r2, filename="late.png"
        )
        clock.advance(301)
        exp_comp = await c.post(
            f"/api/v1/storage/uploads/{exp_init['asset_id']}/complete",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert exp_comp.status_code == 410


# ---------------------------------------------------------------------------
# Scenarios 9-14: Concurrency, R2/DB Faults, UoW #2 Quarantine Safety, Purge Pending
# ---------------------------------------------------------------------------


async def test_scenarios_9_10_11_12_13_14_concurrency_and_fault_injection() -> None:
    """Scenarios 9-14: concurrent /complete, R2/DB outage, UoW#2 rollback, delete retry."""
    await _init_sqlite_storage_schema()
    _uid, token = await _seed_user(("farmer",))
    fake_r2 = FakeR2StorageClient()
    app = _make_wired_app(fake_r2=fake_r2)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        # Scenario 9: active lease rejects competitors with 409 Retry-After: 2; repeat returns 200
        init9 = await _initiate_and_seed(c, token=token, fake_r2=fake_r2, filename="race.png")
        fake_r2.head_entered_event = asyncio.Event()
        fake_r2.head_pause_event = asyncio.Event()
        winner_task = asyncio.create_task(
            c.post(
                f"/api/v1/storage/uploads/{init9['asset_id']}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
        )
        await fake_r2.head_entered_event.wait()
        competitors = await asyncio.gather(
            *[
                c.post(
                    f"/api/v1/storage/uploads/{init9['asset_id']}/complete",
                    headers={"Authorization": f"Bearer {token}"},
                )
                for _ in range(4)
            ]
        )
        fake_r2.head_pause_event.set()
        winner_resp = await winner_task
        fake_r2.head_entered_event = None
        fake_r2.head_pause_event = None
        assert winner_resp.status_code == 200
        for comp_resp in competitors:
            assert comp_resp.status_code == 409
            assert comp_resp.headers.get("Retry-After") == "2"

        # Sequential repeat returns 200 idempotently
        repeat = await c.post(
            f"/api/v1/storage/uploads/{init9['asset_id']}/complete",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert repeat.status_code == 200

        # Scenario 10: R2 outage during /complete resets lease cleanly -> 503
        init10 = await _initiate_and_seed(c, token=token, fake_r2=fake_r2, filename="r2err.png")
        fake_r2.fail_head = True
        r10 = await c.post(
            f"/api/v1/storage/uploads/{init10['asset_id']}/complete",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r10.status_code == 503
        fake_r2.fail_head = False
        # Can retry cleanly after R2 recovers
        assert (
            await c.post(
                f"/api/v1/storage/uploads/{init10['asset_id']}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200

        # Scenario 13: R2 missing binary (404 from R2) -> 422 + lease reset to initiated
        init13 = await _initiate_and_seed(c, token=token, fake_r2=fake_r2, filename="missing.png")
        put13 = fake_r2.put_calls[-1]
        fake_r2.objects.pop((put13["bucket"], put13["key"]))
        r13 = await c.post(
            f"/api/v1/storage/uploads/{init13['asset_id']}/complete",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r13.status_code == 422

        # Scenario 14: DeleteObject fails -> DB committed deleted; reconciler clears flag
        fake_r2.fail_delete = True
        d14 = await c.delete(
            f"/api/v1/storage/assets/{init9['asset_id']}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert d14.status_code == 204
        assert (
            await c.get(
                f"/api/v1/storage/assets/{init9['asset_id']}/download-url",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 404
        fake_r2.fail_delete = False
        summary = await StorageService(storage_client=fake_r2).reconcile_storage()
        assert summary.purge_retried >= 1
        assert summary.purge_succeeded >= 1
        assert summary.purge_failed == 0

    # Scenario 11 & 12: UoW#2 commit error NEVER deletes quarantine_key
    class _FailingCommitUow(SqlAlchemyUnitOfWork):
        async def commit(self) -> None:
            raise OperationalError("SELECT 1", {}, Exception("simulated db drop"))

    # Scenario 11: DB commit fails during initiate_upload -> 503 and ZERO presigned URLs issued
    fake_r2_11 = FakeR2StorageClient()
    app_fail11 = _make_wired_app(
        fake_r2=fake_r2_11, uow_factory=lambda: _FailingCommitUow()
    )
    async with AsyncClient(transport=ASGITransport(app=app_fail11), base_url="http://test") as c11:
        r11 = await c11.post(
            "/api/v1/storage/uploads",
            json={
                "category": "farmer_profile_image",
                "declared_content_type": "image/png",
                "declared_size_bytes": 50,
                "original_filename": "uow1.png",
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r11.status_code == 503
        assert fake_r2_11.put_calls == []

    # Scenario 12: UoW#2 commit error NEVER deletes quarantine_key
    uow_calls = 0

    def _uow2_fails_factory() -> SqlAlchemyUnitOfWork:
        nonlocal uow_calls
        uow_calls += 1
        # Call 1 = complete UoW#1, Call 2 = complete UoW#2
        if uow_calls == 2:
            return _FailingCommitUow()
        return AsyncUnitOfWork()

    fake_r2_2 = FakeR2StorageClient()
    app_normal = _make_wired_app(fake_r2=fake_r2_2)
    async with AsyncClient(transport=ASGITransport(app=app_normal), base_url="http://test") as c:
        init12 = await _initiate_and_seed(c, token=token, fake_r2=fake_r2_2, filename="uow2.png")
    put12 = fake_r2_2.put_calls[-1]
    q_key = (put12["bucket"], put12["key"])

    app_fail2 = _make_wired_app(fake_r2=fake_r2_2, uow_factory=_uow2_fails_factory)
    async with AsyncClient(transport=ASGITransport(app=app_fail2), base_url="http://test") as c2:
        r12 = await c2.post(
            f"/api/v1/storage/uploads/{init12['asset_id']}/complete",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r12.status_code == 503
        # CRITICAL INVARIANT (P3C-F01): quarantine object STILL EXISTS!
        assert q_key in fake_r2_2.objects

    # Disabled R2 client in production fails closed 503 (Scenario 10 config check)
    prod_app = create_app()
    async with AsyncClient(transport=ASGITransport(app=prod_app), base_url="http://test") as cp:
        r_disabled = await cp.post(
            "/api/v1/storage/uploads",
            json={
                "category": "farmer_profile_image",
                "declared_content_type": "image/png",
                "declared_size_bytes": 50,
                "original_filename": "x.png",
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r_disabled.status_code == 503


# ---------------------------------------------------------------------------
# Scenarios 15-25: Signed Hygiene, Quarantine, DPDP, Reconciler, Filename, Idempotency, Quota,
# SHA256, Replay TTL Clamp, Admin Metadata Parity
# ---------------------------------------------------------------------------


async def test_scenarios_15_16_17_18_hygiene_quarantine_dpdp_reconcile() -> None:
    """Scenarios 15-18: URL scrubbing, admin quarantine, DPDP held/unheld, reconcile."""
    await _init_sqlite_storage_schema()
    uid, token = await _seed_user(("farmer",))
    _admin_id, admin_tok = await _seed_user(("admin",))
    fake_r2 = FakeR2StorageClient()
    clock = _ClockController()
    app = _make_wired_app(fake_r2=fake_r2, clock=clock)

    # Scenario 15: log redaction masks presigned URLs & X-Amz-Signature query params
    scrubbed = redact_pii_processor(
        None,  # type: ignore[arg-type]
        "info",
        {
            "event": "test",
            "download_url": "https://r2/x?X-Amz-Signature=supersecret",
            "nested": {"msg": "https://r2/y?X-Amz-Signature=anothersecret&X-Amz-Expires=90"},
        },
    )
    assert "supersecret" not in json.dumps(scrubbed)
    assert "anothersecret" not in json.dumps(scrubbed)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        # Avatar + unheld doc + held doc
        avatar_init = await _initiate_and_seed(c, token=token, fake_r2=fake_r2, filename="me.png")
        assert (
            await c.post(
                f"/api/v1/storage/uploads/{avatar_init['asset_id']}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200
        assert avatar_init["required_headers"].get("Content-Length") is None

        # Unscanned / unstripped asset cannot be linked as avatar (422) or downloaded (409)
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": avatar_init["asset_id"]},
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 422
        assert (
            await c.get(
                f"/api/v1/storage/assets/{avatar_init['asset_id']}/download-url",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 409

        async with AsyncUnitOfWork() as uow:
            av_row = await uow.repo_session.get(
                StorageObject, uuid.UUID(avatar_init["asset_id"])
            )
            assert av_row is not None
            av_row.scan_status = "clean"
            av_row.metadata_stripped = True
            await uow.commit()

        # Link avatar after clean scan + image metadata sanitization
        patch_av = await c.patch(
            "/api/v1/users/me",
            json={"avatar_asset_id": avatar_init["asset_id"]},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert patch_av.status_code == 200
        assert patch_av.json()["avatar_asset_id"] == avatar_init["asset_id"]

        # Scenario 16: Admin quarantine blocks download, detaches avatar; release restores
        non_admin_q = await c.post(
            f"/api/v1/admin/storage/assets/{avatar_init['asset_id']}/quarantine",
            json={"action": "quarantine", "reason": "Unauthorized check"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert non_admin_q.status_code == 403

        q_resp = await c.post(
            f"/api/v1/admin/storage/assets/{avatar_init['asset_id']}/quarantine",
            json={"action": "quarantine", "reason": "Suspected policy review pending"},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert q_resp.status_code == 200
        assert q_resp.json()["verification_status"] == "quarantined"

        dl_q = await c.get(
            f"/api/v1/storage/assets/{avatar_init['asset_id']}/download-url",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert dl_q.status_code == 403

        rel_resp = await c.post(
            f"/api/v1/admin/storage/assets/{avatar_init['asset_id']}/quarantine",
            json={"action": "release", "reason": "Manual verification passed cleanly"},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert rel_resp.status_code == 200
        dl_ok = await c.get(
            f"/api/v1/storage/assets/{avatar_init['asset_id']}/download-url",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert dl_ok.status_code == 200
        assert "no-store" in dl_ok.headers["cache-control"]
        assert dl_ok.json()["expires_in_seconds"] == 90

        # Scenario 17: Unheld doc + legal_hold doc -> DPDP withdraw-consent
        held_init = await _initiate_and_seed(
            c,
            token=token,
            fake_r2=fake_r2,
            category="land_ownership_document",
            mime="application/pdf",
            data=_valid_pdf_bytes("1.7"),
            filename="dispute_deed.pdf",
        )
        assert (
            await c.post(
                f"/api/v1/storage/uploads/{held_init['asset_id']}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200

        held_uuid = uuid.UUID(held_init["asset_id"])
        async with AsyncUnitOfWork() as uow:
            row = await uow.repo_session.get(StorageObject, held_uuid)
            assert row is not None
            row.legal_hold = True
            await uow.commit()

        # Re-link avatar then withdraw consent
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": avatar_init["asset_id"]},
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200

        # Scenario 18: Orphaned expired initiated row reconciled idempotently
        orphan_init = await _initiate_and_seed(
            c, token=token, fake_r2=fake_r2, filename="orphan.png"
        )
        clock.advance(301)
        rec1 = await StorageService(storage_client=fake_r2, clock=clock).reconcile_storage()
        assert rec1.expired_count == 1
        rec2 = await StorageService(storage_client=fake_r2, clock=clock).reconcile_storage()
        assert rec2.expired_count == 0
        del orphan_init

        w_resp = await c.post(
            "/api/v1/users/me/withdraw-consent",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert w_resp.status_code == 200

    async with AsyncUnitOfWork() as uow:
        profile = await uow.repo_session.get(UserProfile, uid)
        assert profile is not None
        assert profile.avatar_asset_id is None
        held_row = await uow.repo_session.get(StorageObject, held_uuid)
        unheld_row = await uow.repo_session.get(StorageObject, uuid.UUID(avatar_init["asset_id"]))
        assert held_row is not None and held_row.owner_access_revoked is True
        assert held_row.original_filename == "[ERASED]"
        assert (held_row.bucket_identifier, held_row.object_key) in fake_r2.objects
        assert unheld_row is not None and unheld_row.upload_status == "deleted"
        assert (unheld_row.bucket_identifier, unheld_row.object_key) not in fake_r2.objects


async def test_scenarios_19_20_21_22_23_24_25_negative_and_boundary_suite() -> None:
    """Scenarios 19-25: filename traversal, idempotency, quota, hold/delete, sha256, TTL, audit."""
    await _init_sqlite_storage_schema()
    uid, token = await _seed_user(("farmer",))
    _admin_id, admin_tok = await _seed_user(("admin",))
    fake_r2 = FakeR2StorageClient()
    clock = _ClockController()
    app = _make_wired_app(fake_r2=fake_r2, clock=clock)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        # Scenario 19: Filename sanitization
        bad_names = ("../../etc/passwd", "deed\x00.pdf", "bad\u202ename.png", "a" * 200 + ".png")
        for bad_name in bad_names:
            r_fn = await _initiate_and_seed(c, token=token, fake_r2=fake_r2, filename=bad_name)
            meta = await c.get(
                f"/api/v1/storage/assets/{r_fn['asset_id']}",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert meta.status_code == 200
            clean_fn = meta.json()["original_filename"]
            assert "/" not in clean_fn and "\\" not in clean_fn and "\x00" not in clean_fn
            assert "\u202e" not in clean_fn and len(clean_fn) <= 120
            assert fake_r2.put_calls[-1]["key"].startswith("quarantine/")

        # Scenario 20 + 24: Idempotency replay TTL clamp (<15s -> 410) & mismatch (409)
        base_init = await _initiate_and_seed(
            c, token=token, fake_r2=fake_r2, idempotency_key="idem-key-1", filename="doc.png"
        )
        mismatch = await c.post(
            "/api/v1/storage/uploads",
            json={
                "category": "crop_farm_photo",
                "declared_content_type": "image/png",
                "declared_size_bytes": 500,
                "original_filename": "doc.png",
            },
            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "idem-key-1"},
        )
        assert mismatch.status_code == 409

        clock.advance(180)
        replay = await c.post(
            "/api/v1/storage/uploads",
            json={
                "category": "farmer_profile_image",
                "declared_content_type": "image/png",
                "declared_size_bytes": len(_valid_png_bytes()),
                "original_filename": "doc.png",
            },
            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "idem-key-1"},
        )
        assert replay.status_code == 201
        assert replay.json()["asset_id"] == base_init["asset_id"]
        assert fake_r2.put_calls[-1]["expires_in"] == 120

        clock.advance(110)  # 290s total -> 10s left (< 15s min)
        too_late = await c.post(
            "/api/v1/storage/uploads",
            json={
                "category": "farmer_profile_image",
                "declared_content_type": "image/png",
                "declared_size_bytes": len(_valid_png_bytes()),
                "original_filename": "doc.png",
            },
            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "idem-key-1"},
        )
        assert too_late.status_code == 410

        # Scenario 23: SHA-256 checksum match & mismatch
        good_sha = await _initiate_and_seed(
            c, token=token, fake_r2=fake_r2, with_sha256=True, filename="sha_ok.png"
        )
        comp_sha = await c.post(
            f"/api/v1/storage/uploads/{good_sha['asset_id']}/complete",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert comp_sha.status_code == 200
        assert (
            comp_sha.json()["sha256_checksum"]
            == hashlib.sha256(_valid_png_bytes()).hexdigest()
        )

        bad_sha_init = await _initiate_and_seed(
            c, token=token, fake_r2=fake_r2, with_sha256=True, filename="sha_bad.png"
        )
        put_bad_sha = fake_r2.put_calls[-1]
        fake_r2.seed_object(
            bucket=put_bad_sha["bucket"],
            key=put_bad_sha["key"],
            data=_valid_png_bytes(),
            include_sha256=False,  # missing R2 ChecksumSHA256
        )
        assert (
            await c.post(
                f"/api/v1/storage/uploads/{bad_sha_init['asset_id']}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 422

        # Scenario 25: Admin metadata X-Admin-Reason parity (missing/PII -> 422, valid -> redacted)
        assert (
            await c.get(
                f"/api/v1/storage/assets/{good_sha['asset_id']}",
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
        ).status_code == 422
        assert (
            await c.get(
                f"/api/v1/storage/assets/{good_sha['asset_id']}",
                headers={
                    "Authorization": f"Bearer {admin_tok}",
                    "X-Admin-Reason": "Contact 9876543210 asap",
                },
            )
        ).status_code == 422
        ok_adm_meta = await c.get(
            f"/api/v1/storage/assets/{good_sha['asset_id']}",
            headers={
                "Authorization": f"Bearer {admin_tok}",
                "X-Admin-Reason": "Compliance review case #123",
            },
        )
        assert ok_adm_meta.status_code == 200
        assert ok_adm_meta.json()["original_filename"] == "[REDACTED_FOR_PRIVACY]"

        # Scenario 22: Retention & legal hold delete guards + admin override_retention
        ret_uuid = uuid.UUID(good_sha["asset_id"])
        async with AsyncUnitOfWork() as uow:
            row = await uow.repo_session.get(StorageObject, ret_uuid)
            assert row is not None
            row.retention_until = clock() + timedelta(days=30)
            await uow.commit()
        assert (
            await c.delete(
                f"/api/v1/storage/assets/{ret_uuid}",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 409
        assert (
            await c.post(
                f"/api/v1/admin/storage/assets/{ret_uuid}/delete",
                json={"reason": "Compliance cleanup approved", "override_retention": True},
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
        ).status_code == 204

    # Scenario 21: Expired rows never count toward active quota (fresh user, max_assets=2)
    _uid21, token21 = await _seed_user(("farmer",))
    old_max = get_settings().object_storage_quota_max_assets
    try:
        import os

        os.environ["OBJECT_STORAGE_QUOTA_MAX_ASSETS"] = "2"
        get_settings.cache_clear()
        clock21 = _ClockController()
        app21 = _make_wired_app(fake_r2=fake_r2, clock=clock21)
        async with AsyncClient(transport=ASGITransport(app=app21), base_url="http://test") as c21:
            await _initiate_and_seed(c21, token=token21, fake_r2=fake_r2, filename="q1.png")
            clock21.advance(301)  # First upload expired, so should NOT block new active slots!
            await _initiate_and_seed(c21, token=token21, fake_r2=fake_r2, filename="q2.png")
            await _initiate_and_seed(c21, token=token21, fake_r2=fake_r2, filename="q3.png")
    finally:
        if "OBJECT_STORAGE_QUOTA_MAX_ASSETS" in os.environ:
            del os.environ["OBJECT_STORAGE_QUOTA_MAX_ASSETS"]
        get_settings.cache_clear()
        del uid, old_max


# ---------------------------------------------------------------------------
# Barrier-Synchronized Specs 26 - 31 (S2-3C-05, S2-3C-06)
# ---------------------------------------------------------------------------


async def test_spec26_lease_expiry_takeover_and_stale_fencing_cas() -> None:
    """Spec 26: Stale Request A paused at CopyObject cannot touch dest_B or quarantine_key."""
    await _init_sqlite_storage_schema()
    _uid, token = await _seed_user(("farmer",))
    fake_r2 = FakeR2StorageClient()
    clock = _ClockController()
    app = _make_wired_app(fake_r2=fake_r2, clock=clock)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        init = await _initiate_and_seed(c, token=token, fake_r2=fake_r2, filename="fenced.png")
        asset_id = init["asset_id"]
        put_info = fake_r2.put_calls[-1]
        q_bucket, q_key = put_info["bucket"], put_info["key"]

        fake_r2.copy_entered_event = asyncio.Event()
        fake_r2.copy_pause_event = asyncio.Event()
        fake_r2.pause_after_copy = True

        task_a = asyncio.create_task(
            c.post(
                f"/api/v1/storage/uploads/{asset_id}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
        )
        await fake_r2.copy_entered_event.wait()

        # Advance clock > 30s verifying lease -> Request B takes over expired lease
        clock.advance(31)
        resp_b = await c.post(
            f"/api/v1/storage/uploads/{asset_id}/complete",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp_b.status_code == 200
        dest_b = fake_r2.copy_calls[1]["dest_key"]
        assert (q_bucket, dest_b) in fake_r2.objects
        assert (q_bucket, q_key) not in fake_r2.objects

        # Release stale Request A -> fenced UoW#2 CAS returns 0 rows -> 409; dest_B untouched
        fake_r2.copy_pause_event.set()
        resp_a = await task_a
        assert resp_a.status_code == 409
        assert (q_bucket, dest_b) in fake_r2.objects
        dest_a = fake_r2.copy_calls[0]["dest_key"]
        assert dest_a != dest_b
        assert (q_bucket, dest_a) not in fake_r2.objects

    async with AsyncUnitOfWork() as uow:
        row = await uow.repo_session.get(StorageObject, uuid.UUID(asset_id))
        assert row is not None
        assert row.upload_status == "verified"
        assert row.object_key == dest_b
        assert row.verifying_lease_token is None


async def test_spec27_dpdp_withdraw_consent_races_active_verifying_complete() -> None:
    """Spec 27: DPDP withdraw-consent beats paused /complete; asset never resurrects."""
    await _init_sqlite_storage_schema()
    _uid, token = await _seed_user(("farmer",))
    fake_r2 = FakeR2StorageClient()
    app = _make_wired_app(fake_r2=fake_r2)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        init = await _initiate_and_seed(c, token=token, fake_r2=fake_r2, filename="dpdp_race.png")
        asset_id = init["asset_id"]
        fake_r2.copy_entered_event = asyncio.Event()
        fake_r2.copy_pause_event = asyncio.Event()
        fake_r2.pause_after_copy = True

        task_a = asyncio.create_task(
            c.post(
                f"/api/v1/storage/uploads/{asset_id}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
        )
        await fake_r2.copy_entered_event.wait()

        # Concurrent DPDP withdrawal commits while A is stalled
        w_resp = await c.post(
            "/api/v1/users/me/withdraw-consent",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert w_resp.status_code == 200

        fake_r2.copy_pause_event.set()
        resp_a = await task_a
        assert resp_a.status_code == 404

    async with AsyncUnitOfWork() as uow:
        row = await uow.repo_session.get(StorageObject, uuid.UUID(asset_id))
        assert row is not None
        assert row.upload_status == "deleted"
        assert row.verifying_lease_token is None


async def test_spec29_30_concurrent_delete_avatar_and_revoked_surface() -> None:
    """Specs 29 & 30: Delete/quarantine vs download/avatar & revoked surface."""
    await _init_sqlite_storage_schema()
    uid, token = await _seed_user(("farmer",))
    _admin_id, admin_tok = await _seed_user(("admin",))
    fake_r2 = FakeR2StorageClient()
    app = _make_wired_app(fake_r2=fake_r2)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        init = await _initiate_and_seed(c, token=token, fake_r2=fake_r2, filename="surface.png")
        asset_id = init["asset_id"]
        assert (
            await c.post(
                f"/api/v1/storage/uploads/{asset_id}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200

        async with AsyncUnitOfWork() as uow:
            s29_row = await uow.repo_session.get(StorageObject, uuid.UUID(asset_id))
            assert s29_row is not None
            s29_row.scan_status = "clean"
            s29_row.metadata_stripped = True
            await uow.commit()

        # Spec 29: Quarantine + Download/Avatar concurrent outcome checks
        r_q, r_dl, r_av = await asyncio.gather(
            c.post(
                f"/api/v1/admin/storage/assets/{asset_id}/quarantine",
                json={"action": "quarantine", "reason": "Concurrent security review"},
                headers={"Authorization": f"Bearer {admin_tok}"},
            ),
            c.get(
                f"/api/v1/storage/assets/{asset_id}/download-url",
                headers={"Authorization": f"Bearer {token}"},
            ),
            c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": asset_id},
                headers={"Authorization": f"Bearer {token}"},
            ),
        )
        assert r_q.status_code == 200
        assert r_dl.status_code in {200, 403}
        assert r_av.status_code in {200, 422}
        # Once quarantined, subsequent calls MUST reject
        assert (
            await c.get(
                f"/api/v1/storage/assets/{asset_id}/download-url",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 403
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": asset_id},
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 422

        # Release and test Spec 30: owner_access_revoked surface (active token while revoked)
        assert (
            await c.post(
                f"/api/v1/admin/storage/assets/{asset_id}/quarantine",
                json={"action": "release", "reason": "Release for revocation surface test"},
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
        ).status_code == 200
        async with AsyncUnitOfWork() as uow:
            row = await uow.repo_session.get(StorageObject, uuid.UUID(asset_id))
            assert row is not None
            row.legal_hold = True
            row.owner_access_revoked = True
            row.original_filename = "[ERASED]"
            await uow.commit()

        assert (
            await c.get("/api/v1/storage/assets", headers={"Authorization": f"Bearer {token}"})
        ).json()["total"] == 0
        assert (
            await c.get(
                f"/api/v1/storage/assets/{asset_id}", headers={"Authorization": f"Bearer {token}"}
            )
        ).status_code == 404
        assert (
            await c.get(
                f"/api/v1/storage/assets/{asset_id}/download-url",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 404
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": asset_id},
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 422
        del uid


async def test_spec31_admin_audit_fail_closed_503_matrix_and_legal_hold_delete() -> None:
    """Spec 31: Audit commit failure forces 503 on quarantine, admin download & admin metadata."""
    await _init_sqlite_storage_schema()
    _uid, token = await _seed_user(("farmer",))
    _admin_id, admin_tok = await _seed_user(("admin",))
    fake_r2 = FakeR2StorageClient()

    setup_app = _make_wired_app(fake_r2=fake_r2)
    async with AsyncClient(transport=ASGITransport(app=setup_app), base_url="http://test") as c:
        init = await _initiate_and_seed(c, token=token, fake_r2=fake_r2, filename="audit503.png")
        asset_id = init["asset_id"]
        assert (
            await c.post(
                f"/api/v1/storage/uploads/{asset_id}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200

        # Put asset on legal_hold & mark scanned cleanly -> admin delete still blocked 409
        async with AsyncUnitOfWork() as uow:
            row = await uow.repo_session.get(StorageObject, uuid.UUID(asset_id))
            assert row is not None
            row.legal_hold = True
            row.scan_status = "clean"
            row.metadata_stripped = True
            await uow.commit()

        assert (
            await c.post(
                f"/api/v1/admin/storage/assets/{asset_id}/delete",
                json={"reason": "Attempt purge on legal hold", "override_retention": True},
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
        ).status_code == 409

    # Inject SQLAlchemyError ONLY inside StorageService UoW (not get_current_user)
    class _AuditFailUow(SqlAlchemyUnitOfWork):
        async def commit(self) -> None:
            raise OperationalError("INSERT", {}, Exception("audit DB failure"))

    fail_app = create_app()
    failing_storage = StorageService(storage_client=fake_r2, uow_factory=_AuditFailUow)
    fail_app.dependency_overrides[get_storage_service_dep] = lambda: failing_storage

    async with AsyncClient(transport=ASGITransport(app=fail_app), base_url="http://test") as fc:
        # 1. Admin quarantine -> 503
        assert (
            await fc.post(
                f"/api/v1/admin/storage/assets/{asset_id}/quarantine",
                json={"action": "quarantine", "reason": "Audit failure injection"},
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
        ).status_code == 503
        # 2. Admin download-url -> 503, zero signed URLs emitted
        pre_get_calls = len(fake_r2.get_calls)
        assert (
            await fc.get(
                f"/api/v1/storage/assets/{asset_id}/download-url",
                headers={
                    "Authorization": f"Bearer {admin_tok}",
                    "X-Admin-Reason": "Audit failure download test",
                },
            )
        ).status_code == 503
        assert len(fake_r2.get_calls) == pre_get_calls
        # 3. Admin metadata read -> 503
        assert (
            await fc.get(
                f"/api/v1/storage/assets/{asset_id}",
                headers={
                    "Authorization": f"Bearer {admin_tok}",
                    "X-Admin-Reason": "Audit failure metadata test",
                },
            )
        ).status_code == 503

    # Verify verification_status remained signature_verified (not mutated to quarantined)
    async with AsyncUnitOfWork() as uow:
        final_row = await uow.repo_session.get(StorageObject, uuid.UUID(asset_id))
        assert final_row is not None
        assert final_row.verification_status == "signature_verified"
        stmt = select(AdministrativeRecord).where(AdministrativeRecord.target_id == asset_id)
        records = list((await uow.repo_session.scalars(stmt)).all())
        assert records == []


# ---------------------------------------------------------------------------
# Audit Remediation Regressions (AUDIT-3C-01 through AUDIT-3C-06)
# ---------------------------------------------------------------------------


async def test_audit_3c_01_admin_access_retained_and_held_after_consent_withdrawal() -> None:
    """AUDIT-3C-01: Admin access succeeds for retention_until & legal_hold; ordinary deleted 404."""
    await _init_sqlite_storage_schema()
    uid, token = await _seed_user(("farmer",))
    _admin_id, admin_tok = await _seed_user(("admin",))
    fake_r2 = FakeR2StorageClient()
    clock = _ClockController()
    app = _make_wired_app(fake_r2=fake_r2, clock=clock)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        # 1. Retention-only asset (legal_hold=False, retention_until > now)
        ret_init = await _initiate_and_seed(
            c,
            token=token,
            fake_r2=fake_r2,
            category="land_ownership_document",
            mime="application/pdf",
            data=_valid_pdf_bytes("1.7"),
            filename="retained.pdf",
        )
        # 2. Legal-hold asset (legal_hold=True)
        hold_init = await _initiate_and_seed(
            c,
            token=token,
            fake_r2=fake_r2,
            category="land_ownership_document",
            mime="application/pdf",
            data=_valid_pdf_bytes("1.7"),
            filename="legal.pdf",
        )
        # 3. Ordinary unheld asset
        ord_init = await _initiate_and_seed(
            c, token=token, fake_r2=fake_r2, filename="ordinary.png"
        )
        for aid in (ret_init["asset_id"], hold_init["asset_id"], ord_init["asset_id"]):
            assert (
                await c.post(
                    f"/api/v1/storage/uploads/{aid}/complete",
                    headers={"Authorization": f"Bearer {token}"},
                )
            ).status_code == 200

        async with AsyncUnitOfWork() as uow:
            r_row = await uow.repo_session.get(StorageObject, uuid.UUID(ret_init["asset_id"]))
            h_row = await uow.repo_session.get(StorageObject, uuid.UUID(hold_init["asset_id"]))
            assert r_row is not None and h_row is not None
            r_row.retention_until = clock() + timedelta(days=30)
            h_row.legal_hold = True
            await uow.commit()

        assert (
            await c.post(
                "/api/v1/users/me/withdraw-consent",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200

        # Unscanned retained asset still fails closed (409) before malware scan completes
        headers_adm = {
            "Authorization": f"Bearer {admin_tok}",
            "X-Admin-Reason": "Statutory retention compliance check",
        }
        assert (
            await c.get(
                f"/api/v1/storage/assets/{ret_init['asset_id']}/download-url",
                headers=headers_adm,
            )
        ).status_code == 409

        async with AsyncUnitOfWork() as uow:
            r_row2 = await uow.repo_session.get(StorageObject, uuid.UUID(ret_init["asset_id"]))
            h_row2 = await uow.repo_session.get(StorageObject, uuid.UUID(hold_init["asset_id"]))
            assert r_row2 is not None and h_row2 is not None
            r_row2.scan_status = "clean"
            h_row2.scan_status = "clean"
            await uow.commit()

        # Non-owner admin reads/downloads retention_until-only AND legal_hold clean assets
        for held_id in (ret_init["asset_id"], hold_init["asset_id"]):
            meta_r = await c.get(f"/api/v1/storage/assets/{held_id}", headers=headers_adm)
            assert meta_r.status_code == 200
            dl_r = await c.get(
                f"/api/v1/storage/assets/{held_id}/download-url", headers=headers_adm
            )
            assert dl_r.status_code == 200

        # Ordinary deleted asset returns 404 even to admin
        assert (
            await c.get(f"/api/v1/storage/assets/{ord_init['asset_id']}", headers=headers_adm)
        ).status_code == 404
        assert (
            await c.get(
                f"/api/v1/storage/assets/{ord_init['asset_id']}/download-url",
                headers=headers_adm,
            )
        ).status_code == 404

        # Once retention_until expires, retained asset is no longer accessible to admin either
        clock.advance(31 * 86400)
        assert (
            await c.get(f"/api/v1/storage/assets/{ret_init['asset_id']}", headers=headers_adm)
        ).status_code == 404
        del uid


async def test_audit_3c_02_non_ascii_content_disposition_encoding() -> None:
    """AUDIT-3C-02: Non-ASCII Indian regional filenames emit ASCII fallback + RFC 5987 UTF-8."""
    header = format_content_disposition_attachment("खतौनी_पुणे.pdf")
    assert header.isascii()
    assert 'filename="' in header
    assert ".pdf" in header
    assert "filename*=UTF-8''" in header

    s3 = boto3.client(
        "s3",
        endpoint_url="https://acct123.r2.cloudflarestorage.com",
        region_name="auto",
        aws_access_key_id="k",
        aws_secret_access_key="s",
    )
    adapter = Boto3R2ObjectStorageClient(
        endpoint_url="https://acct123.r2.cloudflarestorage.com",
        region_name="auto",
        access_key_id="k",
        secret_access_key="s",
        boto_client=s3,
    )
    url = adapter.generate_presigned_get(
        bucket="kishaan-private-dev",
        key="private/land_ownership_document/2026/12/a/tok",
        filename="खतौनी_पुणे.pdf",
        content_type="application/pdf",
        expires_in_seconds=90,
    )
    assert "filename%2A%3DUTF-8" in url


async def test_audit_3c_03_04_range_missing_classification_and_purge_flag_clear() -> None:
    """AUDIT-3C-03 & 04: Missing quarantine at Range GET gives 404/409; reject clears flag."""
    await _init_sqlite_storage_schema()
    _uid, token = await _seed_user(("farmer",))

    class _RangeBarrierR2(FakeR2StorageClient):
        def __init__(self) -> None:
            super().__init__()
            self.range_entered: asyncio.Event | None = None
            self.range_release: asyncio.Event | None = None
            self.range_first_only = True
            self._rc = 0

        async def get_object_range(
            self,
            *,
            bucket: str,
            key: str,
            byte_start: int = 0,
            byte_end: int = 8191,
        ) -> bytes:
            self._rc += 1
            if self.range_release is not None and (not self.range_first_only or self._rc == 1):
                if self.range_entered is not None:
                    self.range_entered.set()
                await self.range_release.wait()
            if (bucket, key) not in self.objects:
                raise NotFoundError("Deleted while waiting before Range GET.")
            return await super().get_object_range(
                bucket=bucket, key=key, byte_start=byte_start, byte_end=byte_end
            )

    # Part A (AUDIT-3C-03 takeover -> 409): pause A before get_object_range, B completes first
    fake_r2 = _RangeBarrierR2()
    clock = _ClockController()
    app = _make_wired_app(fake_r2=fake_r2, clock=clock)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        init = await _initiate_and_seed(c, token=token, fake_r2=fake_r2, filename="range_race.png")
        fake_r2.range_entered = asyncio.Event()
        fake_r2.range_release = asyncio.Event()
        t_a = asyncio.create_task(
            c.post(
                f"/api/v1/storage/uploads/{init['asset_id']}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
        )
        await fake_r2.range_entered.wait()
        clock.advance(31)
        t_b = await c.post(
            f"/api/v1/storage/uploads/{init['asset_id']}/complete",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert t_b.status_code == 200
        fake_r2.range_release.set()
        res_a = await t_a
        assert res_a.status_code == 409

        # Part B (AUDIT-3C-04): signature reject deletes quarantine & clears r2_purge_pending
        bad_init = await _initiate_and_seed(
            c,
            token=token,
            fake_r2=fake_r2,
            category="farmer_profile_image",
            mime="image/png",
            data=b"not-a-valid-png-header-at-all!",
            filename="bad.png",
        )
        assert (
            await c.post(
                f"/api/v1/storage/uploads/{bad_init['asset_id']}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 422

    async with AsyncUnitOfWork() as uow:
        bad_row = await uow.repo_session.get(StorageObject, uuid.UUID(bad_init["asset_id"]))
        assert bad_row is not None
        assert bad_row.upload_status == "failed"
        assert bad_row.r2_purge_pending is False

    # Reconciler should have nothing left to purge
    fake_r2.range_release = None
    summary = await StorageService(storage_client=fake_r2, clock=clock).reconcile_storage()
    assert summary.purge_retried == 0

    # Part C (AUDIT-3C-03 DPDP withdrawal before Range GET -> 404)
    _uid2, token2 = await _seed_user(("farmer",))
    fake_r2_dp = _RangeBarrierR2()
    app_dp = _make_wired_app(fake_r2=fake_r2_dp)
    async with AsyncClient(transport=ASGITransport(app=app_dp), base_url="http://test") as c2:
        init_dp = await _initiate_and_seed(
            c2, token=token2, fake_r2=fake_r2_dp, filename="range_dp.png"
        )
        fake_r2_dp.range_entered = asyncio.Event()
        fake_r2_dp.range_release = asyncio.Event()
        t_dp = asyncio.create_task(
            c2.post(
                f"/api/v1/storage/uploads/{init_dp['asset_id']}/complete",
                headers={"Authorization": f"Bearer {token2}"},
            )
        )
        await fake_r2_dp.range_entered.wait()
        assert (
            await c2.post(
                "/api/v1/users/me/withdraw-consent",
                headers={"Authorization": f"Bearer {token2}"},
            )
        ).status_code == 200
        fake_r2_dp.range_release.set()
        assert (await t_dp).status_code == 404


async def test_audit_3c_05_prod_503_and_avatar_clear(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AUDIT-3C-05: APP_ENV=production disabled 503 and PATCH /users/me avatar clear/preserve."""
    await _init_sqlite_storage_schema()
    _uid, token = await _seed_user(("farmer",))
    fake_r2 = FakeR2StorageClient()
    app = _make_wired_app(fake_r2=fake_r2)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        init = await _initiate_and_seed(c, token=token, fake_r2=fake_r2, filename="av.png")
        asset_id = init["asset_id"]
        assert (
            await c.post(
                f"/api/v1/storage/uploads/{asset_id}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200
        # Reject unscanned/unstripped avatar first (422)
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": asset_id},
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 422
        async with AsyncUnitOfWork() as uow:
            av_row = await uow.repo_session.get(StorageObject, uuid.UUID(asset_id))
            assert av_row is not None
            av_row.scan_status = "clean"
            av_row.metadata_stripped = True
            await uow.commit()
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": asset_id},
                headers={"Authorization": f"Bearer {token}"},
            )
        ).json()["avatar_asset_id"] == asset_id

        # Omitting avatar_asset_id preserves existing avatar
        keep_r = await c.patch(
            "/api/v1/users/me",
            json={"full_name": "Updated Farmer"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert keep_r.status_code == 200
        assert keep_r.json()["avatar_asset_id"] == asset_id

        # Explicit null clears avatar_asset_id cleanly
        clear_r = await c.patch(
            "/api/v1/users/me",
            json={"avatar_asset_id": None},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert clear_r.status_code == 200
        assert clear_r.json()["avatar_asset_id"] is None

    # Explicit APP_ENV=production with OBJECT_STORAGE_ENABLED=false fails closed 503
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "prod-secret-key-at-least-32-chars-long")
    monkeypatch.setenv("ML_INTERNAL_TOKEN", "prod-ml-token-at-least-32-chars-long")
    monkeypatch.setenv("OBJECT_STORAGE_ENABLED", "false")
    get_settings.cache_clear()
    prod_token = create_access_token(str(_uid), ["farmer"], token_version=1)
    prod_app = create_app()
    async with AsyncClient(transport=ASGITransport(app=prod_app), base_url="https://api") as pc:
        r_prod = await pc.post(
            "/api/v1/storage/uploads",
            json={
                "category": "farmer_profile_image",
                "declared_content_type": "image/png",
                "declared_size_bytes": 64,
                "original_filename": "p.png",
            },
            headers={"Authorization": f"Bearer {prod_token}"},
        )
        assert r_prod.status_code == 503


def test_audit_3c_06_reconcile_cli_exit_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    """AUDIT-3C-06: Standalone CLI main() returns 0 on clean sweep and 1 on purge failures."""
    from scripts import reconcile_storage as rec_cli

    class _StubSvc:
        def __init__(self, summary: ReconcileSummary) -> None:
            self._s = summary

        async def reconcile_storage(self, *, batch_limit: int = 100) -> ReconcileSummary:
            del batch_limit
            return self._s

    monkeypatch.setattr("sys.argv", ["reconcile_storage.py", "--batch-limit", "10"])
    monkeypatch.setattr(
        rec_cli, "build_storage_service", lambda: _StubSvc(ReconcileSummary(purge_failed=0))
    )
    assert rec_cli.main() == 0
    monkeypatch.setattr(
        rec_cli, "build_storage_service", lambda: _StubSvc(ReconcileSummary(purge_failed=2))
    )
    assert rec_cli.main() == 1


async def test_m004_f01_f02_download_avatar_and_quarantine_release_matrix() -> None:
    """F01 & F02: Strict UD-4-03 download/avatar gates and fail-closed quarantine release."""
    await _init_sqlite_storage_schema()
    _uid, token = await _seed_user(("farmer",))
    adm_id, admin_tok = await _seed_user(("admin",))
    fake_r2 = FakeR2StorageClient()
    app = _make_wired_app(fake_r2=fake_r2)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        img_init = await _initiate_and_seed(c, token=token, fake_r2=fake_r2, filename="avatar.png")
        doc_init = await _initiate_and_seed(
            c,
            token=token,
            fake_r2=fake_r2,
            category="land_ownership_document",
            mime="application/pdf",
            data=_valid_pdf_bytes("1.7"),
            filename="deed.pdf",
        )
        img_id = img_init["asset_id"]
        doc_id = doc_init["asset_id"]
        for aid in (img_id, doc_id):
            comp = await c.post(
                f"/api/v1/storage/uploads/{aid}/complete",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert comp.status_code == 200
            assert comp.json()["metadata_stripped"] is False

        # F01: Reject not_scanned, pending, failed, infected, unknown & invalid verification states
        for scan_state, expected_dl_status in (
            ("not_scanned", 409),
            ("pending", 409),
            ("failed", 422),
            ("infected", 403),
        ):
            async with AsyncUnitOfWork() as uow:
                img_row = await uow.repo_session.get(StorageObject, uuid.UUID(img_id))
                doc_row = await uow.repo_session.get(StorageObject, uuid.UUID(doc_id))
                assert img_row is not None and doc_row is not None
                img_row.scan_status = scan_state
                doc_row.scan_status = scan_state
                await uow.commit()

            assert (
                await c.get(
                    f"/api/v1/storage/assets/{img_id}/download-url",
                    headers={"Authorization": f"Bearer {token}"},
                )
            ).status_code == expected_dl_status
            assert (
                await c.get(
                    f"/api/v1/storage/assets/{doc_id}/download-url",
                    headers={"Authorization": f"Bearer {token}"},
                )
            ).status_code == expected_dl_status
            assert (
                await c.patch(
                    "/api/v1/users/me",
                    json={"avatar_asset_id": img_id},
                    headers={"Authorization": f"Bearer {token}"},
                )
            ).status_code == 422

        # Unknown scan_status & invalid verification_status fail closed (service-level check)
        from app.core.errors import ConflictError
        from app.modules.storage.application.service import assert_asset_eligible_for_access

        async with AsyncUnitOfWork() as uow:
            img_row = await uow.repo_session.get(StorageObject, uuid.UUID(img_id))
            assert img_row is not None
            img_row.scan_status = "unknown_state"
            img_row.metadata_stripped = True
            with pytest.raises(DomainValidationError):
                assert_asset_eligible_for_access(img_row, conflict_on_pending=True)

            img_row.scan_status = "clean"
            for bad_ver in ("pending", "signature_rejected", "unknown_ver"):
                img_row.verification_status = bad_ver
                with pytest.raises(DomainValidationError):
                    assert_asset_eligible_for_access(img_row, conflict_on_pending=True)

            # Image with scan_status='clean' but metadata_stripped=False MUST fail
            img_row.verification_status = "signature_verified"
            img_row.metadata_stripped = False
            await uow.commit()

        assert (
            await c.get(
                f"/api/v1/storage/assets/{img_id}/download-url",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 422
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": img_id},
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 422

        # Document with scan_status='clean' succeeds even with metadata_stripped=False
        # Image succeeds ONLY when scan_status='clean' AND metadata_stripped=True
        async with AsyncUnitOfWork() as uow:
            doc_row = await uow.repo_session.get(StorageObject, uuid.UUID(doc_id))
            img_row = await uow.repo_session.get(StorageObject, uuid.UUID(img_id))
            assert doc_row is not None and img_row is not None
            doc_row.scan_status = "clean"
            doc_row.metadata_stripped = False
            img_row.scan_status = "clean"
            img_row.metadata_stripped = True
            await uow.commit()

        assert (
            await c.get(
                f"/api/v1/storage/assets/{doc_id}/download-url",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200
        assert (
            await c.get(
                f"/api/v1/storage/assets/{img_id}/download-url",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": img_id},
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200

        # F02: Quarantine release must reject infected, failed, pending, not_scanned, unknown,
        # and unstripped image, and succeed ONLY on clean (+ stripped image) with accurate audit.
        assert (
            await c.post(
                f"/api/v1/admin/storage/assets/{img_id}/quarantine",
                json={"action": "quarantine", "reason": "Manual audit review started"},
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
        ).status_code == 200

        for blocked_scan in ("infected", "failed", "pending", "not_scanned"):
            async with AsyncUnitOfWork() as uow:
                row = await uow.repo_session.get(StorageObject, uuid.UUID(img_id))
                assert row is not None
                row.scan_status = blocked_scan
                await uow.commit()
            rel = await c.post(
                f"/api/v1/admin/storage/assets/{img_id}/quarantine",
                json={"action": "release", "reason": f"Attempt release from {blocked_scan}"},
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
            assert rel.status_code == 409

        # Unknown scan state fails closed at service layer too (monkeypatched unknown row)
        from app.modules.storage.domain.schemas import AdminStorageQuarantineRequest
        from app.modules.storage.infrastructure import repository as storage_repo_mod

        orig_get_for_update = storage_repo_mod.StorageRepository.get_by_id_for_update

        async def _unknown_scan_get(self: Any, target_id: uuid.UUID) -> StorageObject | None:
            obj = await orig_get_for_update(self, target_id)
            if obj is not None:
                obj.scan_status = "unknown_corrupt"
            return obj

        svc = StorageService(storage_client=fake_r2)
        mp = pytest.MonkeyPatch()
        mp.setattr(storage_repo_mod.StorageRepository, "get_by_id_for_update", _unknown_scan_get)
        try:
            with pytest.raises(ConflictError, match="unknown or non-clean"):
                await svc.admin_quarantine_asset(
                    actor_user_id=adm_id,
                    asset_id=uuid.UUID(img_id),
                    payload=AdminStorageQuarantineRequest(
                        action="release", reason="Attempt unknown state release"
                    ),
                    ip_hash="h",
                    request_id="req-unk",
                )
        finally:
            mp.undo()

        async with AsyncUnitOfWork() as uow:
            row = await uow.repo_session.get(StorageObject, uuid.UUID(img_id))
            assert row is not None
            row.scan_status = "clean"
            row.metadata_stripped = False
            await uow.commit()
        assert (
            await c.post(
                f"/api/v1/admin/storage/assets/{img_id}/quarantine",
                json={"action": "release", "reason": "Unstripped image release check"},
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
        ).status_code == 409

        # Restore clean + metadata_stripped=True -> release succeeds & records accurate audit
        async with AsyncUnitOfWork() as uow:
            row = await uow.repo_session.get(StorageObject, uuid.UUID(img_id))
            assert row is not None
            row.scan_status = "clean"
            row.metadata_stripped = True
            await uow.commit()

        ok_rel = await c.post(
            f"/api/v1/admin/storage/assets/{img_id}/quarantine",
            json={"action": "release", "reason": "Verified clean and sanitized release"},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert ok_rel.status_code == 200
        assert ok_rel.json()["verification_status"] == "signature_verified"

        async with AsyncUnitOfWork() as uow:
            row = await uow.repo_session.get(StorageObject, uuid.UUID(img_id))
            assert row is not None
            assert row.verification_status == "signature_verified"
            logs = list(
                (
                    await uow.repo_session.scalars(
                        select(StorageAccessLog).where(
                            StorageAccessLog.asset_id == uuid.UUID(img_id),
                            StorageAccessLog.action == "quarantine_released",
                        )
                    )
                ).all()
            )
            assert len(logs) == 1
            assert logs[0].detail_json.get("scan_status") == "clean"
            assert logs[0].detail_json.get("metadata_stripped") is True
            adm = await uow.repo_session.get(
                AdministrativeRecord, uuid.UUID(ok_rel.json()["audit_record_id"])
            )
            assert adm is not None
            assert adm.before_state_json["scan_status"] == "clean"
            assert adm.after_state_json["verification_status"] == "signature_verified"
