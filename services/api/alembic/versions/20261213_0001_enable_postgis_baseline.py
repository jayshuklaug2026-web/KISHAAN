"""Enable PostgreSQL PostGIS and pgcrypto extensions (baseline).

Revision ID: 20261213_0001
Revises: None
Create Date: 2026-12-13 11:45:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261213_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
        op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")


def downgrade() -> None:
    # Extensions are intentionally preserved on downgrade to avoid dropping dependent types.
    pass
