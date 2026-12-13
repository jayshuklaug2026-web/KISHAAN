"""Background worker entrypoint for async jobs (OCR, malware scan, notifications, reports)."""

import asyncio
import contextlib
import signal

from app.core.config import get_settings
from app.core.database import check_database_health, dispose_engine
from app.core.logging import configure_logging, get_logger


async def run_worker() -> None:
    """Run the KISHAAN async background worker loop until shutdown signal."""
    settings = get_settings()
    configure_logging(settings.log_level)
    logger = get_logger("kishaan.worker")
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        # Windows ProactorEventLoop does not support add_signal_handler
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    db_ok, db_detail = await check_database_health()
    logger.info("worker_started", app_env=settings.app_env, database_ok=db_ok, detail=db_detail)

    try:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=30.0)
            except TimeoutError:
                logger.debug("worker_heartbeat")
    finally:
        await dispose_engine()
        logger.info("worker_stopped")


def main() -> None:
    """CLI entrypoint for Render background worker."""
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
