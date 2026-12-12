"""Add sync_mutations table for idempotent offline batch synchronization.

Revision ID: 0010_add_sync_mutations
Revises: 0009_add_uas_practice
Create Date: 2026-12-12 12:05:00
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0010_add_sync_mutations"
down_revision: Union[str, None] = "0009_add_uas_practice"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "sync_mutations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("client_mutation_id", sa.String(length=64), nullable=False),
        sa.Column("mutation_type", sa.String(length=40), nullable=False),
        sa.Column("response_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "client_mutation_id", name="uq_sync_mutation_user_client_id"),
    )
    op.create_index("ix_sync_mutations_user_id", "sync_mutations", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_sync_mutations_user_id", table_name="sync_mutations")
    op.drop_table("sync_mutations")
