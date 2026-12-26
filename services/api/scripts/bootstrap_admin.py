"""CLI-only advisory-locked bootstrap and audited administrator grant utility."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import ConflictError, DomainValidationError
from app.core.logging import configure_logging, get_logger
from app.core.security import (
    hash_password,
    normalize_email,
    validate_password_strength,
)
from app.core.uow import AsyncUnitOfWork
from app.modules.admin.domain.schemas import (
    assert_no_raw_pii_in_mapping,
    assert_no_raw_pii_in_text,
)
from app.modules.admin.infrastructure.repository import AdminAuditRepository
from app.modules.auth.domain.security_helpers import validate_india_mobile_e164
from app.modules.notifications.infrastructure.repository import OutboxRepository
from app.modules.users.infrastructure.models import User, UserProfile
from app.modules.users.infrastructure.repository import UserRepository

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BootstrapOptions:
    """Validated inputs for CLI admin bootstrap execution."""

    force_grant: bool = False
    mode: str = "create-new"  # create-new | promote-existing
    email: str | None = None
    phone_e164: str | None = None
    password: str | None = None
    full_name: str = "Platform Administrator"
    target_user_id: uuid.UUID | None = None
    actor_user_id: uuid.UUID | None = None
    reason: str = "initial_system_bootstrap"


def _resolve_secret_inputs(options: BootstrapOptions, *, prompt_missing: bool) -> BootstrapOptions:
    """Resolve bootstrap admin credentials from env vars (or interactive getpass only)."""
    env_email = os.getenv("KISHAAN_BOOTSTRAP_ADMIN_EMAIL") or options.email
    env_phone = os.getenv("KISHAAN_BOOTSTRAP_ADMIN_PHONE") or options.phone_e164
    env_password = os.getenv("KISHAAN_BOOTSTRAP_ADMIN_PASSWORD") or options.password
    env_name = os.getenv("KISHAAN_BOOTSTRAP_ADMIN_NAME") or options.full_name

    if prompt_missing and not env_password and options.mode == "create-new":
        env_password = getpass.getpass("Bootstrap admin password (12-128 chars): ")

    return BootstrapOptions(
        force_grant=options.force_grant,
        mode=options.mode,
        email=env_email,
        phone_e164=env_phone,
        password=env_password,
        full_name=env_name,
        target_user_id=options.target_user_id,
        actor_user_id=options.actor_user_id,
        reason=options.reason,
    )


async def run_bootstrap(options: BootstrapOptions) -> int:
    """Execute advisory-locked admin bootstrap or audited grant; returns CLI exit code."""
    if options.mode not in {"create-new", "promote-existing"}:
        print(f"Unsupported mode: {options.mode}", file=sys.stderr)
        return 2

    if options.mode == "promote-existing" and not options.force_grant:
        print("--mode promote-existing requires --force-grant.", file=sys.stderr)
        return 2

    try:
        clean_reason = assert_no_raw_pii_in_text(options.reason)
    except DomainValidationError as exc:
        print(f"Invalid audit reason: {exc.detail}", file=sys.stderr)
        return 2

    now = datetime.now(UTC)

    try:
        async with AsyncUnitOfWork() as uow:
            user_repo = UserRepository(uow.repo_session)
            audit_repo = AdminAuditRepository(uow.repo_session)
            outbox_repo = OutboxRepository(uow.repo_session)

            await user_repo.acquire_bootstrap_lock()
            active_admin_exists = await user_repo.has_active_admin()

            if active_admin_exists and not options.force_grant:
                logger.info("bootstrap_admin_skipped_existing_admin")
                print(
                    "Active administrator already exists; exiting cleanly without changes. "
                    "Use --force-grant with explicit --reason and --actor-user-id if authorized.",
                    file=sys.stderr,
                )
                return 2

            if options.mode == "promote-existing":
                if options.target_user_id is None or options.actor_user_id is None:
                    print(
                        "promote-existing requires both --target-user-id and "
                        "--actor-user-id UUIDs.",
                        file=sys.stderr,
                    )
                    return 2

                actor = await user_repo.get_by_id_with_roles(options.actor_user_id)
                actor_roles = {r.role_code for r in actor.roles} if actor else set()
                if (
                    actor is None
                    or not actor.is_active
                    or actor.anonymized_at is not None
                    or "admin" not in actor_roles
                ):
                    print(
                        "Authorizing actor_user_id must be an active administrator.",
                        file=sys.stderr,
                    )
                    return 2

                target = await user_repo.get_by_id_with_roles(options.target_user_id)
                if target is None or not target.is_active or target.anonymized_at is not None:
                    print(
                        "Target user must exist, be active, and not be anonymized.",
                        file=sys.stderr,
                    )
                    return 2

                before_roles = sorted(r.role_code for r in target.roles)
                if "admin" in before_roles:
                    print("Target user already holds active admin role.", file=sys.stderr)
                    return 2

                await user_repo.assign_role(
                    user_id=target.id,
                    role_code="admin",
                    assigned_by=actor.id,
                    assigned_reason=clean_reason,
                )
                after_roles = sorted([*before_roles, "admin"])
                await audit_repo.append_record(
                    actor_user_id=actor.id,
                    action="bootstrap_force_promote_admin",
                    target_entity="user",
                    target_id=str(target.id),
                    reason=clean_reason,
                    before_state=assert_no_raw_pii_in_mapping(
                        {"user_id": str(target.id), "roles": before_roles}
                    ),
                    after_state=assert_no_raw_pii_in_mapping(
                        {"user_id": str(target.id), "roles": after_roles}
                    ),
                )
                await outbox_repo.add_event(
                    aggregate_type="user",
                    aggregate_id=str(target.id),
                    event_type="AdminRolePromoted",
                    payload={
                        "user_id": str(target.id),
                        "actor_user_id": str(actor.id),
                        "promoted_at": now.isoformat(),
                    },
                    status="pending",
                )
                await uow.commit()
                print(f"Promoted user {target.id} to admin cleanly.")
                return 0

            # create-new path (initial bootstrap OR --force-grant --mode create-new)
            if active_admin_exists and options.actor_user_id is None:
                print(
                    "--force-grant --mode create-new requires --actor-user-id when an active "
                    "administrator already exists.",
                    file=sys.stderr,
                )
                return 2

            actor_id: uuid.UUID | None = None
            if options.actor_user_id is not None:
                actor = await user_repo.get_by_id_with_roles(options.actor_user_id)
                actor_roles = {r.role_code for r in actor.roles} if actor else set()
                if (
                    actor is None
                    or not actor.is_active
                    or actor.anonymized_at is not None
                    or "admin" not in actor_roles
                ):
                    print("Provided --actor-user-id must be an active admin.", file=sys.stderr)
                    return 2
                actor_id = actor.id

            if not options.email and not options.phone_e164:
                print(
                    "Set KISHAAN_BOOTSTRAP_ADMIN_EMAIL and/or KISHAAN_BOOTSTRAP_ADMIN_PHONE.",
                    file=sys.stderr,
                )
                return 2
            if not options.password:
                print("KISHAAN_BOOTSTRAP_ADMIN_PASSWORD is required.", file=sys.stderr)
                return 2

            try:
                norm_email = normalize_email(options.email) if options.email else None
                norm_phone = (
                    validate_india_mobile_e164(options.phone_e164)
                    if options.phone_e164
                    else None
                )
                validate_password_strength(
                    options.password,
                    phone_e164=norm_phone,
                    email=norm_email,
                )
            except DomainValidationError as exc:
                print(f"Validation error: {exc.detail}", file=sys.stderr)
                return 2

            if norm_email and await user_repo.get_by_normalized_email(norm_email) is not None:
                print("Account with specified bootstrap email already exists.", file=sys.stderr)
                return 2
            if norm_phone and await user_repo.get_by_phone(norm_phone) is not None:
                print("Account with specified bootstrap phone already exists.", file=sys.stderr)
                return 2

            new_admin_id = uuid.uuid4()
            effective_actor = actor_id if actor_id is not None else new_admin_id
            action_name = (
                "bootstrap_force_create_admin" if active_admin_exists else "bootstrap_initial_admin"
            )

            created_user = await user_repo.add_user(
                User(
                    id=new_admin_id,
                    email=norm_email,
                    phone_e164=norm_phone,
                    password_hash=hash_password(options.password),
                    is_phone_verified=bool(norm_phone),
                    is_active=True,
                    token_version=1,
                )
            )
            await user_repo.add_profile(
                UserProfile(
                    user_id=created_user.id,
                    full_name=options.full_name,
                    preferred_language="en",
                )
            )
            await user_repo.assign_role(
                user_id=created_user.id,
                role_code="admin",
                assigned_by=effective_actor,
                assigned_reason=clean_reason,
            )
            await audit_repo.append_record(
                actor_user_id=effective_actor,
                action=action_name,
                target_entity="user",
                target_id=str(created_user.id),
                reason=clean_reason,
                before_state=assert_no_raw_pii_in_mapping({"status": "absent"}),
                after_state=assert_no_raw_pii_in_mapping(
                    {"user_id": str(created_user.id), "roles": ["admin"]}
                ),
            )
            await outbox_repo.add_event(
                aggregate_type="user",
                aggregate_id=str(created_user.id),
                event_type="AdminBootstrapped",
                payload={
                    "user_id": str(created_user.id),
                    "actor_user_id": str(effective_actor),
                    "created_at": now.isoformat(),
                },
                status="pending",
            )
            await uow.commit()
            print(f"Bootstrapped admin user {created_user.id} ({action_name}).")
            return 0
    except (ConflictError, SQLAlchemyError) as exc:
        logger.critical("bootstrap_admin_failed", error_type=type(exc).__name__)
        print(f"Bootstrap failed cleanly with rollback ({type(exc).__name__}).", file=sys.stderr)
        return 1


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="CLI-only concurrent-safe KISHAAN administrator bootstrap utility."
    )
    parser.add_argument("--force-grant", action="store_true", help="Explicitly add/promote admin.")
    parser.add_argument(
        "--mode",
        choices=("create-new", "promote-existing"),
        default="create-new",
        help="Admin provisioning mode under --force-grant.",
    )
    parser.add_argument("--target-user-id", type=uuid.UUID, default=None)
    parser.add_argument("--actor-user-id", type=uuid.UUID, default=None)
    parser.add_argument("--reason", default="initial_system_bootstrap")
    parser.add_argument("--interactive", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    configure_logging("INFO")
    args = _parse_args(argv)
    opts = _resolve_secret_inputs(
        BootstrapOptions(
            force_grant=args.force_grant,
            mode=args.mode,
            target_user_id=args.target_user_id,
            actor_user_id=args.actor_user_id,
            reason=args.reason,
        ),
        prompt_missing=args.interactive,
    )
    return asyncio.run(run_bootstrap(opts))


if __name__ == "__main__":
    raise SystemExit(main())
