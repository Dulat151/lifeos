"""external ids for imported tasks, notes and workouts (Todoist, Google Tasks, Notion, Strava...)

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa

from alembic import op

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None

TABLES = ("tasks", "notes", "workouts")


def upgrade() -> None:
    for t in TABLES:
        op.add_column(t, sa.Column('external_uid', sa.String(length=200), nullable=True))
        op.create_index(f'ix_{t}_external_uid', t, ['external_uid'])


def downgrade() -> None:
    for t in TABLES:
        op.drop_index(f'ix_{t}_external_uid', table_name=t)
        op.drop_column(t, 'external_uid')
