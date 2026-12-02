"""Add owner_id to attendances for per-user isolation of 'pengguna' role.

Revision ID: 0004_add_attendance_owner_id
Revises: 0003_add_grade_owner_id
Create Date: 2026-12-02 13:25:00
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0004_add_attendance_owner_id"
down_revision: Union[str, None] = "0003_add_grade_owner_id"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "attendances",
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index("ix_attendances_owner_id", "attendances", ["owner_id"], unique=False)
    op.drop_constraint("uq_attendance_student_date", "attendances", type_="unique")
    op.create_index(
        "uq_attendance_shared_student_date",
        "attendances",
        ["student_id", "attendance_date"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NULL"),
    )
    op.create_index(
        "uq_attendance_owner_student_date",
        "attendances",
        ["owner_id", "student_id", "attendance_date"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_attendance_owner_student_date", table_name="attendances")
    op.drop_index("uq_attendance_shared_student_date", table_name="attendances")
    op.create_unique_constraint("uq_attendance_student_date", "attendances", ["student_id", "attendance_date"])
    op.drop_index("ix_attendances_owner_id", table_name="attendances")
    op.drop_column("attendances", "owner_id")
