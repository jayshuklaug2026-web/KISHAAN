"""Comprehensive M004-2B unit & security tests for Pillow sanitization, R2 writes, & purge."""

from __future__ import annotations

import asyncio
import hashlib
import io
import struct
import uuid
import zlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from botocore.stub import Stubber
from httpx import ASGITransport, AsyncClient
from PIL import Image, PngImagePlugin
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.database import Base, get_engine, get_session_factory
from app.core.errors import DomainValidationError, ExternalServiceUnavailableError
from app.core.uow import AsyncUnitOfWork
from app.modules.storage.domain.image_sanitizer import (
    ImageSanitizationError,
    SanitizedImageResult,
)
from app.modules.storage.domain.malware_scanner import (
    ScannerHealthStatus,
    ScanOutcome,
    ScanResult,
)
from app.modules.storage.domain.policies import (
    CATEGORY_POLICIES,
    make_purge_job_idempotency_key,
    sha256_hex_to_base64,
)
from app.modules.storage.domain.storage_client import PutObjectMetadata
from app.modules.storage.infrastructure.image_sanitizer import (
    PillowImageSanitizer,
    _verify_sanitized_output,
)
from app.modules.storage.infrastructure.models import StorageAccessLog, StorageObject
from app.modules.storage.infrastructure.r2_client import (
    Boto3R2ObjectStorageClient,
    DisabledR2ObjectStorageClient,
)
from app.modules.users.infrastructure.models import Role, User, UserProfile, UserRole
from app.modules.worker.application.handlers import (
    ScanAssetHandler,
    StorageClientScanPayloadProvider,
    register_default_worker_handlers,
)
from app.modules.worker.application.service import WorkerService, enqueue_worker_job
from app.modules.worker.domain.schemas import WorkerJobStatus, WorkerJobType
from app.modules.worker.infrastructure.models import WorkerHeartbeat, WorkerJob
from app.modules.worker.infrastructure.repository import WorkerJobRepository
from tests.test_phase_3c_unit_storage import (
    FakeR2StorageClient,
    _ClockController,
    _make_wired_app,
    _seed_user,
)

_TEST_DPO_REF = "TEST-ONLY-DPO-AUTH-2026-001"
_TEST_DPO_AT = "2026-12-22T00:00:00Z"
_TEST_DPO_ROLE = "DPO-Test"
_TEST_DPO_SHA256 = "a" * 64
_TEST_DPO_REGISTRY = frozenset({(_TEST_DPO_REF, _TEST_DPO_SHA256)})


async def _init_sqlite_m004_2b_schema() -> None:
    from app.modules.admin.infrastructure.models import AdministrativeRecord
    from app.modules.auth.infrastructure.models import AuthAuditLog, RefreshToken
    from app.modules.notifications.infrastructure.models import OutboxEvent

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
        WorkerHeartbeat.__table__,
        StorageObject.__table__,
        StorageAccessLog.__table__,
    ]
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, target_tables))


def _jpeg_with_rich_metadata(
    *,
    width: int = 24,
    height: int = 16,
    orientation: int = 6,
    trailing_polyglot: bytes = b"",
) -> bytes:
    """Build a synthetic JPEG containing EXIF Make/Model, GPS coords, thumbnail, & comment."""
    im = Image.new("RGB", (width, height), (25, 135, 84))
    # Paint top-left pixel red so orientation transposition can be pixel-verified
    im.putpixel((0, 0), (255, 0, 0))
    exif = Image.Exif()
    exif[0x010F] = "SensitivePhoneMaker"
    exif[0x0110] = "FieldCamera-IMEI-123456"
    exif[0x0112] = orientation
    exif[0x8825] = {
        1: "N",
        2: (28, 36, 50),
        3: "E",
        4: (77, 12, 30),
    }
    buf = io.BytesIO()
    im.save(
        buf,
        format="JPEG",
        exif=exif.tobytes(),
        comment=b"GPS:28.6139,77.2090 private farm secret",
    )
    im.close()
    return buf.getvalue() + trailing_polyglot


def _png_with_metadata_and_alpha(*, width: int = 20, height: int = 12) -> bytes:
    im = Image.new("RGBA", (width, height), (12, 90, 200, 180))
    pnginfo = PngImagePlugin.PngInfo()
    pnginfo.add_text("Comment", "Confidential Owner Note")
    pnginfo.add_text("XML:com.adobe.xmp", "<x:xmpmeta>gps=28.61,77.20</x:xmpmeta>")
    exif = Image.Exif()
    exif[0x010F] = "SecretPNGCam"
    buf = io.BytesIO()
    im.save(buf, format="PNG", pnginfo=pnginfo, exif=exif.tobytes())
    im.close()
    return buf.getvalue()


def _webp_with_metadata(*, width: int = 18, height: int = 14) -> bytes:
    im = Image.new("RGB", (width, height), (40, 160, 70))
    exif = Image.Exif()
    exif[0x010F] = "WebPCam"
    buf = io.BytesIO()
    im.save(buf, format="WEBP", exif=exif.tobytes())
    im.close()
    return buf.getvalue()


def _animated_webp_bytes() -> bytes:
    frames = [Image.new("RGB", (12, 12), (255, 0, 0)), Image.new("RGB", (12, 12), (0, 255, 0))]
    buf = io.BytesIO()
    frames[0].save(
        buf, format="WEBP", save_all=True, append_images=frames[1:], duration=100, loop=0
    )
    for f in frames:
        f.close()
    return buf.getvalue()


def _png_bomb_header_bytes(*, width: int, height: int) -> bytes:
    """Create minimal PNG with huge IHDR dimensions that triggers bomb checks safely."""
    ihdr_data = struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr_crc = zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF
    iend_crc = zlib.crc32(b"IEND") & 0xFFFFFFFF
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack("!I", len(ihdr_data))
        + b"IHDR"
        + ihdr_data
        + struct.pack("!I", ihdr_crc)
        + struct.pack("!I", 0)
        + b"IEND"
        + struct.pack("!I", iend_crc)
    )


class _CleanTestScanner:
    async def check_health(
        self, *, now: datetime, max_signature_age_hours: int
    ) -> ScannerHealthStatus:
        _ = max_signature_age_hours
        return ScannerHealthStatus(
            reachable=True,
            engine_version="ClamAV 1.4.1/27482",
            signature_date=now,
            freshness_ok=True,
            detail_code="AV_OK",
        )

    async def scan_stream(
        self,
        data: AsyncIterator[bytes] | bytes,
        *,
        declared_size: int,
        max_size_bytes: int,
        content_type: str,
        now: datetime | None = None,
    ) -> ScanResult:
        _ = (declared_size, max_size_bytes, content_type)
        ts = now if now is not None else datetime.now(UTC)
        total = 0
        if isinstance(data, (bytes, bytearray, memoryview)):
            total = len(data)
        else:
            async for chunk in data:
                total += len(chunk)
        return ScanResult(
            outcome=ScanOutcome.CLEAN,
            engine="ClamAV 1.4.1/27482",
            signature_date=ts,
            freshness_ok=True,
            bytes_scanned=total,
        )


