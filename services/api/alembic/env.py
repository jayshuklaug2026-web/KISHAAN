"""Async Alembic migration environment configured for PostgreSQL + PostGIS."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.core.config import get_settings
from app.core.database import Base
from app.modules.admin.infrastructure import models as _admin_models  # noqa: F401
from app.modules.agricultural.infrastructure import models as _agricultural_models  # noqa: F401
from app.modules.auth.infrastructure import models as _auth_models  # noqa: F401
from app.modules.commercial.infrastructure import models as _commercial_models  # noqa: F401
from app.modules.enquiries.infrastructure import models as _enquiries_models  # noqa: F401
from app.modules.notifications.infrastructure import models as _notifications_models  # noqa: F401
from app.modules.properties.infrastructure import models as _properties_models  # noqa: F401
from app.modules.storage.infrastructure import models as _storage_models  # noqa: F401
from app.modules.users.infrastructure import models as _users_models  # noqa: F401
from app.modules.worker.infrastructure import models as _worker_models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

# Exclude PostGIS internal spatial metadata tables from autogenerate diffs
POSTGIS_MANAGED_TABLES = frozenset({"spatial_ref_sys", "geography_columns", "geometry_columns"})


def include_object(
    _object: object, name: str | None, type_: str, _reflected: bool, _compare_to: object
) -> bool:
    """Filter out PostGIS extension-owned tables during Alembic autogenerate."""
    if type_ == "table" and name in POSTGIS_MANAGED_TABLES:
        return False
    return True


def _get_database_url() -> str:
    return get_settings().database_url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    context.configure(
        url=_get_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Execute migrations synchronously within an async connection callback."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Create async engine and run migrations online."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = _get_database_url()

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
