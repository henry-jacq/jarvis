"""tool effects and on-screen approvals

Adds tools.effect (none, spend, message, irreversible) and
execution_approval_requests.on_screen_only. Existing rows get none and false.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-19 02:03:50.502969
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0002'
down_revision: Union[str, None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    # Databases adopted from create_all (see bootstrap.prepare_database) may already have it.
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _has_column('execution_approval_requests', 'on_screen_only'):
        with op.batch_alter_table('execution_approval_requests', schema=None) as batch_op:
            batch_op.add_column(sa.Column('on_screen_only', sa.Boolean(), server_default=sa.false(), nullable=False))

    if not _has_column('tools', 'effect'):
        with op.batch_alter_table('tools', schema=None) as batch_op:
            batch_op.add_column(sa.Column('effect', sa.String(length=20), server_default='none', nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('tools', schema=None) as batch_op:
        batch_op.drop_column('effect')

    with op.batch_alter_table('execution_approval_requests', schema=None) as batch_op:
        batch_op.drop_column('on_screen_only')

