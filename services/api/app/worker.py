"""Background worker entrypoint for durable PostgreSQL job processing (`kishaan-worker`)."""

import asyncio
import contextlib
import signal

from app.core.config import Settings, get_settings
from app.core.database import check_database_health, dispose_engine, get_session_factory
from app.core.logging import configure_logging, get_logger
from app.modules.storage.infrastructure.clamav_scanner import build_malware_scanner
from app.modules.worker.application.handlers import register_default_worker_handlers
from app.modules.worker.application.service import WorkerService


def build_worker_service(settings: Settings) -> WorkerService:
    """Construct the M004 WorkerService bound to PostgreSQL AsyncUnitOfWork and handlers."""
    session_factory = get_session_factory()
    scanner = build_malware_scanner(settings)
    service = WorkerService(
        settings=settings,
        session_factory=session_factory,
        scanner=scanner,
    )
    register_default_worker_handlers(
        service,
        settings=settings,
        session_factory=session_factory,
        scanner=scanner,
    )
    return service


async def run_worker(*, stop_event: asyncio.Event | None = None) -> None:
    """Run the KISHAAN async background worker loop until shutdown signal."""
    settings = get_settings()
    configure_logging(settings.log_level)
    logger = get_logger("kishaan.worker")
    effective_stop = stop_event if stop_event is not None else asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        # Windows ProactorEventLoop does not support add_signal_handler
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, effective_stop.set)

    db_ok, db_detail = await check_database_health()
    logger.info("worker_started", app_env=settings.app_env, database_ok=db_ok, detail=db_detail)
    if not db_ok:
        raise RuntimeError(
            f"Worker startup aborted: database readiness check failed ({db_detail})."
        )

    service = build_worker_service(settings)
    try:
        await service.run_loop(effective_stop)
    finally:
        await dispose_engine()
        logger.info("worker_stopped", worker_id=service.worker_id)


def main() -> None:
    """CLI entrypoint for Render background worker."""
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
