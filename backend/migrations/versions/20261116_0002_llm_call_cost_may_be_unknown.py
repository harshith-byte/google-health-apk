"""llm_call cost may be unknown

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-16 16:59:50.918503
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0002'
down_revision: str | None = '0001'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column('llm_call', 'cost_usd',
               existing_type=sa.NUMERIC(precision=10, scale=6),
               nullable=True)


def downgrade() -> None:
    # The column cannot hold "unknown" once it is NOT NULL again.
    op.execute("UPDATE llm_call SET cost_usd = 0 WHERE cost_usd IS NULL")
    op.alter_column('llm_call', 'cost_usd',
               existing_type=sa.NUMERIC(precision=10, scale=6),
               nullable=False)