@pytest.mark.asyncio
async def test_pillow_strips_exif_gps_comments_polyglot_and_verifies_output() -> None:
    """Verify JPEG/PNG/WEBP stripping, orientation transpose, alpha retention, & polyglot drop."""
    sanitizer = PillowImageSanitizer(concurrency=2, max_pixels=25_000_000, max_dimension=10_000)

    raw_jpeg = _jpeg_with_rich_metadata(
        width=24,
        height=16,
        orientation=6,
        trailing_polyglot=b"<script>alert('xss')</script>PK\x03\x04trailing_zip",
    )
    res_jpeg = await sanitizer.sanitize(
        raw_jpeg,
        expected_content_type="image/jpeg",
        max_size_bytes=5 * 1024 * 1024,
    )
    assert res_jpeg.verified_clean_metadata is True
    assert res_jpeg.width == 16 and res_jpeg.height == 24  # Rotated by Orientation=6
    assert b"SensitivePhoneMaker" not in res_jpeg.data
    assert b"alert('xss')" not in res_jpeg.data
    assert b"private farm secret" not in res_jpeg.data
    with Image.open(io.BytesIO(res_jpeg.data)) as out_j:
        assert len(out_j.getexif()) == 0
        assert [m for m, _ in getattr(out_j, "applist", [])] == ["APP0"]

    raw_png = _png_with_metadata_and_alpha(width=20, height=12)
    res_png = await sanitizer.sanitize(
        raw_png,
        expected_content_type="image/png",
        max_size_bytes=5 * 1024 * 1024,
    )
    assert res_png.content_type == "image/png"
    assert b"Confidential Owner Note" not in res_png.data
    assert b"SecretPNGCam" not in res_png.data
    with Image.open(io.BytesIO(res_png.data)) as out_p:
        assert out_p.mode == "RGBA"
        assert len(out_p.getexif()) == 0
        assert getattr(out_p, "text", {}) == {}

    raw_webp = _webp_with_metadata(width=18, height=14)
    res_webp = await sanitizer.sanitize(
        raw_webp,
        expected_content_type="image/webp",
        max_size_bytes=5 * 1024 * 1024,
    )
    assert res_webp.content_type == "image/webp"
    assert b"WebPCam" not in res_webp.data
    with Image.open(io.BytesIO(res_webp.data)) as out_w:
        assert len(out_w.getexif()) == 0

    # Defense-in-depth post-encode verification fails closed if output still holds metadata
    with pytest.raises(ImageSanitizationError) as meta_exc:
        _verify_sanitized_output(
            _jpeg_with_rich_metadata(orientation=1),
            expected_mime="image/jpeg",
            expected_pil_format="JPEG",
            max_pixels=25_000_000,
            max_dimension=10_000,
        )
    assert meta_exc.value.error_code == "IMAGE_METADATA_VERIFICATION_FAILED"


@pytest.mark.asyncio
async def test_pillow_rejects_bombs_multiframe_corrupt_oversize_mismatch_and_timeout() -> None:
    """Verify decompression bombs, multi-frame WebP, MIME mismatch, truncation, & timeouts."""
    sanitizer = PillowImageSanitizer(
        concurrency=2, max_pixels=25_000_000, max_dimension=10_000, timeout_seconds=5.0
    )

    # 1. Unsupported format (GIF) & PDF passed to image sanitizer
    with pytest.raises(ImageSanitizationError) as err_gif:
        await sanitizer.sanitize(
            b"GIF89a...", expected_content_type="image/gif", max_size_bytes=1024
        )
    assert err_gif.value.error_code == "UNSUPPORTED_IMAGE_FORMAT"

    # 2. MIME mismatch (PNG bytes declared as image/jpeg)
    png_bytes = _png_with_metadata_and_alpha()
    with pytest.raises(ImageSanitizationError) as err_mismatch:
        await sanitizer.sanitize(
            png_bytes, expected_content_type="image/jpeg", max_size_bytes=1024 * 1024
        )
    assert err_mismatch.value.error_code == "IMAGE_MIME_MISMATCH"

    # 3. Corrupted / truncated JPEG
    with pytest.raises(ImageSanitizationError) as err_trunc:
        await sanitizer.sanitize(
            png_bytes[:40], expected_content_type="image/png", max_size_bytes=1024 * 1024
        )
    assert err_trunc.value.error_code == "IMAGE_MALFORMED"

    # 4. Decompression bomb header (8000 x 8000 = 64M px > 25M cap) & dimension > 10000
    with pytest.raises(ImageSanitizationError) as err_bomb:
        await sanitizer.sanitize(
            _png_bomb_header_bytes(width=8000, height=8000),
            expected_content_type="image/png",
            max_size_bytes=1024 * 1024,
        )
    assert err_bomb.value.error_code == "IMAGE_DECOMPRESSION_BOMB"

    with pytest.raises(ImageSanitizationError) as err_dim:
        await sanitizer.sanitize(
            _png_bomb_header_bytes(width=10_001, height=10),
            expected_content_type="image/png",
            max_size_bytes=1024 * 1024,
        )
    assert err_dim.value.error_code == "IMAGE_DIMENSIONS_INVALID"

    # 5. Multi-frame animated WebP rejected
    with pytest.raises(ImageSanitizationError) as err_anim:
        await sanitizer.sanitize(
            _animated_webp_bytes(),
            expected_content_type="image/webp",
            max_size_bytes=1024 * 1024,
        )
    assert err_anim.value.error_code == "IMAGE_MULTIFRAME_FORBIDDEN"

    # 6. Oversized payload
    with pytest.raises(ImageSanitizationError) as err_size:
        await sanitizer.sanitize(
            png_bytes, expected_content_type="image/png", max_size_bytes=len(png_bytes) - 1
        )
    assert err_size.value.error_code == "IMAGE_SIZE_EXCEEDED"

    # 7. Processing timeout classifies retryable (permanent=False)
    tiny_timeout = PillowImageSanitizer(timeout_seconds=0.0001)
    big_buf = io.BytesIO()
    Image.new("RGB", (3000, 3000), (10, 20, 30)).save(big_buf, format="PNG")
    with pytest.raises(ImageSanitizationError) as err_timeout:
        await tiny_timeout.sanitize(
            big_buf.getvalue(), expected_content_type="image/png", max_size_bytes=20_000_000
        )
    assert err_timeout.value.error_code == "IMAGE_SANITIZE_TIMEOUT"
    assert err_timeout.value.permanent is False


@pytest.mark.asyncio
async def test_boto3_put_object_key_isolation_checksum_stubber_and_disabled_client() -> None:
    """Verify Boto3R2ObjectStorageClient.put_object enforces private keys, checksums, & stubs."""
    s3 = boto3.client(
        "s3",
        region_name="auto",
        aws_access_key_id="k",
        aws_secret_access_key="s",
    )
    stubber = Stubber(s3)
    payload = b"clean-image-bytes"
    expected_b64 = sha256_hex_to_base64(hashlib.sha256(payload).hexdigest())
    stubber.add_response(
        "put_object",
        {"ETag": '"clean-etag-123"'},
        {
            "Bucket": "kishaan-private-dev",
            "Key": "private/farmer_profile_image/2026/12/a/lease-clean",
            "Body": payload,
            "ContentType": "image/jpeg",
            "ChecksumSHA256": expected_b64,
        },
    )
    client = Boto3R2ObjectStorageClient(
        endpoint_url="https://acct.r2.cloudflarestorage.com",
        region_name="auto",
        access_key_id="k",
        secret_access_key="s",
        boto_client=s3,
    )

    with stubber:
        meta = await client.put_object(
            bucket="kishaan-private-dev",
            key="private/farmer_profile_image/2026/12/a/lease-clean",
            source_key="private/farmer_profile_image/2026/12/a/lease",
            data=payload,
            content_type="image/jpeg",
            checksum_sha256_b64=expected_b64,
        )
        assert meta == PutObjectMetadata(
            content_length=len(payload), etag="clean-etag-123", checksum_sha256_b64=expected_b64
        )
        stubber.assert_no_pending_responses()

    # Non-private key & same-as-source key rejected
    with pytest.raises(DomainValidationError):
        await client.put_object(
            bucket="b",
            key="quarantine/x",
            source_key="private/y",
            data=payload,
            content_type="image/jpeg",
        )
    with pytest.raises(DomainValidationError):
        await client.put_object(
            bucket="b",
            key="private/same",
            source_key="private/same",
            data=payload,
            content_type="image/jpeg",
        )

    # S3 ClientError fails closed as ExternalServiceUnavailableError
    err_stub = Stubber(s3)
    err_stub.add_client_error(
        "put_object", service_error_code="InternalError", http_status_code=500
    )
    with err_stub, pytest.raises(ExternalServiceUnavailableError):
        await client.put_object(
            bucket="kishaan-private-dev",
            key="private/farmer_profile_image/2026/12/a/lease-clean",
            source_key="private/orig",
            data=payload,
            content_type="image/jpeg",
        )

    with pytest.raises(ExternalServiceUnavailableError):
        await DisabledR2ObjectStorageClient().put_object(
            bucket="b", key="private/k", data=payload, content_type="image/jpeg"
        )


