"""Add subject_id to student_grades for per-subject grade tracking.

Revision ID: 0006_add_subject_to_grades
Revises: 0005_add_teaching_management
Create Date: 2026-12-02 22:50:00
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0006_add_subject_to_grades"
down_revision: Union[str, None] = "0005_add_teaching_management"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "student_grades",
        sa.Column(
            "subject_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("subjects.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index("ix_student_grades_subject_id", "student_grades", ["subject_id"], unique=False)

    op.drop_index("uq_grade_shared_student_uh", table_name="student_grades")
    op.drop_index("uq_grade_owner_student_uh", table_name="student_grades")

    # Subject-scoped unique indexes
    op.create_index(
        "uq_grade_shared_student_subject_uh",
        "student_grades",
        ["student_id", "subject_id", "uh_number"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NULL AND subject_id IS NOT NULL"),
    )
    op.create_index(
        "uq_grade_owner_student_subject_uh",
        "student_grades",
        ["owner_id", "student_id", "subject_id", "uh_number"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NOT NULL AND subject_id IS NOT NULL"),
    )

    # Legacy unique indexes (for existing rows where subject_id IS NULL)
    op.create_index(
        "uq_grade_shared_legacy_student_uh",
        "student_grades",
        ["student_id", "uh_number"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NULL AND subject_id IS NULL"),
    )
    op.create_index(
        "uq_grade_owner_legacy_student_uh",
        "student_grades",
        ["owner_id", "student_id", "uh_number"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NOT NULL AND subject_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_grade_owner_legacy_student_uh", table_name="student_grades")
    op.drop_index("uq_grade_shared_legacy_student_uh", table_name="student_grades")
    op.drop_index("uq_grade_owner_student_subject_uh", table_name="student_grades")
    op.drop_index("uq_grade_shared_student_subject_uh", table_name="student_grades")

    op.create_index(
        "uq_grade_shared_student_uh",
        "student_grades",
        ["student_id", "uh_number"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NULL"),
    )
    op.create_index(
        "uq_grade_owner_student_uh",
        "student_grades",
        ["owner_id", "student_id", "uh_number"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NOT NULL"),
    )

    op.drop_index("ix_student_grades_subject_id", table_name="student_grades")
    op.drop_column("student_grades", "subject_id")
