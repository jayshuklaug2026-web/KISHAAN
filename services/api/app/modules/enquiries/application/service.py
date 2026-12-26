"""Application service orchestrating property enquiry submission, tracking, and responses."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.core.uow import AsyncUnitOfWork, SqlAlchemyUnitOfWork
from app.modules.enquiries.domain.schemas import (
    EnquiryCreateRequest,
    EnquiryItemResponse,
    EnquiryListResponse,
    EnquiryRespondRequest,
)
from app.modules.enquiries.infrastructure.models import PropertyEnquiry
from app.modules.enquiries.infrastructure.repository import EnquiryRepository
from app.modules.notifications.infrastructure.notification_repository import (
    InAppNotificationRepository,
)
from app.modules.notifications.infrastructure.repository import OutboxRepository
from app.modules.properties.application.listing_helpers import is_listing_publicly_visible
from app.modules.properties.infrastructure.listing_repository import PropertyRepository
from app.modules.properties.infrastructure.models import Property


def _to_enquiry_response(enquiry: PropertyEnquiry, prop: Property) -> EnquiryItemResponse:
    return EnquiryItemResponse(
        id=enquiry.id,
        property_id=enquiry.property_id,
        property_title=prop.title,
        marketplace_type=enquiry.marketplace_type,
        state_code=prop.state_code,
        locality_text=prop.locality_text,
        requester_user_id=enquiry.requester_user_id,
        owner_user_id=enquiry.owner_user_id,
        status=enquiry.status,
        message=enquiry.message,
        proposed_rent_inr=(
            str(enquiry.proposed_rent_inr) if enquiry.proposed_rent_inr is not None else None
        ),
        proposed_duration_months=enquiry.proposed_duration_months,
        owner_response=enquiry.owner_response,
        responded_at=enquiry.responded_at,
        created_at=enquiry.created_at,
        updated_at=enquiry.updated_at,
    )


class EnquiryService:
    """Party-isolated enquiry workflow triggering transactional in-app notifications."""

    def __init__(self, *, uow_factory: Callable[[], SqlAlchemyUnitOfWork] | None = None) -> None:
        self._uow_factory = uow_factory or AsyncUnitOfWork

    async def create_enquiry(
        self,
        *,
        requester_user_id: uuid.UUID,
        payload: EnquiryCreateRequest,
        request_id: str | None = None,
    ) -> EnquiryItemResponse:
        async with self._uow_factory() as uow:
            prop_repo = PropertyRepository(uow.repo_session)
            enq_repo = EnquiryRepository(uow.repo_session)
            notif_repo = InAppNotificationRepository(uow.repo_session)
            outbox_repo = OutboxRepository(uow.repo_session)

            prop = await prop_repo.get_by_id(payload.property_id)
            if prop is None or not is_listing_publicly_visible(prop):
                raise NotFoundError("Published property listing not found.")
            if prop.owner_user_id == requester_user_id:
                raise ConflictError("You cannot submit an enquiry on your own listing.")

            enquiry = await enq_repo.add_enquiry(
                PropertyEnquiry(
                    id=uuid.uuid4(),
                    property_id=prop.id,
                    marketplace_type=prop.marketplace_type,
                    requester_user_id=requester_user_id,
                    owner_user_id=prop.owner_user_id,
                    status="submitted",
                    message=payload.message,
                    proposed_rent_inr=payload.proposed_rent_inr,
                    proposed_duration_months=payload.proposed_duration_months,
                )
            )
            await notif_repo.create_notification(
                user_id=prop.owner_user_id,
                notification_type="enquiry_received",
                title=f"New enquiry for {prop.title[:100]}",
                body=(
                    "A prospective lessee sent an initial leasing enquiry. "
                    "Review it in Dashboard."
                ),
                entity_type="property_enquiry",
                entity_id=str(enquiry.id),
            )
            await outbox_repo.add_event(
                aggregate_type="property_enquiry",
                aggregate_id=str(enquiry.id),
                event_type="EnquirySubmitted",
                payload={
                    "enquiry_id": str(enquiry.id),
                    "property_id": str(prop.id),
                    "marketplace_type": prop.marketplace_type,
                },
                status="pending",
                request_id=request_id,
            )
            await uow.commit()
            return _to_enquiry_response(enquiry, prop)

    async def list_sent(
        self, *, requester_user_id: uuid.UUID, limit: int = 50, offset: int = 0
    ) -> EnquiryListResponse:
        async with self._uow_factory() as uow:
            rows, total = await EnquiryRepository(uow.repo_session).list_for_requester(
                requester_user_id=requester_user_id, limit=limit, offset=offset
            )
            return EnquiryListResponse(
                items=[_to_enquiry_response(e, p) for e, p in rows],
                total=total,
                limit=limit,
                offset=offset,
            )

    async def list_received(
        self, *, owner_user_id: uuid.UUID, limit: int = 50, offset: int = 0
    ) -> EnquiryListResponse:
        async with self._uow_factory() as uow:
            rows, total = await EnquiryRepository(uow.repo_session).list_for_owner(
                owner_user_id=owner_user_id, limit=limit, offset=offset
            )
            return EnquiryListResponse(
                items=[_to_enquiry_response(e, p) for e, p in rows],
                total=total,
                limit=limit,
                offset=offset,
            )

    async def respond_to_enquiry(
        self,
        *,
        enquiry_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        payload: EnquiryRespondRequest,
        request_id: str | None = None,
    ) -> EnquiryItemResponse:
        now = datetime.now(UTC)
        async with self._uow_factory() as uow:
            enq_repo = EnquiryRepository(uow.repo_session)
            notif_repo = InAppNotificationRepository(uow.repo_session)
            outbox_repo = OutboxRepository(uow.repo_session)

            pair = await enq_repo.get_by_id_with_property(enquiry_id, for_update=True)
            if pair is None:
                raise NotFoundError("Enquiry not found.")
            enquiry, prop = pair
            if enquiry.owner_user_id != actor_user_id:
                raise ForbiddenError("Only the listing owner may respond to this enquiry.")
            if enquiry.status == "withdrawn":
                raise ConflictError("Cannot respond to an enquiry withdrawn by the requester.")

            enquiry.status = payload.status
            enquiry.owner_response = payload.owner_response
            enquiry.responded_at = now
            enquiry.updated_at = now
            await notif_repo.create_notification(
                user_id=enquiry.requester_user_id,
                notification_type="enquiry_updated",
                title=f"Enquiry update: {prop.title[:100]}",
                body=f"Landowner updated your enquiry status to '{payload.status}'.",
                entity_type="property_enquiry",
                entity_id=str(enquiry.id),
            )
            await outbox_repo.add_event(
                aggregate_type="property_enquiry",
                aggregate_id=str(enquiry.id),
                event_type="EnquiryResponded",
                payload={"enquiry_id": str(enquiry.id), "status": payload.status},
                status="pending",
                request_id=request_id,
            )
            await uow.flush()
            result = _to_enquiry_response(enquiry, prop)
            await uow.commit()
            return result

    async def withdraw_enquiry(
        self,
        *,
        enquiry_id: uuid.UUID,
        actor_user_id: uuid.UUID,
    ) -> EnquiryItemResponse:
        async with self._uow_factory() as uow:
            enq_repo = EnquiryRepository(uow.repo_session)
            pair = await enq_repo.get_by_id_with_property(enquiry_id, for_update=True)
            if pair is None:
                raise NotFoundError("Enquiry not found.")
            enquiry, prop = pair
            if enquiry.requester_user_id != actor_user_id:
                raise ForbiddenError("Only the enquiry sender may withdraw this enquiry.")
            enquiry.status = "withdrawn"
            enquiry.updated_at = datetime.now(UTC)
            await uow.flush()
            result = _to_enquiry_response(enquiry, prop)
            await uow.commit()
            return result


_enquiry_service = EnquiryService()


def get_enquiry_service_dep() -> EnquiryService:
    return _enquiry_service