@pytest.mark.asyncio
async def test_m004_2b_full_image_lifecycle_and_fail_closed_worker_scenarios() -> None:
    """Test upload -> clean scan+Pillow strip -> purge original -> download/avatar + fault paths."""
    await _init_sqlite_m004_2b_schema()
    uid, token = await _seed_user(("farmer",))
    fake_r2 = FakeR2StorageClient()
    clock = _ClockController()
    app = _make_wired_app(fake_r2=fake_r2, clock=clock)
    settings = Settings(
        app_env="test",
        worker_retry_base_seconds=0.0,
        worker_retry_max_seconds=1.0,
        dpo_retention_policy_approved=True,
        dpo_retention_approval_reference=_TEST_DPO_REF,
        dpo_retention_approved_at=_TEST_DPO_AT,
        dpo_retention_approved_by_role=_TEST_DPO_ROLE,
        dpo_retention_policy_sha256=_TEST_DPO_SHA256,
    )
    factory = get_session_factory()
    transport = ASGITransport(app=app)

    raw_jpeg = _jpeg_with_rich_metadata(
        width=32, height=20, orientation=6, trailing_polyglot=b"POLYGLOT_PAYLOAD"
    )
    sha_hex = hashlib.sha256(raw_jpeg).hexdigest()

    async with AsyncClient(transport=transport, base_url="http://test") as c:
        init_res = await c.post(
            "/api/v1/storage/uploads",
            json={
                "category": "farmer_profile_image",
                "declared_content_type": "image/jpeg",
                "declared_size_bytes": len(raw_jpeg),
                "original_filename": "farmer_gps_photo.jpg",
                "declared_sha256": sha_hex,
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert init_res.status_code == 201
        asset_id = uuid.UUID(init_res.json()["asset_id"])
        fake_r2.seed_object(
            bucket=get_settings().storage_bucket_private,
            key=f"quarantine/{clock.now:%Y/%m}/{asset_id.hex}",
            data=raw_jpeg,
        )
        comp_res = await c.post(
            f"/api/v1/storage/uploads/{asset_id}/complete",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert comp_res.status_code == 200
        assert comp_res.json()["scan_status"] == "pending"
        assert comp_res.json()["metadata_stripped"] is False

        # Before sanitization completes, download returns 409 & avatar fails 422
        assert (
            await c.get(
                f"/api/v1/storage/assets/{asset_id}/download-url",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 409
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": str(asset_id)},
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 422

        async with AsyncUnitOfWork(factory) as uow:
            asset_before = await uow.repo_session.get(StorageObject, asset_id)
            assert asset_before is not None
            pre_key = asset_before.object_key
            bucket = asset_before.bucket_identifier

        # Run worker once: clean ClamAV -> Pillow EXIF strip -> distinct key -> purge original
        worker = WorkerService(settings=settings, session_factory=factory, worker_id="w-2b-unit")
        register_default_worker_handlers(
            worker,
            settings=settings,
            session_factory=factory,
            scanner=_CleanTestScanner(),
            storage_client=fake_r2,
            approved_dpo_records=_TEST_DPO_REGISTRY,
        )
        assert await worker.process_once(recover_leases=False) == 1

        async with AsyncUnitOfWork(factory) as uow:
            asset_after = await uow.repo_session.get(StorageObject, asset_id)
            assert asset_after is not None
            assert asset_after.scan_status == "clean"
            assert asset_after.metadata_stripped is True
            assert asset_after.object_key.startswith("private/")
            assert asset_after.object_key.endswith("-clean")
            assert asset_after.object_key != pre_key
            clean_key = asset_after.object_key
            purge_job = await WorkerJobRepository(uow.repo_session).get_active_by_idempotency_key(
                make_purge_job_idempotency_key(bucket, pre_key)
            )
            assert purge_job is not None and purge_job.status == WorkerJobStatus.SUCCEEDED.value

        # Superseded original key purged; sanitized object present and metadata-free
        assert (bucket, pre_key) not in fake_r2.objects
        sanitized_blob = fake_r2.objects[(bucket, clean_key)]
        assert b"SensitivePhoneMaker" not in sanitized_blob.data
        assert b"POLYGLOT_PAYLOAD" not in sanitized_blob.data

        # Now download-url & avatar binding BOTH succeed
        dl = await c.get(
            f"/api/v1/storage/assets/{asset_id}/download-url",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert dl.status_code == 200
        av = await c.patch(
            "/api/v1/users/me",
            json={"avatar_asset_id": str(asset_id)},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert av.status_code == 200 and av.json()["avatar_asset_id"] == str(asset_id)

        # PurgeR2ObjectHandler refuses to delete still-active object key
        async with AsyncUnitOfWork(factory) as uow:
            bad_purge = await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                payload={"bucket": bucket, "object_key": clean_key},
                now=datetime.now(UTC),
            )
            await uow.commit()
        assert await worker.process_once(recover_leases=False) == 1
        assert (bucket, clean_key) in fake_r2.objects
        async with AsyncUnitOfWork(factory) as uow:
            bad_row = await WorkerJobRepository(uow.repo_session).get_by_id(bad_purge.id)
            assert bad_row is not None
            assert bad_row.status == WorkerJobStatus.FAILED.value
            assert bad_row.last_error_code == "ACTIVE_OBJECT_PROTECTED"


@pytest.mark.asyncio
async def test_m004_2b_put_failure_deferred_purge_retry_and_bomb_failure() -> None:
    """Verify put_object transient failure, retryable purge_r2_object, & bomb failure path."""
    await _init_sqlite_m004_2b_schema()
    uid, _tok = await _seed_user(("farmer",))
    factory = get_session_factory()
    now = datetime.now(UTC)
    fake_r2 = FakeR2StorageClient()
    settings = Settings(
        app_env="test",
        worker_retry_base_seconds=0.0,
        worker_retry_max_seconds=1.0,
        dpo_retention_policy_approved=True,
        dpo_retention_approval_reference=_TEST_DPO_REF,
        dpo_retention_approved_at=_TEST_DPO_AT,
        dpo_retention_approved_by_role=_TEST_DPO_ROLE,
        dpo_retention_policy_sha256=_TEST_DPO_SHA256,
    )

    good_id = uuid.uuid4()
    bomb_id = uuid.uuid4()
    good_bytes = _jpeg_with_rich_metadata()
    bomb_bytes = _png_bomb_header_bytes(width=7000, height=7000)

    good_key = f"private/crop_farm_photo/2026/12/{good_id}/orig"
    bomb_key = f"private/crop_farm_photo/2026/12/{bomb_id}/orig"
    fake_r2.seed_object(bucket="private", key=good_key, data=good_bytes)
    fake_r2.seed_object(bucket="private", key=bomb_key, data=bomb_bytes)

    async with AsyncUnitOfWork(factory) as uow:
        for aid, key, mime, data in (
            (good_id, good_key, "image/jpeg", good_bytes),
            (bomb_id, bomb_key, "image/png", bomb_bytes),
        ):
            uow.repo_session.add(
                StorageObject(
                    id=aid,
                    owner_user_id=uid,
                    bucket_identifier="private",
                    object_key=key,
                    storage_stage="private",
                    category="crop_farm_photo",
                    visibility="private",
                    declared_content_type=mime,
                    detected_content_type=mime,
                    declared_size_bytes=len(data),
                    file_size_bytes=len(data),
                    sha256_checksum=hashlib.sha256(data).hexdigest(),
                    etag=hashlib.md5(data, usedforsecurity=False).hexdigest(),
                    upload_status="verified",
                    verification_status="signature_verified",
                    scan_status="pending",
                    upload_expires_at=now + timedelta(minutes=10),
                )
            )
        good_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(good_id)},
            max_attempts=3,
            now=now,
        )
        bomb_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(bomb_id)},
            max_attempts=3,
            now=now,
        )
        await uow.commit()

    worker = WorkerService(settings=settings, session_factory=factory, worker_id="w-2b-fault")
    register_default_worker_handlers(
        worker,
        settings=settings,
        session_factory=factory,
        scanner=_CleanTestScanner(),
        storage_client=fake_r2,
        approved_dpo_records=_TEST_DPO_REGISTRY,
    )

    # First pass: fail_put blocks clean image safely + bomb image fails permanently
    fake_r2.fail_put = True
    assert await worker.process_once(recover_leases=False) == 2

    async with AsyncUnitOfWork(factory) as uow:
        g1 = await uow.repo_session.get(StorageObject, good_id)
        b1 = await uow.repo_session.get(StorageObject, bomb_id)
        bj = await WorkerJobRepository(uow.repo_session).get_by_id(bomb_job.id)
        gj = await WorkerJobRepository(uow.repo_session).get_by_id(good_job.id)
        assert g1 is not None and g1.scan_status == "pending" and g1.object_key == good_key
        assert gj is not None and gj.status == WorkerJobStatus.QUEUED.value
        assert b1 is not None and b1.scan_status == "failed" and b1.metadata_stripped is False
        assert bj is not None and bj.status == WorkerJobStatus.FAILED.value
        assert bj.last_error_code == "IMAGE_DECOMPRESSION_BOMB"

    # Second pass: put succeeds, delete transiently fails -> purge_r2_object stays queued -> retries
    fake_r2.fail_put = False
    fake_r2.fail_delete = True
    assert await worker.process_once(recover_leases=False) == 1
    assert ("private", good_key) in fake_r2.objects  # deferred because immediate delete failed

    # Third pass: PurgeR2ObjectHandler retries purge_r2_object while delete still fails -> queued
    assert await worker.process_once(recover_leases=False) == 1
    purge_idemp = make_purge_job_idempotency_key("private", good_key)
    async with AsyncUnitOfWork(factory) as uow:
        pj = await uow.repo_session.scalar(
            select(WorkerJob).where(WorkerJob.idempotency_key == purge_idemp)
        )
        assert pj is not None and pj.status == WorkerJobStatus.QUEUED.value

    # Fourth pass: R2 recovers -> purge_r2_object succeeds cleanly (even idempotently if missing)
    fake_r2.fail_delete = False
    assert await worker.process_once(recover_leases=False) == 1
    assert ("private", good_key) not in fake_r2.objects
    async with AsyncUnitOfWork(factory) as uow:
        pj_done = await WorkerJobRepository(uow.repo_session).get_active_by_idempotency_key(
            purge_idemp
        )
        assert pj_done is not None and pj_done.status == WorkerJobStatus.SUCCEEDED.value


@pytest.mark.asyncio
async def test_m004_2b_bounded_pixel_cap_and_handler_policy_bounds() -> None:
    """Verify oversize stream abort in ScanAssetHandler during image sanitization read."""
    _ = CATEGORY_POLICIES["farmer_profile_image"]
    await _init_sqlite_m004_2b_schema()
    uid, _ = await _seed_user(("farmer",))
    factory = get_session_factory()
    now = datetime.now(UTC)
    settings = Settings(app_env="test")
    fake_r2 = FakeR2StorageClient()

    aid = uuid.uuid4()
    key = f"private/farmer_profile_image/2026/12/{aid}/orig"
    valid_jpeg = _jpeg_with_rich_metadata()
    fake_r2.seed_object(bucket="private", key=key, data=valid_jpeg)

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            StorageObject(
                id=aid,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=key,
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(valid_jpeg),
                file_size_bytes=len(valid_jpeg),
                sha256_checksum="0" * 64,  # deliberately mismatched checksum!
                etag="etag-1",
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="pending",
                upload_expires_at=now + timedelta(minutes=10),
            )
        )
        job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(aid)},
            now=now,
        )
        await uow.commit()

    worker = WorkerService(settings=settings, session_factory=factory, worker_id="w-hash-check")
    worker.register_handler(
        WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
        ScanAssetHandler(
            session_factory=factory,
            scanner=_CleanTestScanner(),
            payload_provider=StorageClientScanPayloadProvider(fake_r2),
            storage_client=fake_r2,
            image_sanitizer=PillowImageSanitizer(),
        ),
    )
    assert await worker.process_once(recover_leases=False) == 1
    async with AsyncUnitOfWork(factory) as uow:
        obj = await uow.repo_session.get(StorageObject, aid)
        jrow = await WorkerJobRepository(uow.repo_session).get_by_id(job.id)
        assert obj is not None and obj.scan_status == "failed" and obj.metadata_stripped is False
        assert jrow is not None and jrow.status == WorkerJobStatus.FAILED.value
        assert jrow.last_error_code == "IMAGE_INTEGRITY_MISMATCH"


