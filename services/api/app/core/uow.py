"""SQLAlchemy 2.x Async Unit of Work, lifecycle guards, and integrity mapping."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Sequence
from types import TracebackType
from typing import Any, Protocol, TypeVar, runtime_checkable

from sqlalchemy import Executable, TextClause
from sqlalchemy.engine import Result, ScalarResult
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction, async_sessionmaker
from sqlalchemy.sql.selectable import TypedReturnsRows

from app.core.database import get_session_factory
from app.core.errors import ConflictError, DomainValidationError, KishaanError
from app.core.logging import get_logger

_T = TypeVar("_T")

logger = get_logger(__name__)

_PG_UNIQUE_VIOLATION = "23505"
_PG_FOREIGN_KEY_VIOLATION = "23503"
_PG_NOT_NULL_VIOLATION = "23502"
_PG_CHECK_VIOLATION = "23514"

_TXN_SQL_LEAD_RE = re.compile(
    r"^\s*(?:/\*.*?\*/\s*|--[^\n]*\n\s*)*(COMMIT|ROLLBACK|BEGIN|START\s+TRANSACTION|END)\b",
    re.IGNORECASE | re.DOTALL,
)


class UnitOfWorkLifecycleError(KishaanError):
    """Raised when AsyncUnitOfWork or repository transaction boundaries are misused."""

    status_code = 500
    error_type = "https://kishaan.in/problems/transaction-lifecycle-error"
    title = "Transaction Lifecycle Error"


class RepositoryTransactionProhibitedError(UnitOfWorkLifecycleError):
    """Raised if a repository attempts to call commit(), rollback(), or transaction SQL."""

    error_type = "https://kishaan.in/problems/repository-transaction-prohibited"
    title = "Repository Transaction Boundary Violation"


def map_integrity_error(exc: IntegrityError) -> KishaanError:
    """Translate SQLAlchemy IntegrityError into a safe RFC 9457 domain error.

    Never embeds raw SQL statements or bound parameter values in public messages.
    """
    orig = exc.orig
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    orig_text = str(orig) if orig is not None else ""

    if sqlstate == _PG_UNIQUE_VIOLATION or "UNIQUE constraint failed" in orig_text:
        return ConflictError("A record with the same unique identifier already exists.")
    if sqlstate in {_PG_FOREIGN_KEY_VIOLATION, _PG_CHECK_VIOLATION, _PG_NOT_NULL_VIOLATION} or any(
        marker in orig_text
        for marker in (
            "FOREIGN KEY constraint failed",
            "CHECK constraint failed",
            "NOT NULL constraint failed",
        )
    ):
        return DomainValidationError(
            "Database referential or check constraint violated for the requested operation."
        )
    return DomainValidationError("Integrity constraint violation prevented transaction commit.")


def _assert_no_raw_transaction_sql(statement: Executable | TypedReturnsRows[Any]) -> None:
    """Reject raw COMMIT/ROLLBACK/BEGIN/END TextClause statements in repositories."""
    if isinstance(statement, TextClause) and _TXN_SQL_LEAD_RE.match(statement.text):
        raise RepositoryTransactionProhibitedError(
            "Repositories must not execute raw transaction-control SQL; use AsyncUnitOfWork."
        )


@runtime_checkable
class RepositorySession(Protocol):
    """Restricted async session protocol for repositories (no commit/rollback)."""

    def add(self, instance: object) -> None: ...
    def add_all(self, instances: Sequence[object]) -> None: ...
    async def delete(self, instance: object) -> None: ...
    async def flush(self, objects: Sequence[object] | None = None) -> None: ...
    async def execute(self, statement: Executable, params: Any = None) -> Result[Any]: ...
    async def scalar(
        self, statement: TypedReturnsRows[tuple[_T]], params: Any = None
    ) -> _T | None: ...
    async def scalars(
        self, statement: TypedReturnsRows[tuple[_T]], params: Any = None
    ) -> ScalarResult[_T]: ...
    async def get(self, entity: type[Any], ident: Any) -> Any: ...


class GuardedRepoSession:
    """AsyncSession proxy that permits ORM persistence but blocks transaction control.

    Prohibits commit(), rollback(), begin(), begin_nested(), close(), and raw
    COMMIT/ROLLBACK/BEGIN SQL statements. Consistently translates IntegrityError.
    """

    __slots__ = ("__session",)

    def __init__(self, session: AsyncSession) -> None:
        self.__session = session

    @property
    def dialect_name(self) -> str:
        """Return the underlying SQLAlchemy dialect name without exposing Engine/Session."""
        bind = self.__session.bind
        return bind.dialect.name if bind is not None else "unknown"

    def add(self, instance: object) -> None:
        self.__session.add(instance)

    def add_all(self, instances: Sequence[object]) -> None:
        self.__session.add_all(instances)

    async def delete(self, instance: object) -> None:
        await self.__session.delete(instance)

    async def flush(self, objects: Sequence[object] | None = None) -> None:
        try:
            await self.__session.flush(objects)
        except IntegrityError as exc:
            raise map_integrity_error(exc) from None

    async def execute(self, statement: Executable, params: Any = None) -> Result[Any]:
        _assert_no_raw_transaction_sql(statement)
        try:
            if params is None:
                return await self.__session.execute(statement)
            return await self.__session.execute(statement, params)
        except IntegrityError as exc:
            raise map_integrity_error(exc) from None

    async def scalar(
        self, statement: TypedReturnsRows[tuple[_T]], params: Any = None
    ) -> _T | None:
        _assert_no_raw_transaction_sql(statement)
        try:
            if params is None:
                return (await self.__session.scalars(statement)).first()
            return (await self.__session.scalars(statement, params)).first()
        except IntegrityError as exc:
            raise map_integrity_error(exc) from None

    async def scalars(
        self, statement: TypedReturnsRows[tuple[_T]], params: Any = None
    ) -> ScalarResult[_T]:
        _assert_no_raw_transaction_sql(statement)
        try:
            if params is None:
                return await self.__session.scalars(statement)
            return await self.__session.scalars(statement, params)
        except IntegrityError as exc:
            raise map_integrity_error(exc) from None

    async def get(self, entity: type[Any], ident: Any) -> Any:
        return await self.__session.get(entity, ident)

    def commit(self, *_args: Any, **_kwargs: Any) -> Any:
        raise RepositoryTransactionProhibitedError(
            "Repositories must not call commit(); commit via AsyncUnitOfWork."
        )

    def rollback(self, *_args: Any, **_kwargs: Any) -> Any:
        raise RepositoryTransactionProhibitedError(
            "Repositories must not call rollback(); rollback is managed by AsyncUnitOfWork."
        )

    def begin(self, *_args: Any, **_kwargs: Any) -> Any:
        raise RepositoryTransactionProhibitedError(
            "Repositories must not call begin(); transactions are owned by AsyncUnitOfWork."
        )

    def begin_nested(self, *_args: Any, **_kwargs: Any) -> Any:
        raise RepositoryTransactionProhibitedError(
            "Repositories must not call begin_nested(); savepoints are owned by AsyncUnitOfWork."
        )

    def close(self, *_args: Any, **_kwargs: Any) -> Any:
        raise RepositoryTransactionProhibitedError(
            "Repositories must not call close(); session lifecycle is owned by AsyncUnitOfWork."
        )


class BaseRepository:
    """Base class for infrastructure repositories enforcing commit-free session access."""

    def __init__(self, session: AsyncSession | GuardedRepoSession) -> None:
        if isinstance(session, GuardedRepoSession):
            self._session = session
        else:
            self._session = GuardedRepoSession(session)

    @property
    def session(self) -> GuardedRepoSession:
        """Return the transaction-guarded session wrapper."""
        return self._session


@runtime_checkable
class AbstractUnitOfWork(Protocol):
    """Protocol defining explicit async transaction boundaries."""

    @property
    def session(self) -> AsyncSession: ...

    @property
    def repo_session(self) -> GuardedRepoSession: ...

    async def __aenter__(self) -> AbstractUnitOfWork: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...

    async def flush(self) -> None: ...

    def begin_nested(self) -> AsyncSessionTransaction: ...


class SqlAlchemyUnitOfWork:
    """Production AsyncUnitOfWork managing SQLAlchemy AsyncSession transactions.

    - Starts an explicit session transaction upon entering ``async with uow:``.
    - Never commits implicitly on context exit.
    - Rolls back automatically (cancellation-shielded) on exception or uncommitted exit.
    - Maps PostgreSQL/SQLite IntegrityError consistently to RFC 9457 domain errors.
    """

    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession] | None = None
    ) -> None:
        self._session_factory = session_factory or get_session_factory()
        self._session: AsyncSession | None = None
        self._repo_session: GuardedRepoSession | None = None
        self._committed = False
        self._rolled_back = False

    @property
    def session(self) -> AsyncSession:
        """Return the active AsyncSession (raises outside ``async with`` context)."""
        if self._session is None:
            raise UnitOfWorkLifecycleError(
                "AsyncUnitOfWork session accessed outside an active context manager."
            )
        return self._session

    @property
    def repo_session(self) -> GuardedRepoSession:
        """Return a commit/rollback-prohibited session wrapper for repositories."""
        if self._repo_session is None:
            raise UnitOfWorkLifecycleError(
                "AsyncUnitOfWork repo_session accessed outside an active context manager."
            )
        return self._repo_session

    @property
    def committed(self) -> bool:
        """Return whether the current unit of work has been explicitly committed."""
        return self._committed

    @property
    def rolled_back(self) -> bool:
        """Return whether the current unit of work has been rolled back."""
        return self._rolled_back

    async def __aenter__(self) -> SqlAlchemyUnitOfWork:
        if self._session is not None:
            raise UnitOfWorkLifecycleError("AsyncUnitOfWork cannot be re-entered while active.")
        session = self._session_factory()
        self._session = session
        self._repo_session = GuardedRepoSession(session)
        self._committed = False
        self._rolled_back = False
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _tb: TracebackType | None,
    ) -> None:
        session = self._session
        if session is None:
            return
        should_rollback = exc_type is not None or (not self._committed and not self._rolled_back)
        self._session = None
        self._repo_session = None

        cleanup_task = asyncio.ensure_future(
            self._finalize_session(session, should_rollback=should_rollback)
        )
        re_cancelled = False
        while not cleanup_task.done():
            try:
                await asyncio.shield(cleanup_task)
            except asyncio.CancelledError:
                re_cancelled = True

        if not cleanup_task.cancelled():
            cleanup_exc = cleanup_task.exception()
            if cleanup_exc is not None and exc_type is None:
                raise cleanup_exc

        if re_cancelled and exc_type is None:
            raise asyncio.CancelledError

    async def commit(self) -> None:
        """Persist all pending changes atomically in the active transaction."""
        session = self.session
        if self._committed:
            raise UnitOfWorkLifecycleError("AsyncUnitOfWork.commit() cannot be called twice.")
        if self._rolled_back:
            raise UnitOfWorkLifecycleError(
                "Cannot commit an AsyncUnitOfWork that has already been rolled back."
            )
        try:
            await session.commit()
            self._committed = True
        except IntegrityError as exc:
            await self._safe_rollback(session)
            raise map_integrity_error(exc) from None
        except SQLAlchemyError:
            await self._safe_rollback(session)
            raise

    async def rollback(self) -> None:
        """Explicitly roll back uncommitted changes in the active transaction."""
        session = self.session
        await session.rollback()
        self._rolled_back = True
        self._committed = False

    async def flush(self) -> None:
        """Flush buffered ORM operations to the active transaction without committing."""
        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise map_integrity_error(exc) from None

    async def execute(self, statement: Executable, params: Any = None) -> Result[Any]:
        """Execute a statement within the UoW with consistent IntegrityError mapping."""
        try:
            if params is None:
                return await self.session.execute(statement)
            return await self.session.execute(statement, params)
        except IntegrityError as exc:
            raise map_integrity_error(exc) from None

    async def scalar(
        self, statement: TypedReturnsRows[tuple[_T]], params: Any = None
    ) -> _T | None:
        """Execute a scalar query within the UoW with consistent IntegrityError mapping."""
        try:
            if params is None:
                return (await self.session.scalars(statement)).first()
            return (await self.session.scalars(statement, params)).first()
        except IntegrityError as exc:
            raise map_integrity_error(exc) from None

    async def scalars(
        self, statement: TypedReturnsRows[tuple[_T]], params: Any = None
    ) -> ScalarResult[_T]:
        """Execute a scalars query within the UoW with consistent IntegrityError mapping."""
        try:
            if params is None:
                return await self.session.scalars(statement)
            return await self.session.scalars(statement, params)
        except IntegrityError as exc:
            raise map_integrity_error(exc) from None

    def begin_nested(self) -> AsyncSessionTransaction:
        """Start a nested SAVEPOINT transaction within the active unit of work."""
        return self.session.begin_nested()

    async def _safe_rollback(self, session: AsyncSession | None = None) -> None:
        target = session or self._session
        if target is None or self._rolled_back:
            return
        try:
            await target.rollback()
            self._rolled_back = True
        except SQLAlchemyError as exc:  # pragma: no cover - defensive cleanup path
            logger.warning("uow_rollback_failed", error_type=type(exc).__name__)

    async def _finalize_session(self, session: AsyncSession, *, should_rollback: bool) -> None:
        try:
            if should_rollback and not self._rolled_back:
                await self._safe_rollback(session)
        finally:
            await session.close()


AsyncUnitOfWork = SqlAlchemyUnitOfWork


async def get_uow() -> AsyncIterator[SqlAlchemyUnitOfWork]:
    """FastAPI dependency yielding an initialized SqlAlchemyUnitOfWork per request."""
    async with SqlAlchemyUnitOfWork() as uow:
        yield uow
