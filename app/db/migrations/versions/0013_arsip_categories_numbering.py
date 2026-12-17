"""Add TU-managed letter categories and atomic global numbering counters.

Revision ID: 0013_arsip_categories_numbering
Revises: 0012_add_arsip_surat
Create Date: 2026-12-17 16:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0013_arsip_categories_numbering"
down_revision: Union[str, None] = "0012_add_arsip_surat"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "arsip_surat_categories",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=30), nullable=False),
        sa.Column("code_normalized", sa.String(length=30), nullable=False),
        sa.Column("number_format", sa.String(length=120), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "updated_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_arsip_surat_categories_code_normalized",
        "arsip_surat_categories",
        ["code_normalized"],
        unique=True,
    )

    op.create_table(
        "arsip_surat_counters",
        sa.Column("scope", sa.String(length=30), primary_key=True, nullable=False),
        sa.Column("last_number", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.execute(
        sa.text(
            "INSERT INTO arsip_surat_counters (scope, last_number) VALUES ('GLOBAL', 0)"
        )
    )

    op.add_column(
        "arsip_surat",
        sa.Column("category_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index("ix_arsip_surat_category_id", "arsip_surat", ["category_id"], unique=False)
    op.create_foreign_key(
        "fk_arsip_surat_category_id",
        "arsip_surat",
        "arsip_surat_categories",
        ["category_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint("fk_arsip_surat_category_id", "arsip_surat", type_="foreignkey")
    op.drop_index("ix_arsip_surat_category_id", table_name="arsip_surat")
    op.drop_column("arsip_surat", "category_id")
    op.drop_table("arsip_surat_counters")
    op.drop_index(
        "ix_arsip_surat_categories_code_normalized",
        table_name="arsip_surat_categories",
    )
    op.drop_table("arsip_surat_categories")
