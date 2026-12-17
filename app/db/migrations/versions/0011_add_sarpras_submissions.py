"""Add public facilities submission tables and ensure SMA education level exists.

Revision ID: 0011_add_sarpras_submissions
Revises: 0010_add_sync_mutations
Create Date: 2026-12-17 10:00:00
"""
from typing import Sequence, Union
import uuid
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0011_add_sarpras_submissions"
down_revision: Union[str, None] = "0010_add_sync_mutations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO education_levels (id, code, name, min_grade, max_grade, active, created_at) "
            "SELECT :level_id, 'SMA', 'Sekolah Menengah Atas', 10, 12, true, now() "
            "WHERE NOT EXISTS (SELECT 1 FROM education_levels WHERE UPPER(code) = 'SMA')"
        ).bindparams(level_id=uuid.uuid4())
    )

    op.create_table(
        "sarana_submissions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("receipt_number", sa.String(length=40), nullable=False),
        sa.Column("teacher_name", sa.String(length=150), nullable=False),
        sa.Column(
            "education_level_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("education_levels.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("subject", sa.String(length=120), nullable=False),
        sa.Column("classroom", sa.String(length=120), nullable=False),
        sa.Column("submission_month", sa.String(length=7), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="Diajukan"),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("total_amount", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.CheckConstraint(
            "status IN ('Diajukan', 'Diproses', 'Disetujui', 'Ditolak')",
            name="ck_sarana_submission_status",
        ),
        sa.CheckConstraint("total_amount > 0", name="ck_sarana_submission_total"),
    )
    op.create_index(
        "ix_sarana_submissions_receipt_number",
        "sarana_submissions",
        ["receipt_number"],
        unique=True,
    )
    op.create_index(
        "ix_sarana_submissions_education_level_id",
        "sarana_submissions",
        ["education_level_id"],
        unique=False,
    )
    op.create_index(
        "ix_sarana_submissions_submitted_at",
        "sarana_submissions",
        ["submitted_at"],
        unique=False,
    )

    op.create_table(
        "sarana_submission_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "submission_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sarana_submissions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("item_name", sa.String(length=150), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("line_total", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.CheckConstraint("line_number >= 1", name="ck_sarana_item_line_number"),
        sa.CheckConstraint("unit_price > 0", name="ck_sarana_item_unit_price"),
        sa.CheckConstraint("quantity > 0", name="ck_sarana_item_quantity"),
        sa.CheckConstraint("line_total > 0", name="ck_sarana_item_line_total"),
        sa.UniqueConstraint("submission_id", "line_number", name="uq_sarana_item_submission_line"),
    )
    op.create_index(
        "ix_sarana_submission_items_submission_id",
        "sarana_submission_items",
        ["submission_id"],
        unique=False,
    )


def downgrade() -> None:
    # Keep the SMA education level to avoid removing master data that may already be referenced.
    op.drop_index("ix_sarana_submission_items_submission_id", table_name="sarana_submission_items")
    op.drop_table("sarana_submission_items")
    op.drop_index("ix_sarana_submissions_submitted_at", table_name="sarana_submissions")
    op.drop_index("ix_sarana_submissions_education_level_id", table_name="sarana_submissions")
    op.drop_index("ix_sarana_submissions_receipt_number", table_name="sarana_submissions")
    op.drop_table("sarana_submissions")
