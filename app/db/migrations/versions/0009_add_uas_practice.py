"""Add optional UAS Praktik configuration flag and UAS_PRACTICE assessment type.

Revision ID: 0009_add_uas_practice
Revises: 0008_formative_punctuality
Create Date: 2026-12-12 11:45:00
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "0009_add_uas_practice"
down_revision: Union[str, None] = "0008_formative_punctuality"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add optional uas_practice_enabled flag to subject_assessment_configs
    op.add_column(
        "subject_assessment_configs",
        sa.Column("uas_practice_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )

    # 2. Extend student_grades.assessment_type length (to fit PUNCTUALITY / UAS_PRACTICE) and constraints
    op.alter_column(
        "student_grades",
        "assessment_type",
        type_=sa.String(length=20),
        existing_type=sa.String(length=10),
        existing_nullable=False,
    )

    op.drop_constraint("ck_grade_assessment_type", "student_grades", type_="check")
    op.drop_constraint("ck_grade_uh_or_exam", "student_grades", type_="check")
    op.drop_index("uq_grade_shared_exam", table_name="student_grades")
    op.drop_index("uq_grade_owner_exam", table_name="student_grades")

    op.create_check_constraint(
        "ck_grade_assessment_type",
        "student_grades",
        "assessment_type IN ('UH', 'UTS', 'UAS', 'UAS_PRACTICE', 'PUNCTUALITY')",
    )
    op.create_check_constraint(
        "ck_grade_uh_or_exam",
        "student_grades",
        "(assessment_type = 'UH' AND uh_number IS NOT NULL AND uh_number >= 1 AND uh_number <= 20) OR "
        "(assessment_type IN ('UTS', 'UAS', 'UAS_PRACTICE', 'PUNCTUALITY') AND uh_number IS NULL)",
    )
    op.create_index(
        "uq_grade_shared_exam",
        "student_grades",
        ["student_id", "subject_id", "academic_year", "semester", "assessment_type"],
        unique=True,
        postgresql_where=sa.text(
            "owner_id IS NULL AND subject_id IS NOT NULL "
            "AND assessment_type IN ('UTS', 'UAS', 'UAS_PRACTICE', 'PUNCTUALITY')"
        ),
    )
    op.create_index(
        "uq_grade_owner_exam",
        "student_grades",
        ["owner_id", "student_id", "subject_id", "academic_year", "semester", "assessment_type"],
        unique=True,
        postgresql_where=sa.text(
            "owner_id IS NOT NULL AND subject_id IS NOT NULL "
            "AND assessment_type IN ('UTS', 'UAS', 'UAS_PRACTICE', 'PUNCTUALITY')"
        ),
    )


def downgrade() -> None:
    op.drop_index("uq_grade_owner_exam", table_name="student_grades")
    op.drop_index("uq_grade_shared_exam", table_name="student_grades")
    op.drop_constraint("ck_grade_uh_or_exam", "student_grades", type_="check")
    op.drop_constraint("ck_grade_assessment_type", "student_grades", type_="check")
    op.execute("DELETE FROM student_grades WHERE assessment_type = 'UAS_PRACTICE'")

    op.create_check_constraint(
        "ck_grade_assessment_type",
        "student_grades",
        "assessment_type IN ('UH', 'UTS', 'UAS', 'PUNCTUALITY')",
    )
    op.create_check_constraint(
        "ck_grade_uh_or_exam",
        "student_grades",
        "(assessment_type = 'UH' AND uh_number IS NOT NULL AND uh_number >= 1 AND uh_number <= 20) OR "
        "(assessment_type IN ('UTS', 'UAS', 'PUNCTUALITY') AND uh_number IS NULL)",
    )
    op.create_index(
        "uq_grade_shared_exam",
        "student_grades",
        ["student_id", "subject_id", "academic_year", "semester", "assessment_type"],
        unique=True,
        postgresql_where=sa.text(
            "owner_id IS NULL AND subject_id IS NOT NULL AND assessment_type IN ('UTS', 'UAS', 'PUNCTUALITY')"
        ),
    )
    op.create_index(
        "uq_grade_owner_exam",
        "student_grades",
        ["owner_id", "student_id", "subject_id", "academic_year", "semester", "assessment_type"],
        unique=True,
        postgresql_where=sa.text(
            "owner_id IS NOT NULL AND subject_id IS NOT NULL AND assessment_type IN ('UTS', 'UAS', 'PUNCTUALITY')"
        ),
    )

    op.drop_column("subject_assessment_configs", "uas_practice_enabled")
