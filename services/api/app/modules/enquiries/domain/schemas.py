"""Pydantic v2 schemas for Property Enquiries."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ENQUIRY_LEGAL_DISCLAIMER = (
    "An enquiry initiates communication only and does not constitute a legally executed "
    "lease agreement. Formal lease execution requires separate legal review."
)

EnquiryStatus = Literal[
    "submitted",
    "viewed",
    "responded",
    "shortlisted",
    "declined",
    "withdrawn",
]


class EnquiryCreateRequest(BaseModel):
    """Submit an initial leasing enquiry on a published property."""

    model_config = ConfigDict(extra="forbid")

    property_id: uuid.UUID
    message: str = Field(min_length=10, max_length=2000)
    proposed_rent_inr: Decimal | None = Field(default=None, ge=Decimal("0"))
    proposed_duration_months: int | None = Field(default=None, ge=1, le=360)

    @field_validator("message")
    @classmethod
    def clean_message(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("Enquiry message must be at least 10 characters.")
        return cleaned


class EnquiryRespondRequest(BaseModel):
    """Owner response and status transition for a received enquiry."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["viewed", "responded", "shortlisted", "declined"]
    owner_response: str = Field(min_length=2, max_length=2000)

    @field_validator("owner_response")
    @classmethod
    def clean_response(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Owner response must not be blank.")
        return cleaned


class EnquiryItemResponse(BaseModel):
    """Enquiry representation shared safely between requester and listing owner."""

    id: uuid.UUID
    property_id: uuid.UUID
    property_title: str
    marketplace_type: Literal["agricultural", "commercial"]
    state_code: str
    locality_text: str
    requester_user_id: uuid.UUID
    owner_user_id: uuid.UUID
    status: EnquiryStatus
    message: str
    proposed_rent_inr: str | None = None
    proposed_duration_months: int | None = None
    owner_response: str | None = None
    responded_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    legal_disclaimer: str = ENQUIRY_LEGAL_DISCLAIMER


class EnquiryListResponse(BaseModel):
    """Paginated sent or received enquiries list."""

    items: list[EnquiryItemResponse]
    total: int
    limit: int
    offset: int
    legal_disclaimer: str = ENQUIRY_LEGAL_DISCLAIMER
