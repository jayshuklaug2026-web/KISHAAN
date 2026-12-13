"""FastAPI entrypoint for the isolated KISHAAN AI/ML & NLP service."""

import secrets

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel

from app.config import get_ml_settings
from app.models import PLANNED_AI_MODULES
from app.pipelines import InferenceResponse


def verify_internal_token(
    x_internal_service_token: str | None = Header(default=None),
) -> None:
    """Require valid shared internal service token from kishaan-api / kishaan-worker."""
    expected = get_ml_settings().ml_internal_token
    if not x_internal_service_token or not secrets.compare_digest(
        x_internal_service_token, expected
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing internal service token.",
        )


class HealthResponse(BaseModel):
    """Health check response payload."""

    status: str
    service: str
    version: str


def create_ml_app() -> FastAPI:
    """Create the isolated KISHAAN ML inference FastAPI application."""
    settings = get_ml_settings()
    app = FastAPI(
        title="KISHAAN AI/ML Service",
        version=settings.service_version,
        docs_url="/docs" if settings.app_env != "production" else None,
        redoc_url=None,
    )

    @app.get("/health/live", response_model=HealthResponse, tags=["Health"])
    async def liveness() -> HealthResponse:
        return HealthResponse(
            status="ok",
            service=settings.service_name,
            version=settings.service_version,
        )

    @app.get("/health/ready", response_model=HealthResponse, tags=["Health"])
    async def readiness() -> HealthResponse:
        return HealthResponse(
            status="ready",
            service=settings.service_name,
            version=settings.service_version,
        )

    @app.get(
        "/internal/v1/models",
        dependencies=[Depends(verify_internal_token)],
        tags=["Registry"],
    )
    async def list_planned_models() -> dict[str, dict[str, str]]:
        return PLANNED_AI_MODULES

    @app.post(
        "/internal/v1/infer/{module_name}",
        response_model=InferenceResponse,
        dependencies=[Depends(verify_internal_token)],
        tags=["Inference"],
    )
    async def infer_stub(module_name: str) -> InferenceResponse:
        """Enforce No-Fake-AI policy until real trained artifacts/datasets exist."""
        meta = PLANNED_AI_MODULES.get(module_name)
        if meta is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unknown AI module '{module_name}'.",
            )
        return InferenceResponse(
            module_name=module_name,
            model_version=meta["version"],
            status="model_not_trained",
            confidence_score=None,
            missing_inputs=["trained_model_artifact"],
            message=(
                f"Module '{module_name}' is registered in the isolated ML service, "
                "but no trained model artifact is deployed yet. Returning explicit "
                "non-fabricated status."
            ),
        )

    return app


app = create_ml_app()
