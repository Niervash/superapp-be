"""Add student_grades table for Rekap Nilai (UH 1-6).

Revision ID: 0002_add_student_grades
Revises: 0001_initial_schema
Create Date: 2026-12-02 10:15:00
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0002_add_student_grades"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "student_grades",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "student_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("students.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "classroom_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("classrooms.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("uh_number", sa.Integer(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "updated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("student_id", "uh_number", name="uq_grade_student_uh"),
        sa.CheckConstraint("uh_number >= 1 AND uh_number <= 6", name="ck_grade_uh_range"),
        sa.CheckConstraint("score IS NULL OR (score >= 0 AND score <= 100)", name="ck_grade_score_range"),
    )
    op.create_index("ix_student_grades_student_id", "student_grades", ["student_id"], unique=False)
    op.create_index("ix_student_grades_classroom_id", "student_grades", ["classroom_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_student_grades_classroom_id", table_name="student_grades")
    op.drop_index("ix_student_grades_student_id", table_name="student_grades")
    op.drop_table("student_grades")
