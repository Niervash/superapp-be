"""Extend student_grades for semester/academic_year/UTS/UAS and add subject_assessment_configs.

Revision ID: 0007_extend_grades_config
Revises: 0006_add_subject_to_grades
Create Date: 2026-12-03 09:15:00
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0007_extend_grades_config"
down_revision: Union[str, None] = "0006_add_subject_to_grades"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "subject_assessment_configs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "subject_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("subjects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("academic_year", sa.String(length=30), nullable=False, server_default="2026/2027"),
        sa.Column("semester", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("uh_count", sa.Integer(), nullable=False, server_default="6"),
        sa.Column("uh_weight", sa.Integer(), nullable=True),
        sa.Column("uts_weight", sa.Integer(), nullable=True),
        sa.Column("uas_weight", sa.Integer(), nullable=True),
        sa.Column(
            "updated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("subject_id", "academic_year", "semester", name="uq_subject_assessment_config"),
        sa.CheckConstraint("semester IN (1, 2)", name="ck_assessment_config_semester"),
        sa.CheckConstraint("uh_count >= 1 AND uh_count <= 20", name="ck_assessment_config_uh_count"),
        sa.CheckConstraint(
            "(uh_weight IS NULL AND uts_weight IS NULL AND uas_weight IS NULL) OR "
            "(uh_weight IS NOT NULL AND uts_weight IS NOT NULL AND uas_weight IS NOT NULL "
            "AND uh_weight >= 0 AND uts_weight >= 0 AND uas_weight >= 0 "
            "AND (uh_weight + uts_weight + uas_weight) = 100)",
            name="ck_assessment_config_weights",
        ),
    )
    op.create_index(
        "ix_subject_assessment_configs_subject_id",
        "subject_assessment_configs",
        ["subject_id"],
        unique=False,
    )

    # Extend student_grades while preserving existing data
    op.add_column(
        "student_grades",
        sa.Column("academic_year", sa.String(length=30), nullable=False, server_default="2026/2027"),
    )
    op.add_column(
        "student_grades",
        sa.Column("semester", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "student_grades",
        sa.Column("assessment_type", sa.String(length=10), nullable=False, server_default="UH"),
    )
    op.alter_column("student_grades", "uh_number", existing_type=sa.Integer(), nullable=True)

    # Backfill academic_year from each student's classroom
    op.execute(
        """
        UPDATE student_grades sg
        SET academic_year = c.academic_year
        FROM classrooms c
        WHERE sg.classroom_id = c.id
        """
    )

    op.create_index("ix_student_grades_academic_year", "student_grades", ["academic_year"], unique=False)

    # Replace old UH-only constraints & unique indexes
    op.drop_constraint("ck_grade_uh_range", "student_grades", type_="check")
    op.create_check_constraint("ck_grade_semester", "student_grades", "semester IN (1, 2)")
    op.create_check_constraint(
        "ck_grade_assessment_type",
        "student_grades",
        "assessment_type IN ('UH', 'UTS', 'UAS')",
    )
    op.create_check_constraint(
        "ck_grade_uh_or_exam",
        "student_grades",
        "(assessment_type = 'UH' AND uh_number IS NOT NULL AND uh_number >= 1 AND uh_number <= 20) OR "
        "(assessment_type IN ('UTS', 'UAS') AND uh_number IS NULL)",
    )

    op.drop_index("uq_grade_owner_legacy_student_uh", table_name="student_grades")
    op.drop_index("uq_grade_shared_legacy_student_uh", table_name="student_grades")
    op.drop_index("uq_grade_owner_student_subject_uh", table_name="student_grades")
    op.drop_index("uq_grade_shared_student_subject_uh", table_name="student_grades")

    op.create_index(
        "uq_grade_shared_uh",
        "student_grades",
        ["student_id", "subject_id", "academic_year", "semester", "uh_number"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NULL AND subject_id IS NOT NULL AND assessment_type = 'UH'"),
    )
    op.create_index(
        "uq_grade_owner_uh",
        "student_grades",
        ["owner_id", "student_id", "subject_id", "academic_year", "semester", "uh_number"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NOT NULL AND subject_id IS NOT NULL AND assessment_type = 'UH'"),
    )
    op.create_index(
        "uq_grade_shared_exam",
        "student_grades",
        ["student_id", "subject_id", "academic_year", "semester", "assessment_type"],
        unique=True,
        postgresql_where=sa.text(
            "owner_id IS NULL AND subject_id IS NOT NULL AND assessment_type IN ('UTS', 'UAS')"
        ),
    )
    op.create_index(
        "uq_grade_owner_exam",
        "student_grades",
        ["owner_id", "student_id", "subject_id", "academic_year", "semester", "assessment_type"],
        unique=True,
        postgresql_where=sa.text(
            "owner_id IS NOT NULL AND subject_id IS NOT NULL AND assessment_type IN ('UTS', 'UAS')"
        ),
    )
    op.create_index(
        "uq_grade_shared_legacy_uh",
        "student_grades",
        ["student_id", "academic_year", "semester", "uh_number"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NULL AND subject_id IS NULL AND assessment_type = 'UH'"),
    )
    op.create_index(
        "uq_grade_owner_legacy_uh",
        "student_grades",
        ["owner_id", "student_id", "academic_year", "semester", "uh_number"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NOT NULL AND subject_id IS NULL AND assessment_type = 'UH'"),
    )


def downgrade() -> None:
    op.drop_index("uq_grade_owner_legacy_uh", table_name="student_grades")
    op.drop_index("uq_grade_shared_legacy_uh", table_name="student_grades")
    op.drop_index("uq_grade_owner_exam", table_name="student_grades")
    op.drop_index("uq_grade_shared_exam", table_name="student_grades")
    op.drop_index("uq_grade_owner_uh", table_name="student_grades")
    op.drop_index("uq_grade_shared_uh", table_name="student_grades")

    op.drop_constraint("ck_grade_uh_or_exam", "student_grades", type_="check")
    op.drop_constraint("ck_grade_assessment_type", "student_grades", type_="check")
    op.drop_constraint("ck_grade_semester", "student_grades", type_="check")

    op.execute("DELETE FROM student_grades WHERE assessment_type != 'UH' OR uh_number > 6")
    op.alter_column("student_grades", "uh_number", existing_type=sa.Integer(), nullable=False)
    op.create_check_constraint("ck_grade_uh_range", "student_grades", "uh_number >= 1 AND uh_number <= 6")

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

    op.drop_index("ix_student_grades_academic_year", table_name="student_grades")
    op.drop_column("student_grades", "assessment_type")
    op.drop_column("student_grades", "semester")
    op.drop_column("student_grades", "academic_year")

    op.drop_index("ix_subject_assessment_configs_subject_id", table_name="subject_assessment_configs")
    op.drop_table("subject_assessment_configs")