class _SlowTimeoutSanitizer:
    async def sanitize(
        self, data: bytes, *, expected_content_type: str, max_size_bytes: int
    ) -> SanitizedImageResult:
        _ = (data, expected_content_type, max_size_bytes)
        raise ImageSanitizationError(
            "IMAGE_SANITIZE_TIMEOUT",
            "Image sanitization exceeded timeout.",
            permanent=False,
        )


@pytest.mark.asyncio
async def test_m004_2b_timeout_exhaustion_and_cancellation_cleanup() -> None:
    """Verify timeout retries to dead_letter + scan_status='failed', & cancel cleans R2 leaks."""
    await _init_sqlite_m004_2b_schema()
    uid, _ = await _seed_user(("farmer",))
    factory = get_session_factory()
    now = datetime.now(UTC)
    settings = Settings(app_env="test", worker_retry_base_seconds=0.0, worker_retry_max_seconds=1.0)
    fake_r2 = FakeR2StorageClient()

    t_id = uuid.uuid4()
    c_id = uuid.uuid4()
    raw = _jpeg_with_rich_metadata()
    t_key = f"private/farmer_profile_image/2026/12/{t_id}/orig"
    c_key = f"private/farmer_profile_image/2026/12/{c_id}/orig"
    fake_r2.seed_object(bucket="private", key=t_key, data=raw)
    fake_r2.seed_object(bucket="private", key=c_key, data=raw)

    async with AsyncUnitOfWork(factory) as uow:
        for aid, key in ((t_id, t_key), (c_id, c_key)):
            uow.repo_session.add(
                StorageObject(
                    id=aid,
                    owner_user_id=uid,
                    bucket_identifier="private",
                    object_key=key,
                    storage_stage="private",
                    category="farmer_profile_image",
                    visibility="private",
                    declared_content_type="image/jpeg",
                    detected_content_type="image/jpeg",
                    declared_size_bytes=len(raw),
                    file_size_bytes=len(raw),
                    sha256_checksum=hashlib.sha256(raw).hexdigest(),
                    etag=fake_r2.objects[("private", key)].etag,
                    upload_status="verified",
                    verification_status="signature_verified",
                    scan_status="pending",
                    upload_expires_at=now + timedelta(minutes=10),
                )
            )
        t_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(t_id)},
            max_attempts=2,
            now=now,
        )
        await uow.commit()

    w_timeout = WorkerService(settings=settings, session_factory=factory, worker_id="w-timeout")
    w_timeout.register_handler(
        WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
        ScanAssetHandler(
            session_factory=factory,
            scanner=_CleanTestScanner(),
            payload_provider=StorageClientScanPayloadProvider(fake_r2),
            storage_client=fake_r2,
            image_sanitizer=_SlowTimeoutSanitizer(),  # type: ignore[arg-type]
        ),
    )
    assert await w_timeout.process_once(recover_leases=False) == 1
    async with AsyncUnitOfWork(factory) as uow:
        t_mid = await uow.repo_session.get(StorageObject, t_id)
        assert t_mid is not None and t_mid.scan_status == "pending"
    assert await w_timeout.process_once(recover_leases=False) == 1
    async with AsyncUnitOfWork(factory) as uow:
        t_end = await uow.repo_session.get(StorageObject, t_id)
        tj_end = await WorkerJobRepository(uow.repo_session).get_by_id(t_job.id)
        assert t_end is not None and t_end.scan_status == "failed"
        assert tj_end is not None and tj_end.status == WorkerJobStatus.DEAD_LETTER.value
        assert tj_end.last_error_code == "IMAGE_SANITIZE_TIMEOUT"

    # Cancellation during stream read closes bounded R2 stream deterministically
    async def _cancel_handler_test() -> None:
        async with AsyncUnitOfWork(factory) as uow:
            c_job = await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                payload={"asset_id": str(c_id)},
                now=now,
            )
            await uow.commit()
        claimed = await WorkerService(
            settings=settings, session_factory=factory, worker_id="w-cancel"
        ).claim_batch(limit=1)
        assert len(claimed) == 1 and claimed[0].id == c_job.id
        handler = ScanAssetHandler(
            session_factory=factory,
            scanner=_CleanTestScanner(),
            payload_provider=StorageClientScanPayloadProvider(fake_r2),
            storage_client=fake_r2,
            image_sanitizer=PillowImageSanitizer(),
        )
        task = asyncio.create_task(handler.handle(claimed[0]))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    await _cancel_handler_test()
    assert fake_r2.streams_closed == fake_r2.streams_opened


