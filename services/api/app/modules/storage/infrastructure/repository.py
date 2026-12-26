"""Commit-free SQLAlchemy repositories for storage_objects and storage_access_logs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import and_, desc, func, or_, select, text, update
from sqlalchemy.engine import CursorResult

from app.core.uow import BaseRepository
from app.modules.storage.infrastructure.models import StorageAccessLog, StorageObject


class StorageRepository(BaseRepository):
    """Repository for StorageObject persistence, advisory quota locks, and fenced CAS."""

    async def acquire_user_quota_lock(self, owner_user_id: uuid.UUID) -> None:
        """Acquire per-user transaction-scoped advisory lock serializing quota & idempotency."""
        if self.session.dialect_name == "postgresql":
            await self.session.execute(
                text(
                    "SELECT pg_advisory_xact_lock("
                    "hashtextextended('storage_quota:' || :uid, 0))"
                ),
                {"uid": str(owner_user_id)},
            )

    async def add_object(self, obj: StorageObject) -> StorageObject:
        self.session.add(obj)
        await self.session.flush()
        return obj

    async def get_by_id(self, asset_id: uuid.UUID) -> StorageObject | None:
        return await self.session.scalar(
            select(StorageObject).where(StorageObject.id == asset_id)
        )

    async def get_by_id_for_update(self, asset_id: uuid.UUID) -> StorageObject | None:
        stmt = (
            select(StorageObject)
            .where(StorageObject.id == asset_id)
            .with_for_update()
        )
        return await self.session.scalar(stmt)

    async def get_by_idempotency_key(
        self,
        *,
        owner_user_id: uuid.UUID,
        idempotency_key_hash: str,
        for_update: bool = False,
    ) -> StorageObject | None:
        stmt = select(StorageObject).where(
            StorageObject.owner_user_id == owner_user_id,
            StorageObject.idempotency_key_hash == idempotency_key_hash,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return await self.session.scalar(stmt)

    async def get_active_quota_usage(
        self, *, owner_user_id: uuid.UUID, now: datetime
    ) -> tuple[int, int]:
        """Return (active_count, active_bytes) excluding expired/failed/deleted rows."""
        active_filter = and_(
            StorageObject.owner_user_id == owner_user_id,
            StorageObject.deleted_at.is_(None),
            or_(
                StorageObject.upload_status.in_(("verified", "verifying")),
                and_(
                    StorageObject.upload_status == "initiated",
                    StorageObject.upload_expires_at > now,
                ),
            ),
        )
        stmt = select(
            func.count(StorageObject.id),
            func.coalesce(
                func.sum(
                    func.coalesce(
                        StorageObject.file_size_bytes, StorageObject.declared_size_bytes
                    )
                ),
                0,
            ),
        ).where(active_filter)
        row = (await self.session.execute(stmt)).one()
        return int(row[0] or 0), int(row[1] or 0)

    async def list_for_owner(
        self,
        *,
        owner_user_id: uuid.UUID,
        category: str | None = None,
        upload_status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[StorageObject], int]:
        filters = [
            StorageObject.owner_user_id == owner_user_id,
            StorageObject.deleted_at.is_(None),
            StorageObject.owner_access_revoked.is_(False),
        ]
        if category is not None:
            filters.append(StorageObject.category == category)
        if upload_status is not None:
            filters.append(StorageObject.upload_status == upload_status)

        total_stmt = select(func.count(StorageObject.id)).where(*filters)
        total = int((await self.session.execute(total_stmt)).scalar_one() or 0)

        items_stmt = (
            select(StorageObject)
            .where(*filters)
            .order_by(desc(StorageObject.created_at), desc(StorageObject.id))
            .limit(limit)
            .offset(offset)
        )
        items = list((await self.session.scalars(items_stmt)).all())
        return items, total

    async def lock_all_for_owner_ordered(
        self, owner_user_id: uuid.UUID
    ) -> list[StorageObject]:
        """Acquire deterministic ORDER BY id ASC row locks across all user assets (DPDP)."""
        stmt = (
            select(StorageObject)
            .where(StorageObject.owner_user_id == owner_user_id)
            .order_by(StorageObject.id.asc())
            .with_for_update()
        )
        return list((await self.session.scalars(stmt)).all())

    async def cas_mark_verified(
        self,
        *,
        asset_id: uuid.UUID,
        lease_token: uuid.UUID,
        dest_key: str,
        detected_content_type: str,
        file_size_bytes: int,
        etag: str,
        sha256_checksum: str | None,
        now: datetime,
        scan_status: str = "pending",
    ) -> bool:
        """Fenced CAS transition verifying -> verified; returns True iff exactly 1 row updated."""
        stmt = (
            update(StorageObject)
            .where(
                StorageObject.id == asset_id,
                StorageObject.upload_status == "verifying",
                StorageObject.verifying_lease_token == lease_token,
                StorageObject.deleted_at.is_(None),
                StorageObject.owner_access_revoked.is_(False),
            )
            .values(
                object_key=dest_key,
                storage_stage="private",
                detected_content_type=detected_content_type,
                file_size_bytes=file_size_bytes,
                etag=etag,
                sha256_checksum=sha256_checksum,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status=scan_status,
                verifying_lease_token=None,
                verifying_until=None,
                uploaded_at=now,
                verified_at=now,
                updated_at=now,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def attach_scan_job_id(
        self, *, asset_id: uuid.UUID, scan_job_id: uuid.UUID
    ) -> None:
        """Bind queued scan job ID to a newly verified storage asset inside caller's UoW."""
        stmt = (
            update(StorageObject)
            .where(StorageObject.id == asset_id)
            .values(last_scan_job_id=scan_job_id)
        )
        await self.session.execute(stmt)

    async def has_active_object_reference(self, *, bucket: str, object_key: str) -> bool:
        """Return True if an active non-deleted/non-failed/non-expired row owns object_key."""
        stmt = (
            select(StorageObject.id)
            .where(
                StorageObject.bucket_identifier == bucket,
                StorageObject.object_key == object_key,
                StorageObject.deleted_at.is_(None),
                StorageObject.upload_status.notin_(("deleted", "failed", "expired")),
            )
            .limit(1)
        )
        return (await self.session.scalar(stmt)) is not None

    async def cas_mark_scan_clean(
        self,
        *,
        asset_id: uuid.UUID,
        scan_engine: str,
        scan_job_id: uuid.UUID,
        now: datetime,
        expected_etag: str | None = None,
    ) -> bool:
        """Fenced CAS setting scan_status='clean' for active verified non-image documents."""
        filters = [
            StorageObject.id == asset_id,
            StorageObject.upload_status == "verified",
            StorageObject.verification_status != "quarantined",
            StorageObject.deleted_at.is_(None),
            StorageObject.owner_access_revoked.is_(False),
            StorageObject.scan_status.in_(("pending", "not_scanned")),
        ]
        if expected_etag is not None:
            filters.append(StorageObject.etag == expected_etag)
        stmt = (
            update(StorageObject)
            .where(*filters)
            .values(
                scan_status="clean",
                scan_completed_at=now,
                scan_engine=scan_engine[:64],
                last_scan_job_id=scan_job_id,
                updated_at=now,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def cas_mark_image_clean_and_sanitized(
        self,
        *,
        asset_id: uuid.UUID,
        sanitized_key: str,
        file_size_bytes: int,
        sha256_checksum: str,
        etag: str,
        expected_etag: str | None,
        scan_engine: str,
        scan_job_id: uuid.UUID,
        now: datetime,
    ) -> bool:
        """Fenced CAS promoting clean, metadata-stripped image to distinct private key."""
        etag_filter = (
            StorageObject.etag == expected_etag
            if expected_etag is not None
            else StorageObject.etag.is_(None)
        )
        stmt = (
            update(StorageObject)
            .where(
                StorageObject.id == asset_id,
                StorageObject.upload_status == "verified",
                StorageObject.verification_status != "quarantined",
                StorageObject.deleted_at.is_(None),
                StorageObject.owner_access_revoked.is_(False),
                StorageObject.scan_status.in_(("pending", "not_scanned")),
                etag_filter,
            )
            .values(
                object_key=sanitized_key,
                file_size_bytes=file_size_bytes,
                sha256_checksum=sha256_checksum,
                etag=etag,
                scan_status="clean",
                metadata_stripped=True,
                scan_completed_at=now,
                scan_engine=scan_engine[:64],
                last_scan_job_id=scan_job_id,
                updated_at=now,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def cas_mark_scan_infected(
        self,
        *,
        asset_id: uuid.UUID,
        scan_engine: str,
        scan_job_id: uuid.UUID,
        now: datetime,
    ) -> bool:
        """Fenced CAS quarantining an infected asset immediately."""
        stmt = (
            update(StorageObject)
            .where(
                StorageObject.id == asset_id,
                StorageObject.upload_status == "verified",
                StorageObject.deleted_at.is_(None),
            )
            .values(
                scan_status="infected",
                verification_status="quarantined",
                metadata_stripped=False,
                scan_completed_at=now,
                scan_engine=scan_engine[:64],
                last_scan_job_id=scan_job_id,
                updated_at=now,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def cas_mark_scan_failed(
        self,
        *,
        asset_id: uuid.UUID,
        scan_engine: str,
        scan_job_id: uuid.UUID,
        now: datetime,
    ) -> bool:
        """Fenced CAS marking exhausted/unsupported scan fail-closed as 'failed'."""
        stmt = (
            update(StorageObject)
            .where(
                StorageObject.id == asset_id,
                StorageObject.upload_status == "verified",
                StorageObject.deleted_at.is_(None),
                StorageObject.scan_status != "clean",
            )
            .values(
                scan_status="failed",
                metadata_stripped=False,
                scan_completed_at=now,
                scan_engine=scan_engine[:64],
                last_scan_job_id=scan_job_id,
                updated_at=now,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def cas_reset_failed_scan_to_pending(
        self,
        *,
        asset_id: uuid.UUID,
        now: datetime,
    ) -> bool:
        """Fenced CAS resetting fail-closed scan_status='failed' to 'pending' on admin retry."""
        stmt = (
            update(StorageObject)
            .where(
                StorageObject.id == asset_id,
                StorageObject.upload_status == "verified",
                StorageObject.verification_status != "quarantined",
                StorageObject.deleted_at.is_(None),
                StorageObject.owner_access_revoked.is_(False),
                StorageObject.scan_status == "failed",
            )
            .values(
                scan_status="pending",
                updated_at=now,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def cas_mark_failed(
        self,
        *,
        asset_id: uuid.UUID,
        lease_token: uuid.UUID,
        now: datetime,
        r2_purge_pending: bool = True,
    ) -> bool:
        """Fenced CAS transition verifying -> failed (signature_rejected)."""
        stmt = (
            update(StorageObject)
            .where(
                StorageObject.id == asset_id,
                StorageObject.upload_status == "verifying",
                StorageObject.verifying_lease_token == lease_token,
                StorageObject.deleted_at.is_(None),
                StorageObject.owner_access_revoked.is_(False),
            )
            .values(
                upload_status="failed",
                verification_status="signature_rejected",
                verifying_lease_token=None,
                verifying_until=None,
                r2_purge_pending=r2_purge_pending,
                updated_at=now,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def cas_reset_lease(
        self,
        *,
        asset_id: uuid.UUID,
        lease_token: uuid.UUID,
        next_status: str,
        now: datetime,
    ) -> bool:
        """Fenced CAS resetting an interrupted verifying lease to initiated or expired."""
        stmt = (
            update(StorageObject)
            .where(
                StorageObject.id == asset_id,
                StorageObject.upload_status == "verifying",
                StorageObject.verifying_lease_token == lease_token,
                StorageObject.deleted_at.is_(None),
                StorageObject.owner_access_revoked.is_(False),
            )
            .values(
                upload_status=next_status,
                verifying_lease_token=None,
                verifying_until=None,
                r2_purge_pending=(next_status == "expired"),
                updated_at=now,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def list_stale_candidate_ids(self, *, now: datetime, limit: int = 100) -> list[uuid.UUID]:
        """Return candidate asset IDs that are expired initiated or stale verifying leases."""
        stmt = (
            select(StorageObject.id)
            .where(
                or_(
                    and_(
                        StorageObject.upload_status == "initiated",
                        StorageObject.upload_expires_at <= now,
                    ),
                    and_(
                        StorageObject.upload_status == "verifying",
                        StorageObject.verifying_until <= now,
                    ),
                )
            )
            .order_by(StorageObject.upload_expires_at.asc())
            .limit(limit)
        )
        return list((await self.session.scalars(stmt)).all())

    async def list_purge_pending_ids(self, *, limit: int = 100) -> list[uuid.UUID]:
        """Return candidate asset IDs awaiting best-effort R2 DeleteObject retry."""
        stmt = (
            select(StorageObject.id)
            .where(StorageObject.r2_purge_pending.is_(True))
            .order_by(StorageObject.updated_at.asc())
            .limit(limit)
        )
        return list((await self.session.scalars(stmt)).all())


class StorageAccessLogRepository(BaseRepository):
    """Commit-free repository appending storage security/audit trail rows."""

    async def record(
        self,
        *,
        asset_id: uuid.UUID,
        actor_user_id: uuid.UUID | None,
        action: str,
        outcome: str,
        ip_hash: str | None = None,
        request_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> StorageAccessLog:
        row = StorageAccessLog(
            id=uuid.uuid4(),
            asset_id=asset_id,
            actor_user_id=actor_user_id,
            action=action,
            outcome=outcome,
            ip_hash=ip_hash,
            request_id=request_id,
            detail_json=detail or {},
        )
        self.session.add(row)
        await self.session.flush()
        return row
