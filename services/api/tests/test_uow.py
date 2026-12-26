"""Unit tests for SQLAlchemy AsyncUnitOfWork, cancellation safety, and repo guards."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Integer, String, func, insert, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.database import get_engine, get_session_factory
from app.core.errors import ConflictError, DomainValidationError
from app.core.uow import (
    AsyncUnitOfWork,
    BaseRepository,
    RepositoryTransactionProhibitedError,
    UnitOfWorkLifecycleError,
)


class _UoWTestBase(DeclarativeBase):
    pass


class _UoWItem(_UoWTestBase):
    __tablename__ = "uow_test_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)


class _SampleItemRepository(BaseRepository):
    async def add_item(self, code: str, label: str) -> _UoWItem:
        item = _UoWItem(code=code, label=label)
        self.session.add(item)
        await self.session.flush()
        return item

    async def count(self) -> int:
        total = await self.session.scalar(select(func.count()).select_from(_UoWItem))
        return int(total or 0)


async def _init_test_table() -> None:
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(_UoWTestBase.metadata.create_all)


@pytest.mark.asyncio
async def test_uow_explicit_commit_persists_across_sessions() -> None:
    await _init_test_table()
    factory = get_session_factory()

    async with AsyncUnitOfWork(factory) as uow:
        repo = _SampleItemRepository(uow.repo_session)
        await repo.add_item("ITEM-001", "Wheat Plot")
        await uow.commit()
        assert uow.committed is True

    async with AsyncUnitOfWork(factory) as verify_uow:
        verify_repo = _SampleItemRepository(verify_uow.repo_session)
        assert await verify_repo.count() == 1


@pytest.mark.asyncio
async def test_uow_uncommitted_exit_rolls_back_automatically() -> None:
    await _init_test_table()
    factory = get_session_factory()

    async with AsyncUnitOfWork(factory) as uow:
        repo = _SampleItemRepository(uow.repo_session)
        await repo.add_item("ITEM-UNCOMMITTED", "Must Rollback")
        assert await repo.count() == 1

    assert uow.committed is False
    assert uow.rolled_back is True

    async with AsyncUnitOfWork(factory) as verify_uow:
        verify_repo = _SampleItemRepository(verify_uow.repo_session)
        assert await verify_repo.count() == 0


@pytest.mark.asyncio
async def test_uow_exception_rolls_back_automatically() -> None:
    await _init_test_table()
    factory = get_session_factory()

    with pytest.raises(RuntimeError, match="boom"):
        async with AsyncUnitOfWork(factory) as uow:
            repo = _SampleItemRepository(uow.repo_session)
            await repo.add_item("ITEM-EXC", "Aborted")
            raise RuntimeError("boom")

    assert uow.committed is False
    assert uow.rolled_back is True

    async with AsyncUnitOfWork(factory) as verify_uow:
        verify_repo = _SampleItemRepository(verify_uow.repo_session)
        assert await verify_repo.count() == 0


@pytest.mark.asyncio
async def test_uow_explicit_rollback_and_lifecycle_guards() -> None:
    await _init_test_table()
    factory = get_session_factory()
    uow = AsyncUnitOfWork(factory)

    with pytest.raises(UnitOfWorkLifecycleError):
        _ = uow.session

    async with uow:
        repo = _SampleItemRepository(uow.repo_session)
        await repo.add_item("ITEM-RB", "Rolled Back")
        await uow.rollback()
        assert uow.rolled_back is True

        with pytest.raises(UnitOfWorkLifecycleError):
            await uow.commit()

        with pytest.raises(UnitOfWorkLifecycleError):
            async with uow:
                pass

    with pytest.raises(UnitOfWorkLifecycleError):
        _ = uow.session


@pytest.mark.asyncio
async def test_uow_double_commit_rejected() -> None:
    await _init_test_table()
    factory = get_session_factory()

    async with AsyncUnitOfWork(factory) as uow:
        repo = _SampleItemRepository(uow.repo_session)
        await repo.add_item("ITEM-ONCE", "Committed Once")
        await uow.commit()
        with pytest.raises(UnitOfWorkLifecycleError):
            await uow.commit()


@pytest.mark.asyncio
async def test_uow_integrity_error_maps_to_conflict_without_raw_sql_leak() -> None:
    await _init_test_table()
    factory = get_session_factory()

    async with AsyncUnitOfWork(factory) as uow:
        repo = _SampleItemRepository(uow.repo_session)
        await repo.add_item("DUP-001", "SecretPhone9876543210")
        await uow.commit()

    # Verify via repo_session.flush() AND uow.execute() AND repo_session.scalar()
    with pytest.raises(ConflictError) as exc_info:
        async with AsyncUnitOfWork(factory) as uow2:
            repo2 = _SampleItemRepository(uow2.repo_session)
            await repo2.add_item("DUP-001", "SecretPhone9876543210")

    assert exc_info.value.status_code == 409
    assert "SecretPhone9876543210" not in exc_info.value.detail
    assert "DUP-001" not in exc_info.value.detail
    assert "INSERT" not in exc_info.value.detail.upper()

    with pytest.raises(ConflictError):
        async with AsyncUnitOfWork(factory) as uow3:
            await uow3.execute(
                insert(_UoWItem).values(code="DUP-001", label="SecretPhone9876543210")
            )

    with pytest.raises(ConflictError):
        async with AsyncUnitOfWork(factory) as uow4:
            await uow4.repo_session.scalar(
                insert(_UoWItem)
                .values(code="DUP-001", label="SecretPhone9876543210")
                .returning(_UoWItem.id)
            )


@pytest.mark.asyncio
async def test_uow_not_null_constraint_maps_to_domain_validation_error() -> None:
    await _init_test_table()
    factory = get_session_factory()

    with pytest.raises(DomainValidationError) as exc_info:
        async with AsyncUnitOfWork(factory) as uow:
            uow.repo_session.add(_UoWItem(code="NULL-LABEL", label=None))  # type: ignore[arg-type]
            await uow.commit()

    assert exc_info.value.status_code == 422


@pytest.mark.asyncio
async def test_uow_nested_savepoint_rolls_back_only_inner_work() -> None:
    await _init_test_table()
    factory = get_session_factory()

    async with AsyncUnitOfWork(factory) as uow:
        repo = _SampleItemRepository(uow.repo_session)
        await repo.add_item("OUTER-1", "Kept")

        with pytest.raises(RuntimeError, match="inner failure"):
            async with uow.begin_nested():
                await repo.add_item("INNER-FAIL", "Discarded")
                raise RuntimeError("inner failure")

        await repo.add_item("OUTER-2", "Also Kept")
        await uow.commit()

    async with AsyncUnitOfWork(factory) as verify_uow:
        codes = list(
            await verify_uow.repo_session.scalars(select(_UoWItem.code).order_by(_UoWItem.code))
        )
        assert codes == ["OUTER-1", "OUTER-2"]


@pytest.mark.asyncio
async def test_repository_session_prohibits_all_transaction_controls() -> None:
    await _init_test_table()
    factory = get_session_factory()

    async with AsyncUnitOfWork(factory) as uow:
        repo = _SampleItemRepository(uow.repo_session)
        with pytest.raises(RepositoryTransactionProhibitedError):
            repo.session.commit()
        with pytest.raises(RepositoryTransactionProhibitedError):
            repo.session.rollback()
        with pytest.raises(RepositoryTransactionProhibitedError):
            repo.session.begin()
        with pytest.raises(RepositoryTransactionProhibitedError):
            repo.session.begin_nested()
        with pytest.raises(RepositoryTransactionProhibitedError):
            repo.session.close()
        with pytest.raises(AttributeError):
            _ = repo.session._session  # type: ignore[attr-defined]
        for sql_stmt in ("COMMIT", "  /* note */ rollback", "-- c\nBEGIN", "START TRANSACTION"):
            with pytest.raises(RepositoryTransactionProhibitedError):
                await repo.session.execute(text(sql_stmt))


@pytest.mark.asyncio
async def test_uow_cancellation_rolls_back_and_closes_cleanly() -> None:
    """Mid-transaction asyncio.CancelledError must roll back work and close session cleanly."""
    await _init_test_table()
    factory = get_session_factory()
    started = asyncio.Event()
    observed_uow: AsyncUnitOfWork | None = None

    async def worker() -> None:
        nonlocal observed_uow
        async with AsyncUnitOfWork(factory) as uow:
            observed_uow = uow
            repo = _SampleItemRepository(uow.repo_session)
            await repo.add_item("CANCEL-1", "Must Rollback On Cancel")
            started.set()
            await asyncio.sleep(10)

    task = asyncio.create_task(worker())
    await started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert observed_uow is not None
    assert observed_uow.committed is False
    assert observed_uow.rolled_back is True
    with pytest.raises(UnitOfWorkLifecycleError):
        _ = observed_uow.session

    async with AsyncUnitOfWork(factory) as verify_uow:
        verify_repo = _SampleItemRepository(verify_uow.repo_session)
        assert await verify_repo.count() == 0


@pytest.mark.asyncio
async def test_uow_shielded_cleanup_survives_cancellation_during_rollback() -> None:
    """Even if a second cancel hits during __aexit__ rollback, cleanup finishes cleanly."""
    rollback_finished = asyncio.Event()
    close_finished = asyncio.Event()
    rollback_entered = asyncio.Event()

    class _SlowFakeSession:
        def add(self, _obj: Any) -> None:
            pass

        async def rollback(self) -> None:
            rollback_entered.set()
            await asyncio.sleep(0.05)
            rollback_finished.set()

        async def close(self) -> None:
            await asyncio.sleep(0.02)
            close_finished.set()

    fake_session = _SlowFakeSession()
    uow = AsyncUnitOfWork(lambda: fake_session)  # type: ignore[arg-type,return-value]

    async def runner() -> None:
        async with uow:
            raise ValueError("trigger cleanup")

    task = asyncio.create_task(runner())
    await rollback_entered.wait()
    # Inject a second cancellation WHILE __aexit__ rollback await is suspended
    task.cancel()

    with pytest.raises(ValueError, match="trigger cleanup"):
        await task

    assert rollback_finished.is_set() is True
    assert close_finished.is_set() is True
    assert uow.rolled_back is True


def test_modules_contain_no_repository_commit_or_private_session_bypasses() -> None:
    """Static architecture guard across module domains and repositories."""
    modules_dir = Path(__file__).resolve().parents[1] / "app" / "modules"
    violations: list[str] = []

    for py_file in modules_dir.glob("*/*/*.py"):
        if py_file.parent.name not in {"domain", "infrastructure"}:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8-sig"), filename=str(py_file))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"commit", "rollback"}
            ):
                violations.append(f"{py_file}:{node.lineno} calls .{node.func.attr}()")

    for any_module_file in modules_dir.rglob("*.py"):
        tree = ast.parse(
            any_module_file.read_text(encoding="utf-8-sig"),
            filename=str(any_module_file),
        )
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in {
                "_session",
                "_GuardedRepoSession__session",
            }:
                violations.append(f"{any_module_file}:{node.lineno} accesses .{node.attr}")

    assert violations == []
