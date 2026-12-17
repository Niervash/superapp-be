"""Start SMP letter numbering after the existing 58 outgoing letters.

Revision ID: 0016_seed_smp_counter_59
Revises: 0015_arsip_public_visibility
Create Date: 2026-12-18 09:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0016_seed_smp_counter_59"
down_revision: Union[str, None] = "0015_arsip_public_visibility"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            INSERT INTO arsip_surat_counters (scope, last_number, updated_at)
            VALUES ('JENJANG:SMP', 58, now())
            ON CONFLICT (scope)
            DO UPDATE SET last_number = 58, updated_at = now()
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            DELETE FROM arsip_surat_counters
            WHERE scope = 'JENJANG:SMP' AND last_number = 58
            """
        )
    )
