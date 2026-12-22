"""connector approvals

Adds execution_approval_requests.preview (what the confirmation sheet shows for a
connector action) and expires_at (after which it can no longer be approved).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-22 21:40:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0004'
down_revision: Union[str, None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = 'execution_approval_requests'


def _has_column(column: str) -> bool:
    # Databases adopted from create_all (see bootstrap.prepare_database) may already have it.
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}


def upgrade() -> None:
    if not _has_column('preview'):
        with op.batch_alter_table(TABLE, schema=None) as batch_op:
            batch_op.add_column(sa.Column('preview', sa.JSON(), nullable=True))
    if not _has_column('expires_at'):
        with op.batch_alter_table(TABLE, schema=None) as batch_op:
            batch_op.add_column(sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table(TABLE, schema=None) as batch_op:
        batch_op.drop_column('expires_at')
        batch_op.drop_column('preview')
