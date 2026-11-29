"""habits.auto_source: habit is checked automatically from app data (reading, workouts, focus...)

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa

from alembic import op

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('habits', sa.Column('auto_source', sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column('habits', 'auto_source')