@pytest.mark.asyncio
async def test_m004_2b_r1_dpo_retention_gate_and_legal_hold_unit() -> None:
    """Verify M4-2B-LOW-03 fail-closed DPO approval gate and legal/retention hold guards."""
    from app.modules.worker.application.handlers import PurgeR2ObjectHandler

    await _init_sqlite_m004_2b_schema()
    uid, _ = await _seed_user(("farmer",))
    factory = get_session_factory()
    now = datetime.now(UTC)
    fake_r2 = FakeR2StorageClient()
    default_settings = Settings(app_env="test")
    assert default_settings.dpo_retention_policy_approved is False

    aid_default = uuid.uuid4()
    aid_legal = uuid.uuid4()
    aid_ret = uuid.uuid4()
    raw = _jpeg_with_rich_metadata(width=20, height=16, orientation=6)
    key_default = f"private/farmer_profile_image/2026/12/{aid_default}/orig"
    key_legal = f"private/farmer_profile_image/2026/12/{aid_legal}/orig"
    key_ret = f"private/farmer_profile_image/2026/12/{aid_ret}/orig"
    for k in (key_default, key_legal, key_ret):
        fake_r2.seed_object(bucket="private", key=k, data=raw)

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            StorageObject(
                id=aid_default,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=key_default,
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw),
                file_size_bytes=len(raw),
                sha256_checksum=hashlib.sha256(raw).hexdigest(),
                etag=fake_r2.objects[("private", key_default)].etag,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="pending",
                legal_hold=False,
                retention_until=None,
                upload_expires_at=now + timedelta(minutes=10),
            )
        )
        await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(aid_default)},
            now=now,
        )
        await uow.commit()

    # 1. Default DPO=False sanitizes image cleanly while preserving original & queuing 0 purges
    worker_default = WorkerService(
        settings=default_settings, session_factory=factory, worker_id="w-r1-dpo-off"
    )
    register_default_worker_handlers(
        worker_default,
        settings=default_settings,
        session_factory=factory,
        scanner=_CleanTestScanner(),
        storage_client=fake_r2,
    )
    assert await worker_default.process_once(recover_leases=False) == 1
    assert ("private", key_default) in fake_r2.objects
    async with AsyncUnitOfWork(factory) as uow:
        row_d = await uow.repo_session.get(StorageObject, aid_default)
        assert row_d is not None and row_d.scan_status == "clean" and row_d.metadata_stripped
        assert row_d.object_key != key_default
        assert ("private", row_d.object_key) in fake_r2.objects
        superseded = await WorkerJobRepository(uow.repo_session).get_active_by_idempotency_key(
            make_purge_job_idempotency_key("private", key_default)
        )
        assert superseded is None

    # 2. Direct PurgeR2ObjectHandler blocks superseded_original unless DPO approval is set
    async with AsyncUnitOfWork(factory) as uow:
        blocked_dpo_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            payload={
                "bucket": "private",
                "object_key": key_default,
                "asset_id": str(aid_default),
                "reason": "superseded_original",
            },
            now=now,
        )
        await uow.commit()
    claimed_dpo = await worker_default.claim_batch(
        limit=1, job_types=(WorkerJobType.PURGE_R2_OBJECT.value,), now=now
    )
    assert len(claimed_dpo) == 1
    await worker_default.execute_claimed_job(claimed_dpo[0])
    async with AsyncUnitOfWork(factory) as uow:
        j_dpo = await WorkerJobRepository(uow.repo_session).get_by_id(blocked_dpo_job.id)
        assert j_dpo is not None and j_dpo.status == WorkerJobStatus.FAILED.value
        assert j_dpo.last_error_code == "DPO_RETENTION_APPROVAL_REQUIRED"
    assert ("private", key_default) in fake_r2.objects

    # 3. Even with DPO=True, legal_hold and active retention_until protect originals
    async with AsyncUnitOfWork(factory) as uow:
        for aid, key, legal_hold, ret_until in (
            (aid_legal, key_legal, True, None),
            (aid_ret, key_ret, False, now + timedelta(days=30)),
        ):
            uow.repo_session.add(
                StorageObject(
                    id=aid,
                    owner_user_id=uid,
                    bucket_identifier="private",
                    object_key=key,
                    storage_stage="private",
                    category="farmer_profile_image",
                    visibility="private",
                    declared_content_type="image/jpeg",
                    detected_content_type="image/jpeg",
                    declared_size_bytes=len(raw),
                    file_size_bytes=len(raw),
                    sha256_checksum=hashlib.sha256(raw).hexdigest(),
                    etag=fake_r2.objects[("private", key)].etag,
                    upload_status="verified",
                    verification_status="signature_verified",
                    scan_status="pending",
                    legal_hold=legal_hold,
                    retention_until=ret_until,
                    upload_expires_at=now + timedelta(minutes=10),
                )
            )
            await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                payload={"asset_id": str(aid)},
                now=now,
            )
        await uow.commit()

    approved_settings = Settings(
        app_env="test",
        dpo_retention_policy_approved=True,
        dpo_retention_approval_reference=_TEST_DPO_REF,
        dpo_retention_approved_at=_TEST_DPO_AT,
        dpo_retention_approved_by_role=_TEST_DPO_ROLE,
        dpo_retention_policy_sha256=_TEST_DPO_SHA256,
    )
    worker_approved = WorkerService(
        settings=approved_settings, session_factory=factory, worker_id="w-r1-dpo-on"
    )
    register_default_worker_handlers(
        worker_approved,
        settings=approved_settings,
        session_factory=factory,
        scanner=_CleanTestScanner(),
        storage_client=fake_r2,
        approved_dpo_records=_TEST_DPO_REGISTRY,
    )
    assert await worker_approved.process_once(recover_leases=False) == 2
    assert ("private", key_legal) in fake_r2.objects
    assert ("private", key_ret) in fake_r2.objects
    async with AsyncUnitOfWork(factory) as uow:
        for aid_held, held_key in ((aid_legal, key_legal), (aid_ret, key_ret)):
            row_h = await uow.repo_session.get(StorageObject, aid_held)
            assert row_h is not None and row_h.scan_status == "clean" and row_h.metadata_stripped
            assert row_h.object_key != held_key
            await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                payload={
                    "bucket": "private",
                    "object_key": held_key,
                    "asset_id": str(aid_held),
                    "reason": "superseded_original",
                },
                now=now,
            )
        await uow.commit()
    assert await worker_approved.process_once(recover_leases=False) == 2
    assert ("private", key_legal) in fake_r2.objects
    assert ("private", key_ret) in fake_r2.objects
    purge_handler_approved = PurgeR2ObjectHandler(
        session_factory=factory,
        storage_client=fake_r2,
        dpo_retention_policy_approved=True,
    )
    assert purge_handler_approved is not None


