"""Inference contracts enforcing KISHAAN's Anti-Fabrication / No-Fake-AI policy."""

from typing import Literal

from pydantic import BaseModel, Field

InferenceStatus = Literal["completed", "insufficient_data", "model_not_trained"]


class InferenceResponse(BaseModel):
    """Standardized response envelope for all 10 KISHAAN intelligence modules."""

    module_name: str
    model_version: str
    status: InferenceStatus
    confidence_score: float | None = Field(default=None, ge=0.0, le=1.0)
    missing_inputs: list[str] = Field(default_factory=list)
    message: str
    disclaimer: str = (
        "Advisory intelligence only. Verify soil, zoning, and legal records independently."
    )
