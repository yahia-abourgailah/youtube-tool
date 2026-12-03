"""record which user made each change

Revision ID: e3f4a5b6c7d8
Revises: d2e3f4a5b6c7
Create Date: 2026-12-03
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e3f4a5b6c7d8"
down_revision: Union[str, None] = "d2e3f4a5b6c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("activity_logs") as batch:
        batch.add_column(sa.Column("user_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_activity_logs_user_id_users", "users", ["user_id"], ["id"])
        batch.create_index("ix_activity_logs_user_id", ["user_id"])


def downgrade() -> None:
    with op.batch_alter_table("activity_logs") as batch:
        batch.drop_index("ix_activity_logs_user_id")
        batch.drop_constraint("fk_activity_logs_user_id_users", type_="foreignkey")
        batch.drop_column("user_id")
