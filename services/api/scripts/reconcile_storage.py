"""Bounded idempotent CLI reconciliation sweep for expired sessions and R2 purges."""

from __future__ import annotations

import argparse
import asyncio

from app.modules.storage.application.service import build_storage_service


async def _run(batch_limit: int) -> int:
    summary = await build_storage_service().reconcile_storage(batch_limit=batch_limit)
    print(
        f"reconcile_storage: expired={summary.expired_count} "
        f"purge_retried={summary.purge_retried} "
        f"purge_succeeded={summary.purge_succeeded} "
        f"purge_failed={summary.purge_failed}"
    )
    return 1 if summary.purge_failed > 0 else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Reconcile stale KISHAAN storage sessions.")
    parser.add_argument("--batch-limit", type=int, default=100)
    args = parser.parse_args()
    return asyncio.run(_run(args.batch_limit))


if __name__ == "__main__":
    raise SystemExit(main())