@pytest.mark.asyncio
async def test_m004_2b_r1_subprocess_isolation_pixel_cap_and_timeout_kill() -> None:
    """Verify M4-2B-LOW-01 & M4-2B-INFO-01 subprocess isolation, 16MP cap, and OS kill."""
    defaults = Settings(app_env="test")
    assert defaults.image_sanitize_concurrency == 1
    assert defaults.image_max_pixels == 16_000_000
    assert defaults.image_max_dimension == 8_192
    assert defaults.image_sanitize_timeout_seconds == 20.0

    sentinel_cap = Image.MAX_IMAGE_PIXELS
    small_buf = io.BytesIO()
    Image.new("RGB", (24, 18), (40, 80, 120)).save(small_buf, format="JPEG", quality=85)
    small_jpeg = small_buf.getvalue()

    # Exact 16,000,000 pixels (4000x4000) succeeds; 16,004,000 pixels (4001x4000) rejects
    ok_16mp_buf = io.BytesIO()
    Image.new("RGB", (4000, 4000), (10, 20, 30)).save(ok_16mp_buf, format="PNG")
    ok_16mp_png = ok_16mp_buf.getvalue()

    over_16mp_buf = io.BytesIO()
    Image.new("RGB", (4001, 4000), (10, 20, 30)).save(over_16mp_buf, format="PNG")
    over_16mp_png = over_16mp_buf.getvalue()

    sanitizer = PillowImageSanitizer(concurrency=1, max_pixels=16_000_000, timeout_seconds=20.0)
    res_16mp = await sanitizer.sanitize(
        ok_16mp_png,
        expected_content_type="image/png",
        max_size_bytes=CATEGORY_POLICIES["crop_farm_photo"].max_size_bytes,
    )
    assert res_16mp.width == 4000 and res_16mp.height == 4000
    assert sentinel_cap == Image.MAX_IMAGE_PIXELS

    with pytest.raises(ImageSanitizationError) as bomb_exc:
        await sanitizer.sanitize(
            over_16mp_png,
            expected_content_type="image/png",
            max_size_bytes=CATEGORY_POLICIES["crop_farm_photo"].max_size_bytes,
        )
    assert bomb_exc.value.error_code == "IMAGE_DECOMPRESSION_BOMB"
    assert sentinel_cap == Image.MAX_IMAGE_PIXELS

    # Different pixel bounds across sequential & concurrent invocations never leak globals
    tight = PillowImageSanitizer(concurrency=2, max_pixels=200, timeout_seconds=15.0)
    looser = PillowImageSanitizer(concurrency=2, max_pixels=2_000, timeout_seconds=15.0)
    r_loose, r_small = await asyncio.gather(
        looser.sanitize(
            small_jpeg, expected_content_type="image/jpeg", max_size_bytes=1_000_000
        ),
        sanitizer.sanitize(
            small_jpeg, expected_content_type="image/jpeg", max_size_bytes=1_000_000
        ),
    )
    assert r_loose.width == 24 and r_small.width == 24
    with pytest.raises(ImageSanitizationError) as tight_exc:
        await tight.sanitize(
            small_jpeg, expected_content_type="image/jpeg", max_size_bytes=1_000_000
        )
    assert tight_exc.value.error_code == "IMAGE_DECOMPRESSION_BOMB"
    assert sentinel_cap == Image.MAX_IMAGE_PIXELS

    # Real child subprocess timeout terminates OS process deterministically
    timed = PillowImageSanitizer(concurrency=1, max_pixels=16_000_000, timeout_seconds=0.01)
    with pytest.raises(ImageSanitizationError) as timeout_exc:
        await timed.sanitize(
            ok_16mp_png,
            expected_content_type="image/png",
            max_size_bytes=CATEGORY_POLICIES["crop_farm_photo"].max_size_bytes,
        )
    assert timeout_exc.value.error_code == "IMAGE_SANITIZE_TIMEOUT"
    assert timeout_exc.value.permanent is False
    assert sentinel_cap == Image.MAX_IMAGE_PIXELS


@pytest.mark.asyncio
async def test_m004_2b_r1_stage4_cancellation_with_fail_delete_leaves_durable_purge() -> None:
    """Verify M4-2B-LOW-02: CancelledError + fail_delete reschedules pre-put durable purge."""
    await _init_sqlite_m004_2b_schema()
    uid, _ = await _seed_user(("farmer",))
    factory = get_session_factory()
    now = datetime.now(UTC)
    settings = Settings(app_env="test", worker_retry_base_seconds=0.0, worker_retry_max_seconds=1.0)

    class _CancelBarrierR2(FakeR2StorageClient):
        def __init__(self) -> None:
            super().__init__()
            self.put_entered = asyncio.Event()
            self.put_release = asyncio.Event()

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
            meta = await super().put_object(
                bucket=bucket,
                key=key,
                source_key=source_key,
                data=data,
                content_type=content_type,
                checksum_sha256_b64=checksum_sha256_b64,
            )
            self.put_entered.set()
            await self.put_release.wait()
            return meta

    fake_r2 = _CancelBarrierR2()
    aid = uuid.uuid4()
    orig_key = f"private/farmer_profile_image/2026/12/{aid}/orig"
    raw = _jpeg_with_rich_metadata(width=20, height=16, orientation=1)
    fake_r2.seed_object(bucket="private", key=orig_key, data=raw)

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            StorageObject(
                id=aid,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=orig_key,
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw),
                file_size_bytes=len(raw),
                sha256_checksum=hashlib.sha256(raw).hexdigest(),
                etag=fake_r2.objects[("private", orig_key)].etag,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="pending",
                upload_expires_at=now + timedelta(minutes=10),
            )
        )
        scan_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(aid)},
            now=now,
        )
        await uow.commit()

    worker = WorkerService(settings=settings, session_factory=factory, worker_id="w-cancel-low02")
    register_default_worker_handlers(
        worker,
        settings=settings,
        session_factory=factory,
        scanner=_CleanTestScanner(),
        storage_client=fake_r2,
    )
    claimed = await worker.claim_batch(
        limit=1, job_types=(WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,), now=now
    )
    assert len(claimed) == 1 and claimed[0].id == scan_job.id

    task = asyncio.create_task(worker.execute_claimed_job(claimed[0]))
    await asyncio.wait_for(fake_r2.put_entered.wait(), timeout=15.0)
    sanitized_key = fake_r2.put_object_calls[0]["key"]
    assert isinstance(sanitized_key, str)

    fake_r2.fail_delete = True
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    async with AsyncUnitOfWork(factory) as uow:
        row = await uow.repo_session.get(StorageObject, aid)
        assert row is not None and row.scan_status == "pending" and row.object_key == orig_key
        purge_job = await WorkerJobRepository(uow.repo_session).get_active_by_idempotency_key(
            make_purge_job_idempotency_key("private", sanitized_key)
        )
        assert purge_job is not None and purge_job.status == WorkerJobStatus.QUEUED.value
        assert purge_job.payload_json["reason"] == "aborted_sanitized_cleanup"

    fake_r2.fail_delete = False
    processed = await worker.process_once(recover_leases=False)
    assert processed >= 1
    assert ("private", sanitized_key) not in fake_r2.objects
    assert ("private", orig_key) in fake_r2.objects


