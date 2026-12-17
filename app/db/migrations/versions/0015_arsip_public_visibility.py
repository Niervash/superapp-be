"""Add public visibility flag for archived letter metadata.

Revision ID: 0015_arsip_public_visibility
Revises: 0014_arsip_jenjang_classif
Create Date: 2026-12-17 19:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0015_arsip_public_visibility"
down_revision: Union[str, None] = "0014_arsip_jenjang_classif"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "arsip_surat",
        sa.Column(
            "public_visible",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("arsip_surat", "public_visible")
