"""Add Arsip Surat archive table with unique manual letter numbers.

Revision ID: 0012_add_arsip_surat
Revises: 0011_add_sarpras_submissions
Create Date: 2026-12-17 14:00:00
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0012_add_arsip_surat"
down_revision: Union[str, None] = "0011_add_sarpras_submissions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "arsip_surat",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("letter_number", sa.String(length=120), nullable=False),
        sa.Column("number_normalized", sa.String(length=120), nullable=False),
        sa.Column("letter_date", sa.Date(), nullable=False),
        sa.Column("subject", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="Draft"),
        sa.Column(
            "document_access",
            sa.String(length=20),
            nullable=False,
            server_default="hanya_tu",
        ),
        sa.Column("document_storage_name", sa.String(length=255), nullable=True),
        sa.Column("document_original_name", sa.String(length=255), nullable=True),
        sa.Column("document_content_type", sa.String(length=120), nullable=True),
        sa.Column("document_size", sa.BigInteger(), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "status IN ('Draft', 'Diterbitkan', 'Dibatalkan', 'Tidak Terpakai')",
            name="ck_arsip_surat_status",
        ),
        sa.CheckConstraint(
            "document_access IN ('semua_guru', 'hanya_tu')",
            name="ck_arsip_surat_access",
        ),
    )
    op.create_index(
        "ix_arsip_surat_number_normalized",
        "arsip_surat",
        ["number_normalized"],
        unique=True,
    )
    op.create_index("ix_arsip_surat_letter_date", "arsip_surat", ["letter_date"], unique=False)
    op.create_index("ix_arsip_surat_status", "arsip_surat", ["status"], unique=False)
    op.create_index(
        "ix_arsip_surat_document_storage_name",
        "arsip_surat",
        ["document_storage_name"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_arsip_surat_document_storage_name", table_name="arsip_surat")
    op.drop_index("ix_arsip_surat_status", table_name="arsip_surat")
    op.drop_index("ix_arsip_surat_letter_date", table_name="arsip_surat")
    op.drop_index("ix_arsip_surat_number_normalized", table_name="arsip_surat")
    op.drop_table("arsip_surat")