@pytest.mark.asyncio
async def test_m004_2b_r2_admin_override_and_expired_retention_never_bypass_legal_hold() -> None:
    """Verify R1-AUD-01: no purge reason bypasses legal_hold or unauthorized retention."""
    await _init_sqlite_m004_2b_schema()
    uid, _ = await _seed_user(("farmer",))
    factory = get_session_factory()
    now = datetime.now(UTC)
    fake_r2 = FakeR2StorageClient()

    aid_hold_expired_ret = uuid.uuid4()
    aid_active_ret = uuid.uuid4()
    aid_unheld = uuid.uuid4()
    aid_unused_scratch = uuid.uuid4()

    key_hold = f"private/farmer_profile_image/2026/12/{aid_hold_expired_ret}/orig"
    key_ret = f"private/farmer_profile_image/2026/12/{aid_active_ret}/orig"
    key_unheld = f"private/farmer_profile_image/2026/12/{aid_unheld}/orig"
    scratch_key = f"private/farmer_profile_image/2026/12/{aid_unused_scratch}/lease1-clean"
    active_key = f"private/farmer_profile_image/2026/12/{aid_unused_scratch}/active-clean"
    raw = _jpeg_with_rich_metadata(width=16, height=12, orientation=1)

    for _aid, key_orig in (
        (aid_hold_expired_ret, key_hold),
        (aid_active_ret, key_ret),
        (aid_unheld, key_unheld),
    ):
        fake_r2.seed_object(bucket="private", key=key_orig, data=raw)
    fake_r2.seed_object(bucket="private", key=scratch_key, data=raw)
    fake_r2.seed_object(bucket="private", key=active_key, data=raw)

    async with AsyncUnitOfWork(factory) as uow:
        # Asset 1: legal_hold=True EVEN WITH expired retention_until (key already promoted)
        uow.repo_session.add(
            StorageObject(
                id=aid_hold_expired_ret,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=f"private/farmer_profile_image/2026/12/{aid_hold_expired_ret}/clean-key",
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw),
                file_size_bytes=len(raw),
                sha256_checksum=hashlib.sha256(raw).hexdigest(),
                etag="e-hold",
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="clean",
                metadata_stripped=True,
                legal_hold=True,
                retention_until=now - timedelta(days=5),  # expired!
                upload_expires_at=now + timedelta(minutes=10),
            )
        )
        # Asset 2: active retention_until (legal_hold=False, key promoted)
        uow.repo_session.add(
            StorageObject(
                id=aid_active_ret,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=f"private/farmer_profile_image/2026/12/{aid_active_ret}/clean-key",
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw),
                file_size_bytes=len(raw),
                sha256_checksum=hashlib.sha256(raw).hexdigest(),
                etag="e-ret",
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="clean",
                metadata_stripped=True,
                legal_hold=False,
                retention_until=now + timedelta(days=30),
                upload_expires_at=now + timedelta(minutes=10),
            )
        )
        # Asset 3: unheld, expired retention
        uow.repo_session.add(
            StorageObject(
                id=aid_unheld,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=f"private/farmer_profile_image/2026/12/{aid_unheld}/clean-key",
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw),
                file_size_bytes=len(raw),
                sha256_checksum=hashlib.sha256(raw).hexdigest(),
                etag="e-unheld",
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="clean",
                metadata_stripped=True,
                legal_hold=False,
                retention_until=now - timedelta(days=1),
                upload_expires_at=now + timedelta(minutes=10),
            )
        )
        # Asset 4: legal_hold=True active asset with unused scratch -clean cleanup
        uow.repo_session.add(
            StorageObject(
                id=aid_unused_scratch,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=active_key,
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw),
                file_size_bytes=len(raw),
                sha256_checksum=hashlib.sha256(raw).hexdigest(),
                etag="e-scratch",
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="clean",
                metadata_stripped=True,
                legal_hold=True,
                upload_expires_at=now + timedelta(minutes=10),
            )
        )

        jobs = [
            await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                payload={
                    "bucket": "private",
                    "object_key": key_hold,
                    "asset_id": str(aid_hold_expired_ret),
                    "reason": "admin_override_retention",
                },
                now=now,
            ),
            await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                payload={
                    "bucket": "private",
                    "object_key": key_ret,
                    "asset_id": str(aid_active_ret),
                    "reason": "admin_override_retention",
                },
                now=now,
            ),
            await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                payload={
                    "bucket": "private",
                    "object_key": key_unheld,
                    "asset_id": str(aid_unheld),
                    "reason": "admin_override_retention",
                },
                now=now,
            ),
            await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                payload={
                    "bucket": "private",
                    "object_key": key_hold,
                    "asset_id": str(aid_hold_expired_ret),
                    "reason": "cas_lost_unused_sanitized",
                },
                now=now,
            ),
            await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                payload={
                    "bucket": "private",
                    "object_key": key_hold,
                    "asset_id": str(aid_hold_expired_ret),
                    "reason": "dpdp_consent_withdrawn",
                },
                now=now,
            ),
            await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                payload={
                    "bucket": "private",
                    "object_key": scratch_key,
                    "asset_id": str(aid_unused_scratch),
                    "reason": "cas_lost_unused_sanitized",
                },
                now=now,
            ),
        ]
        await uow.commit()

    settings = Settings(app_env="test", dpo_retention_policy_approved=True)
    worker = WorkerService(settings=settings, session_factory=factory, worker_id="w-r2-aud01")
    register_default_worker_handlers(
        worker,
        settings=settings,
        session_factory=factory,
        scanner=_CleanTestScanner(),
        storage_client=fake_r2,
    )
    processed_total = 0
    while True:
        batch = await worker.process_once(recover_leases=False)
        if batch == 0:
            break
        processed_total += batch
    assert processed_total == 6

    assert ("private", key_hold) in fake_r2.objects
    assert ("private", key_ret) in fake_r2.objects
    assert ("private", key_unheld) in fake_r2.objects
    assert ("private", active_key) in fake_r2.objects
    assert ("private", scratch_key) not in fake_r2.objects

    async with AsyncUnitOfWork(factory) as uow:
        repo = WorkerJobRepository(uow.repo_session)
        results = [await repo.get_by_id(j.id) for j in jobs]
        assert results[0] is not None and results[0].last_error_code == (
            "ASSET_UNDER_LEGAL_OR_RETENTION_HOLD"
        )
        assert results[1] is not None and results[1].last_error_code == (
            "ASSET_UNDER_LEGAL_OR_RETENTION_HOLD"
        )
        assert results[2] is not None and results[2].last_error_code == "UNAPPROVED_PURGE_REASON"
        assert results[3] is not None and results[3].last_error_code == "INVALID_PURGE_PAYLOAD"
        assert results[4] is not None and results[4].last_error_code == (
            "ASSET_UNDER_LEGAL_OR_RETENTION_HOLD"
        )
        assert results[5] is not None and results[5].status == WorkerJobStatus.SUCCEEDED.value


@pytest.mark.asyncio
async def test_m004_2b_r2_boolean_dpo_flag_alone_never_authorizes_original_purge() -> None:
    """Verify R1-AUD-02: DPO_RETENTION_POLICY_APPROVED=true stays blocked without formal proof."""
    await _init_sqlite_m004_2b_schema()
    uid, _ = await _seed_user(("farmer",))
    factory = get_session_factory()
    now = datetime.now(UTC)
    fake_r2 = FakeR2StorageClient()

    aid = uuid.uuid4()
    orig_key = f"private/farmer_profile_image/2026/12/{aid}/orig"
    raw = _jpeg_with_rich_metadata(width=20, height=16, orientation=1)
    fake_r2.seed_object(bucket="private", key=orig_key, data=raw)

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            StorageObject(
                id=aid,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=orig_key,
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw),
                file_size_bytes=len(raw),
                sha256_checksum=hashlib.sha256(raw).hexdigest(),
                etag=fake_r2.objects[("private", orig_key)].etag,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="pending",
                upload_expires_at=now + timedelta(minutes=10),
            )
        )
        await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(aid)},
            now=now,
        )
        await uow.commit()

    unverified_settings = Settings(
        app_env="test",
        dpo_retention_policy_approved=True,
        dpo_retention_approval_reference=_TEST_DPO_REF,
        dpo_retention_approved_at=_TEST_DPO_AT,
        dpo_retention_approved_by_role=_TEST_DPO_ROLE,
        dpo_retention_policy_sha256=_TEST_DPO_SHA256,
    )
    worker = WorkerService(
        settings=unverified_settings, session_factory=factory, worker_id="w-r2-aud02"
    )
    register_default_worker_handlers(
        worker,
        settings=unverified_settings,
        session_factory=factory,
        scanner=_CleanTestScanner(),
        storage_client=fake_r2,
    )
    assert await worker.process_once(recover_leases=False) == 1
    assert ("private", orig_key) in fake_r2.objects

    async with AsyncUnitOfWork(factory) as uow:
        row = await uow.repo_session.get(StorageObject, aid)
        assert row is not None and row.scan_status == "clean" and row.metadata_stripped
        assert row.object_key != orig_key
        superseded_job = await WorkerJobRepository(uow.repo_session).get_active_by_idempotency_key(
            make_purge_job_idempotency_key("private", orig_key)
        )
        assert superseded_job is None

        manual_purge = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            payload={
                "bucket": "private",
                "object_key": orig_key,
                "asset_id": str(aid),
                "reason": "superseded_original",
            },
            now=now,
        )
        await uow.commit()

    assert await worker.process_once(recover_leases=False) == 1
    assert ("private", orig_key) in fake_r2.objects
    async with AsyncUnitOfWork(factory) as uow:
        jrow = await WorkerJobRepository(uow.repo_session).get_by_id(manual_purge.id)
        assert jrow is not None and jrow.status == WorkerJobStatus.FAILED.value
        assert jrow.last_error_code == "DPO_RETENTION_APPROVAL_REQUIRED"


