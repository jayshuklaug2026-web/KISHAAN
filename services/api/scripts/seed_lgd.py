"""CLI entrypoint for idempotent official LGD dataset ingestion & reconciliation."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from app.core.database import dispose_engine
from app.core.uow import AsyncUnitOfWork
from app.modules.properties.application.lgd_seeder import (
    ConflictMode,
    LgdImportReport,
    LgdSeederService,
    load_lgd_dataset_from_files,
)
from app.modules.properties.infrastructure.geo_repository import GeoRepository


async def _run_cli(args: argparse.Namespace) -> LgdImportReport:
    payload = load_lgd_dataset_from_files(
        source_reference=args.source,
        districts_path=Path(args.districts) if args.districts else None,
        subdistricts_path=Path(args.subdistricts) if args.subdistricts else None,
        villages_path=Path(args.villages) if args.villages else None,
    )
    conflict_mode: ConflictMode = args.conflict_mode

    try:
        async with AsyncUnitOfWork() as uow:
            seeder = LgdSeederService(uow)
            report = await seeder.seed(
                payload,
                conflict_mode=conflict_mode,
                dry_run=bool(args.dry_run),
            )

        async with AsyncUnitOfWork() as count_uow:
            repo = GeoRepository(count_uow.repo_session)
            report.database_counts_after = await repo.count_hierarchy()
    finally:
        await dispose_engine()

    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Idempotently seed official LGD districts, subdistricts, and villages."
    )
    parser.add_argument(
        "--source",
        required=True,
        help="Mandatory official LGD source attribution.",
    )
    parser.add_argument("--districts", help="Path to official LGD districts CSV or JSON file.")
    parser.add_argument(
        "--subdistricts", help="Path to official LGD subdistricts CSV or JSON file."
    )
    parser.add_argument("--villages", help="Path to official LGD villages CSV or JSON file.")
    parser.add_argument(
        "--conflict-mode",
        choices=("strict", "reconcile"),
        default="strict",
        help=(
            "strict rolls back entire batch on conflicts; "
            "reconcile isolates conflicts via savepoints."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and compute reconciliation report, then roll back transaction.",
    )
    parser.add_argument(
        "--report-out",
        help="Optional output path to write JSON import and reconciliation summary.",
    )
    args = parser.parse_args()
    if not (args.districts or args.subdistricts or args.villages):
        parser.error("Provide at least one of --districts, --subdistricts, or --villages.")
    try:
        report = asyncio.run(_run_cli(args))
    except Exception as exc:
        print(json.dumps({"status": "error", "error": type(exc).__name__, "detail": str(exc)}))
        return 1

    rendered = report.model_dump_json(indent=2)
    print(rendered)
    if args.report_out:
        out_path = Path(args.report_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered + "\n", encoding="utf-8")

    if report.status == "rolled_back_on_conflicts":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
