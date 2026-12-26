"""Live PostgreSQL 16 + Redis 7 integration tests for M004-2B sanitization, CAS, & DPDP."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.config import Settings, get_settings
from app.core.database import get_session_factory
from app.core.security import create_access_token
from app.core.uow import AsyncUnitOfWork
from app.main import create_app
from app.modules.storage.application.service import StorageService, get_storage_service_dep
from app.modules.storage.domain.policies import make_purge_job_idempotency_key
from app.modules.storage.domain.storage_client import PutObjectMetadata
from app.modules.storage.infrastructure.models import StorageObject
from app.modules.users.application.service import (
    UserProfileService,
    get_user_profile_service_dep,
)
from app.modules.users.infrastructure.models import User, UserProfile, UserRole
from app.modules.worker.application.handlers import register_default_worker_handlers
from app.modules.worker.application.service import WorkerService, enqueue_worker_job
from app.modules.worker.domain.schemas import WorkerJobStatus, WorkerJobType
from app.modules.worker.infrastructure.repository import WorkerJobRepository
from tests.test_m004_2b_sanitizer_unit import (
    _CleanTestScanner,
    _jpeg_with_rich_metadata,
)
from tests.test_phase_3c_unit_storage import FakeR2StorageClient

_TEST_DPO_REF = "TEST-ONLY-DPO-PG-2026-001"
_TEST_DPO_AT = "2026-12-22T00:00:00Z"
_TEST_DPO_ROLE = "DPO-Test"
_TEST_DPO_SHA256 = "b" * 64
_TEST_DPO_REGISTRY = frozenset({(_TEST_DPO_REF, _TEST_DPO_SHA256)})


class _BarrierPutFakeR2(FakeR2StorageClient):
    """FakeR2StorageClient subclass that can pause inside put_object after storing object."""

    def __init__(self) -> None:
        super().__init__()
        self.pause_first_put = False
        self._put_count = 0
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
        self._put_count += 1
        if self.pause_first_put and self._put_count == 1:
            self.put_entered.set()
            await self.put_release.wait()
        return meta


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_m004_2b_end_to_end_upload_pillow_sanitize_purge_and_avatar_gate() -> None:
    """Verify full API upload -> PG worker Pillow EXIF strip -> purge -> download & avatar."""
    factory = get_session_factory()
    uid = uuid.uuid4()
    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            User(
                id=uid,
                phone_e164=f"+9197{uid.int % 100000000:08d}",
                is_phone_verified=True,
                is_active=True,
                token_version=1,
            )
        )
        uow.repo_session.add(
            UserProfile(user_id=uid, full_name="PG 2B User", preferred_language="en")
        )
        uow.repo_session.add(
            UserRole(
                id=uuid.uuid4(),
                user_id=uid,
                role_code="farmer",
                assigned_by=uid,
                assigned_reason="M004-2B PG E2E fixture",
            )
        )
        await uow.commit()

    token = create_access_token(str(uid), ["farmer"], token_version=1)
    fake_r2 = FakeR2StorageClient()
    app = create_app()
    storage_svc = StorageService(storage_client=fake_r2)
    user_svc = UserProfileService(storage_client=fake_r2)
    app.dependency_overrides[get_storage_service_dep] = lambda: storage_svc
    app.dependency_overrides[get_user_profile_service_dep] = lambda: user_svc

    raw_jpeg = _jpeg_with_rich_metadata(
        width=28, height=18, orientation=6, trailing_polyglot=b"PG_E2E_POLYGLOT"
    )
    sha_hex = hashlib.sha256(raw_jpeg).hexdigest()
    now = datetime.now(UTC)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        init_res = await c.post(
            "/api/v1/storage/uploads",
            json={
                "category": "farmer_profile_image",
                "declared_content_type": "image/jpeg",
                "declared_size_bytes": len(raw_jpeg),
                "original_filename": "gps_avatar.jpg",
                "declared_sha256": sha_hex,
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert init_res.status_code == 201
        asset_id = uuid.UUID(init_res.json()["asset_id"])
        # Extract exact quarantine key created by initiate_upload
        async with AsyncUnitOfWork(factory) as uow:
            init_row = await uow.repo_session.get(StorageObject, asset_id)
            assert init_row is not None
            quarantine_key = init_row.object_key
            bucket = init_row.bucket_identifier

        fake_r2.seed_object(bucket=bucket, key=quarantine_key, data=raw_jpeg)
        comp = await c.post(
            f"/api/v1/storage/uploads/{asset_id}/complete",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert comp.status_code == 200
        assert comp.json()["scan_status"] == "pending"
        assert comp.json()["metadata_stripped"] is False

        # Blocked before worker finishes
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
            pre_row = await uow.repo_session.get(StorageObject, asset_id)
            assert pre_row is not None
            assert pre_row.last_scan_job_id is not None
            pre_key = pre_row.object_key
            scan_job = await WorkerJobRepository(uow.repo_session).get_by_id(
                pre_row.last_scan_job_id
            )
            assert scan_job is not None and scan_job.status == WorkerJobStatus.QUEUED.value

        settings_approved = Settings(
            app_env="test",
            dpo_retention_policy_approved=True,
            dpo_retention_approval_reference=_TEST_DPO_REF,
            dpo_retention_approved_at=_TEST_DPO_AT,
            dpo_retention_approved_by_role=_TEST_DPO_ROLE,
            dpo_retention_policy_sha256=_TEST_DPO_SHA256,
        )
        worker = WorkerService(
            settings=settings_approved,
            session_factory=factory,
            worker_id=f"pg-2b-{uuid.uuid4().hex[:6]}",
        )
        register_default_worker_handlers(
            worker,
            settings=settings_approved,
            session_factory=factory,
            scanner=_CleanTestScanner(),
            storage_client=fake_r2,
            approved_dpo_records=_TEST_DPO_REGISTRY,
        )
        assert await worker.process_once(recover_leases=False) >= 1

        async with AsyncUnitOfWork(factory) as uow:
            post_row = await uow.repo_session.get(StorageObject, asset_id)
            assert post_row is not None
            assert post_row.scan_status == "clean"
            assert post_row.metadata_stripped is True
            assert post_row.object_key != pre_key
            assert post_row.object_key.startswith("private/")
            assert (bucket, pre_key) not in fake_r2.objects
            assert (bucket, post_row.object_key) in fake_r2.objects
            clean_data = fake_r2.objects[(bucket, post_row.object_key)].data
            assert b"SensitivePhoneMaker" not in clean_data
            assert b"PG_E2E_POLYGLOT" not in clean_data

        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": str(asset_id)},
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200
        assert (
            await c.get(
                f"/api/v1/storage/assets/{asset_id}/download-url",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200
    _ = now


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_m004_2b_stale_worker_cas_loss_and_unused_sanitized_cleanup() -> None:
    """Verify real PG lease takeover + CAS fencing leaves winner intact & purges loser key."""
    factory = get_session_factory()
    now = datetime.now(UTC)
    uid = uuid.uuid4()
    aid = uuid.uuid4()
    raw_jpeg = _jpeg_with_rich_metadata(width=20, height=14, orientation=1)
    orig_key = f"private/crop_farm_photo/2026/12/{aid}/orig"
    bucket = get_settings().storage_bucket_private

    fake_r2 = _BarrierPutFakeR2()
    fake_r2.seed_object(bucket=bucket, key=orig_key, data=raw_jpeg)
    fake_r2.pause_first_put = True

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            User(
                id=uid,
                phone_e164=f"+9196{uid.int % 100000000:08d}",
                is_phone_verified=True,
                is_active=True,
            )
        )
        await uow.repo_session.flush()
        uow.repo_session.add(
            StorageObject(
                id=aid,
                owner_user_id=uid,
                bucket_identifier=bucket,
                object_key=orig_key,
                storage_stage="private",
                category="crop_farm_photo",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw_jpeg),
                file_size_bytes=len(raw_jpeg),
                sha256_checksum=hashlib.sha256(raw_jpeg).hexdigest(),
                etag=fake_r2.objects[(bucket, orig_key)].etag,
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
            max_attempts=3,
            now=now,
        )
        await uow.commit()

    settings_short = Settings(
        app_env="test",
        worker_lease_seconds=5,
        worker_retry_base_seconds=0.0,
        worker_retry_max_seconds=1.0,
        dpo_retention_policy_approved=True,
        dpo_retention_approval_reference=_TEST_DPO_REF,
        dpo_retention_approved_at=_TEST_DPO_AT,
        dpo_retention_approved_by_role=_TEST_DPO_ROLE,
        dpo_retention_policy_sha256=_TEST_DPO_SHA256,
    )
    w1 = WorkerService(
        settings=settings_short,
        session_factory=factory,
        worker_id=f"w1-stale-{uuid.uuid4().hex[:4]}",
    )
    w2 = WorkerService(
        settings=settings_short, session_factory=factory, worker_id=f"w2-win-{uuid.uuid4().hex[:4]}"
    )
    for w in (w1, w2):
        register_default_worker_handlers(
            w,
            settings=settings_short,
            session_factory=factory,
            scanner=_CleanTestScanner(),
            storage_client=fake_r2,
            approved_dpo_records=_TEST_DPO_REGISTRY,
        )

    # Worker 1 claims job & stalls after writing sanitized_key_1
    claimed_1 = await w1.claim_batch(
        limit=1,
        now=now,
        job_types=(WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,),
    )
    assert len(claimed_1) == 1 and claimed_1[0].id == job.id
    try:
        t1 = asyncio.create_task(w1.execute_claimed_job(claimed_1[0]))
        await asyncio.wait_for(fake_r2.put_entered.wait(), timeout=5.0)
        stale_sanitized_key = fake_r2.put_object_calls[0]["key"]
        assert isinstance(stale_sanitized_key, str)

        # Lease expires -> Worker 2 reclaims and wins PG CAS
        reclaim_at = now + timedelta(seconds=10)
        reclaimed, _dlq = await w2.recover_expired_leases(now=reclaim_at)
        assert reclaimed == 1
        claimed_2 = await w2.claim_batch(
            limit=1,
            now=reclaim_at,
            job_types=(WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,),
        )
        assert len(claimed_2) == 1 and claimed_2[0].id == job.id
        await w2.execute_claimed_job(claimed_2[0])

        async with AsyncUnitOfWork(factory) as uow:
            winner_row = await uow.repo_session.get(StorageObject, aid)
            assert winner_row is not None
            winner_key = winner_row.object_key
            assert winner_row.scan_status == "clean"
            assert winner_row.metadata_stripped is True
            assert winner_key != orig_key
            assert winner_key != stale_sanitized_key

        # Unblock Worker 1 -> stale Worker 1 loses Stage 4 CAS and purges ONLY stale_sanitized_key
        fake_r2.put_release.set()
        await t1

        async with AsyncUnitOfWork(factory) as uow:
            final_row = await uow.repo_session.get(StorageObject, aid)
            assert final_row is not None
            assert final_row.object_key == winner_key
            assert final_row.scan_status == "clean"
            job_row = await WorkerJobRepository(uow.repo_session).get_by_id(job.id)
            assert job_row is not None and job_row.status == WorkerJobStatus.SUCCEEDED.value

        assert (bucket, winner_key) in fake_r2.objects
        assert (bucket, orig_key) not in fake_r2.objects
        assert (bucket, stale_sanitized_key) not in fake_r2.objects
    finally:
        fake_r2.put_release.set()
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM worker_jobs WHERE id = :jid"), {"jid": job.id}
            )
            await uow.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_m004_2b_dpdp_withdraw_consent_races_scan_and_durable_purge_retry() -> None:
    """Verify DPDP withdrawal cancels queued scans, beats in-flight CAS, & retries purge."""
    factory = get_session_factory()
    now = datetime.now(UTC)
    uid = uuid.uuid4()
    queued_id = uuid.uuid4()
    inflight_id = uuid.uuid4()
    bucket = get_settings().storage_bucket_private
    raw_jpeg = _jpeg_with_rich_metadata(width=18, height=12, orientation=1)

    q_key = f"private/farmer_profile_image/2026/12/{queued_id}/orig"
    in_key = f"private/crop_farm_photo/2026/12/{inflight_id}/orig"

    fake_r2 = _BarrierPutFakeR2()
    fake_r2.seed_object(bucket=bucket, key=q_key, data=raw_jpeg)
    fake_r2.seed_object(bucket=bucket, key=in_key, data=raw_jpeg)
    fake_r2.pause_first_put = True

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            User(
                id=uid,
                phone_e164=f"+9195{uid.int % 100000000:08d}",
                is_phone_verified=True,
                is_active=True,
            )
        )
        await uow.repo_session.flush()
        uow.repo_session.add(
            UserProfile(user_id=uid, full_name="DPDP Race User", preferred_language="hi")
        )
        for aid, cat, key in (
            (queued_id, "farmer_profile_image", q_key),
            (inflight_id, "crop_farm_photo", in_key),
        ):
            uow.repo_session.add(
                StorageObject(
                    id=aid,
                    owner_user_id=uid,
                    bucket_identifier=bucket,
                    object_key=key,
                    storage_stage="private",
                    category=cat,
                    visibility="private",
                    declared_content_type="image/jpeg",
                    detected_content_type="image/jpeg",
                    declared_size_bytes=len(raw_jpeg),
                    file_size_bytes=len(raw_jpeg),
                    sha256_checksum=hashlib.sha256(raw_jpeg).hexdigest(),
                    etag=fake_r2.objects[(bucket, key)].etag,
                    upload_status="verified",
                    verification_status="signature_verified",
                    scan_status="pending",
                    upload_expires_at=now + timedelta(minutes=10),
                )
            )
        q_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(queued_id)},
            idempotency_key=f"scan:{queued_id}:orig",
            priority=200,
            now=now,
        )
        in_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(inflight_id)},
            idempotency_key=f"scan:{inflight_id}:orig",
            priority=50,  # claimed first
            now=now,
        )
        await uow.commit()

    settings = Settings(app_env="test", worker_retry_base_seconds=0.0, worker_retry_max_seconds=1.0)
    worker = WorkerService(
        settings=settings, session_factory=factory, worker_id=f"w-dpdp-{uuid.uuid4().hex[:5]}"
    )
    register_default_worker_handlers(
        worker,
        settings=settings,
        session_factory=factory,
        scanner=_CleanTestScanner(),
        storage_client=fake_r2,
    )

    # Claim ONLY 1 job (inflight_id) & pause right after put_object writes sanitized_key
    claimed = await worker.claim_batch(
        limit=1,
        now=now,
        job_types=(WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,),
    )
    assert len(claimed) == 1 and claimed[0].id == in_job.id
    try:
        t_scan = asyncio.create_task(worker.execute_claimed_job(claimed[0]))
        await asyncio.wait_for(fake_r2.put_entered.wait(), timeout=5.0)
        inflight_sanitized_key = fake_r2.put_object_calls[0]["key"]

        # Force transient delete failure so durable purge_r2_object retry is proven in live PG
        fake_r2.fail_delete = True
        await UserProfileService(storage_client=fake_r2).withdraw_consent(
            user_id=uid, request_id="req-dpdp-2b-race"
        )

        # Unblock in-flight worker -> loses CAS & enqueues purge_r2_object(inflight_sanitized_key)
        fake_r2.put_release.set()
        await t_scan

        async with AsyncUnitOfWork(factory) as uow:
            q_asset = await uow.repo_session.get(StorageObject, queued_id)
            in_asset = await uow.repo_session.get(StorageObject, inflight_id)
            q_jrow = await WorkerJobRepository(uow.repo_session).get_by_id(q_job.id)
            in_jrow = await WorkerJobRepository(uow.repo_session).get_by_id(in_job.id)
            assert q_jrow is not None and q_jrow.status == WorkerJobStatus.CANCELLED.value
            assert in_jrow is not None and in_jrow.status == WorkerJobStatus.SUCCEEDED.value
            assert (
                q_asset is not None
                and q_asset.deleted_at is not None
                and q_asset.upload_status == "deleted"
            )
            assert in_asset is not None
            assert in_asset.deleted_at is not None
            assert in_asset.upload_status == "deleted"
            assert in_asset.scan_status == "pending"  # NEVER resurrected to clean!
            assert in_asset.metadata_stripped is False

        # Recover R2 & process remaining durable purge_r2_object jobs in PG
        fake_r2.fail_delete = False
        while await worker.process_once(recover_leases=False) > 0:
            pass

        assert (bucket, q_key) not in fake_r2.objects
        assert (bucket, in_key) not in fake_r2.objects
        assert (bucket, inflight_sanitized_key) not in fake_r2.objects

        async with AsyncUnitOfWork(factory) as uow:
            p_job = await WorkerJobRepository(uow.repo_session).get_active_by_idempotency_key(
                make_purge_job_idempotency_key(bucket, inflight_sanitized_key)
            )
            assert p_job is not None and p_job.status == WorkerJobStatus.SUCCEEDED.value
            ref_in = await uow.repo_session.get(StorageObject, inflight_id)
            assert ref_in is not None and ref_in.r2_purge_pending is False
    finally:
        fake_r2.put_release.set()
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM worker_jobs WHERE id = ANY(:jids)"),
                {"jids": [q_job.id, in_job.id]},
            )
            await uow.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_m004_2b_r1_dpo_retention_gate_and_legal_hold_fail_closed() -> None:
    """Verify M4-2B-LOW-03 live PG fail-closed DPO gate and legal_hold purge protections."""
    factory = get_session_factory()
    now = datetime.now(UTC)
    uid = uuid.uuid4()
    aid_default = uuid.uuid4()
    aid_held = uuid.uuid4()
    bucket = get_settings().storage_bucket_private
    raw_jpeg = _jpeg_with_rich_metadata(width=20, height=14, orientation=6)
    key_default = f"private/farmer_profile_image/2026/12/{aid_default}/orig"
    key_held = f"private/crop_farm_photo/2026/12/{aid_held}/orig"

    fake_r2 = FakeR2StorageClient()
    fake_r2.seed_object(bucket=bucket, key=key_default, data=raw_jpeg)
    fake_r2.seed_object(bucket=bucket, key=key_held, data=raw_jpeg)

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            User(
                id=uid,
                phone_e164=f"+9195{uid.int % 100000000:08d}",
                is_phone_verified=True,
                is_active=True,
            )
        )
        await uow.repo_session.flush()
        for aid, key, hold in ((aid_default, key_default, False), (aid_held, key_held, True)):
            uow.repo_session.add(
                StorageObject(
                    id=aid,
                    owner_user_id=uid,
                    bucket_identifier=bucket,
                    object_key=key,
                    storage_stage="private",
                    category="farmer_profile_image" if not hold else "crop_farm_photo",
                    visibility="private",
                    declared_content_type="image/jpeg",
                    detected_content_type="image/jpeg",
                    declared_size_bytes=len(raw_jpeg),
                    file_size_bytes=len(raw_jpeg),
                    sha256_checksum=hashlib.sha256(raw_jpeg).hexdigest(),
                    etag=fake_r2.objects[(bucket, key)].etag,
                    upload_status="verified",
                    verification_status="signature_verified",
                    scan_status="pending",
                    legal_hold=hold,
                    upload_expires_at=now + timedelta(minutes=10),
                )
            )
        job_default = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(aid_default)},
            now=now,
        )
        job_held = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(aid_held)},
            now=now,
        )
        await uow.commit()

    created_job_ids = [job_default.id, job_held.id]
    try:
        # Process default asset with dpo_retention_policy_approved=False
        w_off = WorkerService(
            settings=Settings(app_env="test"),
            session_factory=factory,
            worker_id=f"pg-r1-off-{uuid.uuid4().hex[:4]}",
        )
        register_default_worker_handlers(
            w_off,
            settings=Settings(app_env="test"),
            session_factory=factory,
            scanner=_CleanTestScanner(),
            storage_client=fake_r2,
        )
        c1 = await w_off.claim_batch(limit=1, now=now)
        assert len(c1) == 1 and c1[0].id == job_default.id
        await w_off.execute_claimed_job(c1[0])

        async with AsyncUnitOfWork(factory) as uow:
            r_def = await uow.repo_session.get(StorageObject, aid_default)
            assert r_def is not None and r_def.scan_status == "clean" and r_def.metadata_stripped
            assert r_def.object_key != key_default
            assert (bucket, key_default) in fake_r2.objects
            assert (bucket, r_def.object_key) in fake_r2.objects
            cleanup_job = await uow.repo_session.scalar(
                text(
                    "SELECT id FROM worker_jobs WHERE idempotency_key = :ik"
                ),
                {"ik": make_purge_job_idempotency_key(bucket, r_def.object_key)},
            )
            _ = cleanup_job
            cancel_row = await WorkerJobRepository(
                uow.repo_session
            ).get_active_by_idempotency_key(make_purge_job_idempotency_key(bucket, key_default))
            assert cancel_row is None

        # Process held asset even with dpo_retention_policy_approved=True
        s_on = Settings(
            app_env="test",
            dpo_retention_policy_approved=True,
            dpo_retention_approval_reference=_TEST_DPO_REF,
            dpo_retention_approved_at=_TEST_DPO_AT,
            dpo_retention_approved_by_role=_TEST_DPO_ROLE,
            dpo_retention_policy_sha256=_TEST_DPO_SHA256,
        )
        w_on = WorkerService(
            settings=s_on,
            session_factory=factory,
            worker_id=f"pg-r1-on-{uuid.uuid4().hex[:4]}",
        )
        register_default_worker_handlers(
            w_on,
            settings=s_on,
            session_factory=factory,
            scanner=_CleanTestScanner(),
            storage_client=fake_r2,
            approved_dpo_records=_TEST_DPO_REGISTRY,
        )
        c2 = await w_on.claim_batch(limit=1, now=now)
        assert len(c2) == 1 and c2[0].id == job_held.id
        await w_on.execute_claimed_job(c2[0])
        assert (bucket, key_held) in fake_r2.objects

        async with AsyncUnitOfWork(factory) as uow:
            direct_purge = await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                payload={
                    "bucket": bucket,
                    "object_key": key_held,
                    "asset_id": str(aid_held),
                    "reason": "superseded_original",
                },
                now=now,
            )
            created_job_ids.append(direct_purge.id)
            await uow.commit()
        await w_on.process_once(recover_leases=False)
        assert (bucket, key_held) in fake_r2.objects
        async with AsyncUnitOfWork(factory) as uow:
            pj = await WorkerJobRepository(uow.repo_session).get_by_id(direct_purge.id)
            assert pj is not None and pj.status == WorkerJobStatus.FAILED.value
            assert pj.last_error_code == "ASSET_UNDER_LEGAL_OR_RETENTION_HOLD"
    finally:
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM worker_jobs WHERE id = ANY(:jids)"),
                {"jids": created_job_ids},
            )
            await uow.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_m004_2b_r1_stage4_cancellation_with_fail_delete_survives_worker_restart() -> None:
    """Verify M4-2B-LOW-02 in live PG: CancelledError + fail_delete survives worker restart."""
    factory = get_session_factory()
    now = datetime.now(UTC)
    uid = uuid.uuid4()
    aid = uuid.uuid4()
    bucket = get_settings().storage_bucket_private
    raw_jpeg = _jpeg_with_rich_metadata(width=20, height=14, orientation=1)
    orig_key = f"private/farmer_profile_image/2026/12/{aid}/orig"

    fake_r2 = _BarrierPutFakeR2()
    fake_r2.seed_object(bucket=bucket, key=orig_key, data=raw_jpeg)
    fake_r2.pause_first_put = True

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            User(
                id=uid,
                phone_e164=f"+9194{uid.int % 100000000:08d}",
                is_phone_verified=True,
                is_active=True,
            )
        )
        await uow.repo_session.flush()
        uow.repo_session.add(
            StorageObject(
                id=aid,
                owner_user_id=uid,
                bucket_identifier=bucket,
                object_key=orig_key,
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw_jpeg),
                file_size_bytes=len(raw_jpeg),
                sha256_checksum=hashlib.sha256(raw_jpeg).hexdigest(),
                etag=fake_r2.objects[(bucket, orig_key)].etag,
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

    settings = Settings(app_env="test", worker_retry_base_seconds=0.0, worker_retry_max_seconds=1.0)
    w_before = WorkerService(
        settings=settings, session_factory=factory, worker_id=f"pg-c1-{uuid.uuid4().hex[:4]}"
    )
    register_default_worker_handlers(
        w_before,
        settings=settings,
        session_factory=factory,
        scanner=_CleanTestScanner(),
        storage_client=fake_r2,
    )

    cleanup_job_id: uuid.UUID | None = None
    try:
        claimed = await w_before.claim_batch(
            limit=1, now=now, job_types=(WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,)
        )
        assert len(claimed) == 1 and claimed[0].id == scan_job.id

        task = asyncio.create_task(w_before.execute_claimed_job(claimed[0]))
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
            purge_row = await WorkerJobRepository(uow.repo_session).get_active_by_idempotency_key(
                make_purge_job_idempotency_key(bucket, sanitized_key)
            )
            assert purge_row is not None
            assert purge_row.status == WorkerJobStatus.QUEUED.value
            assert purge_row.payload_json["reason"] == "aborted_sanitized_cleanup"
            cleanup_job_id = purge_row.id

        # Simulate worker process restart with fresh WorkerService instance
        w_restarted = WorkerService(
            settings=settings, session_factory=factory, worker_id=f"pg-c2-{uuid.uuid4().hex[:4]}"
        )
        register_default_worker_handlers(
            w_restarted,
            settings=settings,
            session_factory=factory,
            scanner=_CleanTestScanner(),
            storage_client=fake_r2,
        )
        # While delete fails, cleanup job retries cleanly without losing key
        await w_restarted.process_once(recover_leases=False)
        assert (bucket, sanitized_key) in fake_r2.objects

        # Once R2 recovers, restarted worker purges orphaned sanitized object
        fake_r2.fail_delete = False
        await w_restarted.process_once(recover_leases=False)
        assert (bucket, sanitized_key) not in fake_r2.objects
        assert (bucket, orig_key) in fake_r2.objects
    finally:
        fake_r2.put_release.set()
        jids = [scan_job.id] + ([cleanup_job_id] if cleanup_job_id is not None else [])
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM worker_jobs WHERE id = ANY(:jids)"),
                {"jids": jids},
            )
            await uow.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_m004_2b_r3_malformed_and_missing_asset_id_purge_blocked_zero_r2_calls() -> None:
    """Verify R2-AUD-01 in live PG: malformed/missing asset_id fails permanently, 0 R2 deletes."""
    factory = get_session_factory()
    now = datetime.now(UTC)
    uid = uuid.uuid4()
    aid = uuid.uuid4()
    bucket = get_settings().storage_bucket_private
    raw_jpeg = _jpeg_with_rich_metadata(width=18, height=12, orientation=1)
    key_orig = f"private/farmer_profile_image/2026/12/{aid}/orig"
    key_active = f"private/farmer_profile_image/2026/12/{aid}/active-clean"
    key_scratch = f"private/farmer_profile_image/2026/12/{aid}/scratch-clean"

    fake_r2 = FakeR2StorageClient()
    for k in (key_orig, key_active, key_scratch):
        fake_r2.seed_object(bucket=bucket, key=k, data=raw_jpeg)

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            User(
                id=uid,
                phone_e164=f"+9192{uid.int % 100000000:08d}",
                is_phone_verified=True,
                is_active=True,
            )
        )
        await uow.repo_session.flush()
        uow.repo_session.add(
            StorageObject(
                id=aid,
                owner_user_id=uid,
                bucket_identifier=bucket,
                object_key=key_active,
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw_jpeg),
                file_size_bytes=len(raw_jpeg),
                sha256_checksum=hashlib.sha256(raw_jpeg).hexdigest(),
                etag=fake_r2.objects[(bucket, key_active)].etag,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="clean",
                metadata_stripped=True,
                legal_hold=True,
                upload_expires_at=now + timedelta(minutes=10),
            )
        )
        bad_uuid_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            payload={
                "bucket": bucket,
                "object_key": key_orig,
                "asset_id": "not-a-uuid",
                "reason": "admin_override_retention",
            },
            now=now,
        )
        missing_id_bad_reason = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            payload={
                "bucket": bucket,
                "object_key": key_orig,
                "reason": "admin_override_retention",
            },
            now=now,
        )
        missing_id_asset_reason = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            payload={
                "bucket": bucket,
                "object_key": key_orig,
                "reason": "dpdp_consent_withdrawn",
            },
            now=now,
        )
        valid_scratch_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            payload={
                "bucket": bucket,
                "object_key": key_scratch,
                "reason": "cas_lost_unused_sanitized",
            },
            now=now,
        )
        await uow.commit()

    jids = [
        bad_uuid_job.id,
        missing_id_bad_reason.id,
        missing_id_asset_reason.id,
        valid_scratch_job.id,
    ]
    try:
        s_test = Settings(
            app_env="test",
            dpo_retention_policy_approved=True,
            dpo_retention_approval_reference=_TEST_DPO_REF,
            dpo_retention_approved_at=_TEST_DPO_AT,
            dpo_retention_approved_by_role=_TEST_DPO_ROLE,
            dpo_retention_policy_sha256=_TEST_DPO_SHA256,
        )
        worker = WorkerService(
            settings=s_test,
            session_factory=factory,
            worker_id=f"pg-r3-{uuid.uuid4().hex[:4]}",
        )
        register_default_worker_handlers(
            worker,
            settings=s_test,
            session_factory=factory,
            scanner=_CleanTestScanner(),
            storage_client=fake_r2,
            approved_dpo_records=_TEST_DPO_REGISTRY,
        )
        assert await worker.process_once(recover_leases=False) == 4

        assert fake_r2.delete_calls == [{"bucket": bucket, "key": key_scratch}]
        assert (bucket, key_orig) in fake_r2.objects
        assert (bucket, key_active) in fake_r2.objects
        assert (bucket, key_scratch) not in fake_r2.objects

        async with AsyncUnitOfWork(factory) as uow:
            repo = WorkerJobRepository(uow.repo_session)
            r_bad = await repo.get_by_id(bad_uuid_job.id)
            r_miss_unapp = await repo.get_by_id(missing_id_bad_reason.id)
            r_miss_link = await repo.get_by_id(missing_id_asset_reason.id)
            r_scr = await repo.get_by_id(valid_scratch_job.id)
            assert r_bad is not None and r_bad.last_error_code == "INVALID_PURGE_PAYLOAD"
            assert r_miss_unapp is not None and (
                r_miss_unapp.last_error_code == "UNAPPROVED_PURGE_REASON"
            )
            assert r_miss_link is not None and (
                r_miss_link.last_error_code == "INVALID_PURGE_PAYLOAD"
            )
            assert r_scr is not None and r_scr.status == WorkerJobStatus.SUCCEEDED.value
    finally:
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM worker_jobs WHERE id = ANY(:jids)"),
                {"jids": jids},
            )
            await uow.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_m004_2b_r2_legal_hold_expired_retention_and_env_flag_fail_closed() -> None:
    """Verify R1-AUD-01 & R1-AUD-02 in live PG: legal_hold + unverified DPO env flag fail closed."""
    factory = get_session_factory()
    now = datetime.now(UTC)
    uid = uuid.uuid4()
    aid_env = uuid.uuid4()
    aid_hold = uuid.uuid4()
    bucket = get_settings().storage_bucket_private
    raw_jpeg = _jpeg_with_rich_metadata(width=20, height=14, orientation=6)
    key_env = f"private/farmer_profile_image/2026/12/{aid_env}/orig"
    key_hold = f"private/crop_farm_photo/2026/12/{aid_hold}/orig"

    fake_r2 = FakeR2StorageClient()
    fake_r2.seed_object(bucket=bucket, key=key_env, data=raw_jpeg)
    fake_r2.seed_object(bucket=bucket, key=key_hold, data=raw_jpeg)

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            User(
                id=uid,
                phone_e164=f"+9193{uid.int % 100000000:08d}",
                is_phone_verified=True,
                is_active=True,
            )
        )
        await uow.repo_session.flush()
        uow.repo_session.add(
            StorageObject(
                id=aid_env,
                owner_user_id=uid,
                bucket_identifier=bucket,
                object_key=key_env,
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw_jpeg),
                file_size_bytes=len(raw_jpeg),
                sha256_checksum=hashlib.sha256(raw_jpeg).hexdigest(),
                etag=fake_r2.objects[(bucket, key_env)].etag,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="pending",
                upload_expires_at=now + timedelta(minutes=10),
            )
        )
        # Held asset with EXPIRED retention_until (already promoted)
        uow.repo_session.add(
            StorageObject(
                id=aid_hold,
                owner_user_id=uid,
                bucket_identifier=bucket,
                object_key=f"private/crop_farm_photo/2026/12/{aid_hold}/promoted-clean",
                storage_stage="private",
                category="crop_farm_photo",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw_jpeg),
                file_size_bytes=len(raw_jpeg),
                sha256_checksum=hashlib.sha256(raw_jpeg).hexdigest(),
                etag=fake_r2.objects[(bucket, key_hold)].etag,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="clean",
                metadata_stripped=True,
                legal_hold=True,
                retention_until=now - timedelta(days=2),
                upload_expires_at=now + timedelta(minutes=10),
            )
        )
        scan_env = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(aid_env)},
            now=now,
        )
        override_hold = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            payload={
                "bucket": bucket,
                "object_key": key_hold,
                "asset_id": str(aid_hold),
                "reason": "admin_override_retention",
            },
            now=now,
        )
        await uow.commit()

    created_ids = [scan_env.id, override_hold.id]
    try:
        unverified_env = Settings(
            app_env="test",
            dpo_retention_policy_approved=True,
            dpo_retention_approval_reference=_TEST_DPO_REF,
            dpo_retention_approved_at=_TEST_DPO_AT,
            dpo_retention_approved_by_role=_TEST_DPO_ROLE,
            dpo_retention_policy_sha256=_TEST_DPO_SHA256,
        )
        worker = WorkerService(
            settings=unverified_env,
            session_factory=factory,
            worker_id=f"pg-r2-{uuid.uuid4().hex[:4]}",
        )
        register_default_worker_handlers(
            worker,
            settings=unverified_env,
            session_factory=factory,
            scanner=_CleanTestScanner(),
            storage_client=fake_r2,
        )
        await worker.process_once(recover_leases=False)

        assert (bucket, key_env) in fake_r2.objects
        assert (bucket, key_hold) in fake_r2.objects

        async with AsyncUnitOfWork(factory) as uow:
            r_env = await uow.repo_session.get(StorageObject, aid_env)
            assert r_env is not None and r_env.scan_status == "clean" and r_env.metadata_stripped
            assert r_env.object_key != key_env
            p_hold = await WorkerJobRepository(uow.repo_session).get_by_id(override_hold.id)
            assert p_hold is not None and p_hold.status == WorkerJobStatus.FAILED.value
            assert p_hold.last_error_code == "ASSET_UNDER_LEGAL_OR_RETENTION_HOLD"
    finally:
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM worker_jobs WHERE id = ANY(:jids)"),
                {"jids": created_ids},
            )
            await uow.commit()