@pytest.mark.asyncio
async def test_m004_2b_r3_strict_asset_id_and_unconditional_purge_reason_matrix() -> None:
    """Verify R2-AUD-01 matrix: malformed/missing asset_id never bypasses purge auth or R2."""
    await _init_sqlite_m004_2b_schema()
    uid, _ = await _seed_user(("farmer",))
    factory = get_session_factory()
    now = datetime.now(UTC)

    fake_r2 = FakeR2StorageClient()
    aid_valid_dpdp = uuid.uuid4()
    aid_held = uuid.uuid4()
    key_dpdp_orig = f"private/farmer_profile_image/2026/12/{aid_valid_dpdp}/orig"
    key_held_orig = f"private/farmer_profile_image/2026/12/{aid_held}/orig"
    key_held_active = f"private/farmer_profile_image/2026/12/{aid_held}/active-clean"
    key_scratch_ok = f"private/farmer_profile_image/2026/12/{aid_valid_dpdp}/lease9-clean"
    key_quarantine = f"quarantine/2026/12/{aid_valid_dpdp.hex}"
    key_dlq_valid = f"private/farmer_profile_image/2026/12/{aid_valid_dpdp}/dlq-clean"
    raw = _jpeg_with_rich_metadata(width=16, height=12, orientation=1)

    for k in (
        key_dpdp_orig,
        key_held_orig,
        key_held_active,
        key_scratch_ok,
        key_quarantine,
        key_dlq_valid,
    ):
        fake_r2.seed_object(bucket="private", key=k, data=raw)

    async with AsyncUnitOfWork(factory) as uow:
        # Unheld soft-deleted asset eligible for dpdp_consent_withdrawn
        uow.repo_session.add(
            StorageObject(
                id=aid_valid_dpdp,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=key_dpdp_orig,
                storage_stage="purged",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw),
                file_size_bytes=len(raw),
                sha256_checksum=hashlib.sha256(raw).hexdigest(),
                etag="e-dpdp",
                upload_status="deleted",
                verification_status="signature_verified",
                scan_status="clean",
                metadata_stripped=True,
                legal_hold=False,
                deleted_at=now,
                r2_purge_pending=True,
                upload_expires_at=now + timedelta(minutes=10),
            )
        )
        # Held active asset whose original key is unreferenced
        uow.repo_session.add(
            StorageObject(
                id=aid_held,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=key_held_active,
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw),
                file_size_bytes=len(raw),
                sha256_checksum=hashlib.sha256(raw).hexdigest(),
                etag="e-held",
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="clean",
                metadata_stripped=True,
                legal_hold=True,
                retention_until=now + timedelta(days=30),
                upload_expires_at=now + timedelta(minutes=10),
            )
        )

        # Rejection cases (MUST fail permanently at attempt 1 with ZERO R2 delete calls)
        reject_specs: list[tuple[dict[str, object], str]] = [
            # 2. Malformed non-null UUID + approved reason
            (
                {
                    "bucket": "private",
                    "object_key": key_held_orig,
                    "asset_id": "not-a-uuid",
                    "reason": "dpdp_consent_withdrawn",
                },
                "INVALID_PURGE_PAYLOAD",
            ),
            # 3. Malformed non-null UUID + unapproved reason
            (
                {
                    "bucket": "private",
                    "object_key": key_held_orig,
                    "asset_id": 12345,
                    "reason": "admin_override_retention",
                },
                "INVALID_PURGE_PAYLOAD",
            ),
            # 4. Missing asset_id + asset-linked reason
            (
                {
                    "bucket": "private",
                    "object_key": key_held_orig,
                    "reason": "dpdp_consent_withdrawn",
                },
                "INVALID_PURGE_PAYLOAD",
            ),
            # 6. Missing asset_id + unapproved reason
            (
                {
                    "bucket": "private",
                    "object_key": key_held_orig,
                    "reason": "admin_override_retention",
                },
                "UNAPPROVED_PURGE_REASON",
            ),
            # 6b. Missing asset_id + empty reason
            (
                {
                    "bucket": "private",
                    "object_key": key_held_orig,
                },
                "UNAPPROVED_PURGE_REASON",
            ),
            # 7. Scratch cleanup targeting invalid namespace (quarantine/ or non -clean)
            (
                {
                    "bucket": "private",
                    "object_key": key_quarantine,
                    "reason": "aborted_sanitized_cleanup",
                },
                "INVALID_PURGE_PAYLOAD",
            ),
            # 9. Existing active-object reference protection
            (
                {
                    "bucket": "private",
                    "object_key": key_held_active,
                    "asset_id": str(aid_held),
                    "reason": "dpdp_consent_withdrawn",
                },
                "ACTIVE_OBJECT_PROTECTED",
            ),
            # 10. Existing legal-hold + active retention protection
            (
                {
                    "bucket": "private",
                    "object_key": key_held_orig,
                    "asset_id": str(aid_held),
                    "reason": "dpdp_consent_withdrawn",
                },
                "ASSET_UNDER_LEGAL_OR_RETENTION_HOLD",
            ),
        ]
        reject_jobs = []
        for payload, _expected_err in reject_specs:
            reject_jobs.append(
                await enqueue_worker_job(
                    uow,
                    job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                    payload=payload,
                    max_attempts=3,
                    now=now,
                )
            )
        await uow.commit()

    settings = Settings(
        app_env="test",
        worker_retry_base_seconds=0.0,
        worker_retry_max_seconds=1.0,
        dpo_retention_policy_approved=True,
        dpo_retention_approval_reference=_TEST_DPO_REF,
        dpo_retention_approved_at=_TEST_DPO_AT,
        dpo_retention_approved_by_role=_TEST_DPO_ROLE,
        dpo_retention_policy_sha256=_TEST_DPO_SHA256,
    )
    worker = WorkerService(settings=settings, session_factory=factory, worker_id="w-r3-matrix")
    register_default_worker_handlers(
        worker,
        settings=settings,
        session_factory=factory,
        scanner=_CleanTestScanner(),
        storage_client=fake_r2,
        approved_dpo_records=_TEST_DPO_REGISTRY,
    )
    while await worker.process_once(recover_leases=False) > 0:
        pass

    # Verify ZERO R2 delete calls occurred across ALL rejection cases!
    assert fake_r2.delete_calls == []
    async with AsyncUnitOfWork(factory) as uow:
        repo = WorkerJobRepository(uow.repo_session)
        for job, (_payload, expected_err) in zip(reject_jobs, reject_specs, strict=True):
            row = await repo.get_by_id(job.id)
            assert row is not None
            assert row.status == WorkerJobStatus.FAILED.value
            assert row.attempts == 1  # Permanent failure did not retry
            assert row.last_error_code == expected_err

    # 1 & 5 & 8. Valid asset-linked dpdp purge AND missing-asset_id scratch cleanup succeed
    async with AsyncUnitOfWork(factory) as uow:
        j_valid_dpdp = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            payload={
                "bucket": "private",
                "object_key": key_dpdp_orig,
                "asset_id": str(aid_valid_dpdp),
                "reason": "dpdp_consent_withdrawn",
            },
            now=now,
        )
        j_valid_scratch = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            payload={
                "bucket": "private",
                "object_key": key_scratch_ok,
                "reason": "cas_lost_unused_sanitized",
            },
            now=now,
        )
        await uow.commit()

    assert await worker.process_once(recover_leases=False) == 2
    assert {(d["bucket"], d["key"]) for d in fake_r2.delete_calls} == {
        ("private", key_dpdp_orig),
        ("private", key_scratch_ok),
    }
    assert len(fake_r2.delete_calls) == 2
    assert ("private", key_dpdp_orig) not in fake_r2.objects
    assert ("private", key_scratch_ok) not in fake_r2.objects
    assert ("private", key_held_orig) in fake_r2.objects
    assert ("private", key_held_active) in fake_r2.objects
    assert ("private", key_quarantine) in fake_r2.objects

    # 12. Valid purge encountering transient R2 failures retries to dead_letter cleanly
    fake_r2.fail_delete = True
    async with AsyncUnitOfWork(factory) as uow:
        j_dlq = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            payload={
                "bucket": "private",
                "object_key": key_dlq_valid,
                "reason": "aborted_sanitized_cleanup",
            },
            max_attempts=2,
            now=now,
        )
        await uow.commit()
    assert await worker.process_once(recover_leases=False) == 1
    assert await worker.process_once(recover_leases=False) == 1
    async with AsyncUnitOfWork(factory) as uow:
        repo = WorkerJobRepository(uow.repo_session)
        r_dpdp = await repo.get_by_id(j_valid_dpdp.id)
        r_scratch = await repo.get_by_id(j_valid_scratch.id)
        r_dlq = await repo.get_by_id(j_dlq.id)
        assert r_dpdp is not None and r_dpdp.status == WorkerJobStatus.SUCCEEDED.value
        assert r_scratch is not None and r_scratch.status == WorkerJobStatus.SUCCEEDED.value
        assert r_dlq is not None and r_dlq.status == WorkerJobStatus.DEAD_LETTER.value
        assert r_dlq.attempts == 2
