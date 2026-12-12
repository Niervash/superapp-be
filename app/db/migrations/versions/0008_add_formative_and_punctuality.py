"""Add formative unit configs/grades, punctuality assessment type, and extended weights.

Revision ID: 0008_formative_punctuality
Revises: 0007_extend_grades_config
Create Date: 2026-12-12 11:05:00
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0008_formative_punctuality"
down_revision: Union[str, None] = "0007_extend_grades_config"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Extend subject_assessment_configs with unit_count, formative_weight, punctuality_weight
    op.drop_constraint("ck_assessment_config_weights", "subject_assessment_configs", type_="check")
    op.add_column(
        "subject_assessment_configs",
        sa.Column("unit_count", sa.Integer(), nullable=False, server_default="4"),
    )
    op.add_column(
        "subject_assessment_configs",
        sa.Column("formative_weight", sa.Integer(), nullable=True),
    )
    op.add_column(
        "subject_assessment_configs",
        sa.Column("punctuality_weight", sa.Integer(), nullable=True),
    )
    # Backfill existing configured weight rows so all 5 weights stay consistent
    op.execute(
        "UPDATE subject_assessment_configs "
        "SET formative_weight = 0, punctuality_weight = 0 "
        "WHERE uh_weight IS NOT NULL"
    )
    op.create_check_constraint(
        "ck_assessment_config_unit_count",
        "subject_assessment_configs",
        "unit_count >= 1 AND unit_count <= 20",
    )
    op.create_check_constraint(
        "ck_assessment_config_weights",
        "subject_assessment_configs",
        "(uh_weight IS NULL AND formative_weight IS NULL AND uts_weight IS NULL "
        "AND uas_weight IS NULL AND punctuality_weight IS NULL) OR "
        "(uh_weight IS NOT NULL AND formative_weight IS NOT NULL AND uts_weight IS NOT NULL "
        "AND uas_weight IS NOT NULL AND punctuality_weight IS NOT NULL "
        "AND uh_weight >= 0 AND formative_weight >= 0 AND uts_weight >= 0 "
        "AND uas_weight >= 0 AND punctuality_weight >= 0 "
        "AND (uh_weight + formative_weight + uts_weight + uas_weight + punctuality_weight) = 100)",
    )

    # 2. Extend student_grades to support PUNCTUALITY assessment_type
    op.drop_constraint("ck_grade_assessment_type", "student_grades", type_="check")
    op.drop_constraint("ck_grade_uh_or_exam", "student_grades", type_="check")
    op.drop_index("uq_grade_shared_exam", table_name="student_grades")
    op.drop_index("uq_grade_owner_exam", table_name="student_grades")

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

    # 3. Create subject_unit_configs
    op.create_table(
        "subject_unit_configs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "subject_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("subjects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("academic_year", sa.String(length=30), nullable=False, server_default="2026/2027"),
        sa.Column("semester", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("unit_number", sa.Integer(), nullable=False),
        sa.Column("formative_count", sa.Integer(), nullable=False, server_default="4"),
        sa.Column(
            "updated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("subject_id", "academic_year", "semester", "unit_number", name="uq_subject_unit_config"),
        sa.CheckConstraint("semester IN (1, 2)", name="ck_unit_config_semester"),
        sa.CheckConstraint("unit_number >= 1 AND unit_number <= 20", name="ck_unit_config_unit_number"),
        sa.CheckConstraint("formative_count >= 1 AND formative_count <= 20", name="ck_unit_config_formative_count"),
    )
    op.create_index("ix_subject_unit_configs_subject_id", "subject_unit_configs", ["subject_id"], unique=False)

    # 4. Create student_formative_grades
    op.create_table(
        "student_formative_grades",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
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
        sa.Column(
            "subject_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("subjects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("academic_year", sa.String(length=30), nullable=False, server_default="2026/2027"),
        sa.Column("semester", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("unit_number", sa.Integer(), nullable=False),
        sa.Column("formative_number", sa.Integer(), nullable=False),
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
        sa.CheckConstraint("semester IN (1, 2)", name="ck_formative_semester"),
        sa.CheckConstraint("unit_number >= 1 AND unit_number <= 20", name="ck_formative_unit_number"),
        sa.CheckConstraint("formative_number >= 1 AND formative_number <= 20", name="ck_formative_number"),
        sa.CheckConstraint("score IS NULL OR (score >= 0 AND score <= 100)", name="ck_formative_score_range"),
    )
    op.create_index("ix_student_formative_grades_owner_id", "student_formative_grades", ["owner_id"], unique=False)
    op.create_index("ix_student_formative_grades_student_id", "student_formative_grades", ["student_id"], unique=False)
    op.create_index(
        "ix_student_formative_grades_classroom_id", "student_formative_grades", ["classroom_id"], unique=False
    )
    op.create_index("ix_student_formative_grades_subject_id", "student_formative_grades", ["subject_id"], unique=False)
    op.create_index(
        "ix_student_formative_grades_academic_year", "student_formative_grades", ["academic_year"], unique=False
    )
    op.create_index(
        "uq_formative_shared",
        "student_formative_grades",
        ["student_id", "subject_id", "academic_year", "semester", "unit_number", "formative_number"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NULL"),
    )
    op.create_index(
        "uq_formative_owner",
        "student_formative_grades",
        ["owner_id", "student_id", "subject_id", "academic_year", "semester", "unit_number", "formative_number"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_formative_owner", table_name="student_formative_grades")
    op.drop_index("uq_formative_shared", table_name="student_formative_grades")
    op.drop_index("ix_student_formative_grades_academic_year", table_name="student_formative_grades")
    op.drop_index("ix_student_formative_grades_subject_id", table_name="student_formative_grades")
    op.drop_index("ix_student_formative_grades_classroom_id", table_name="student_formative_grades")
    op.drop_index("ix_student_formative_grades_student_id", table_name="student_formative_grades")
    op.drop_index("ix_student_formative_grades_owner_id", table_name="student_formative_grades")
    op.drop_table("student_formative_grades")

    op.drop_index("ix_subject_unit_configs_subject_id", table_name="subject_unit_configs")
    op.drop_table("subject_unit_configs")

    op.drop_index("uq_grade_owner_exam", table_name="student_grades")
    op.drop_index("uq_grade_shared_exam", table_name="student_grades")
    op.drop_constraint("ck_grade_uh_or_exam", "student_grades", type_="check")
    op.drop_constraint("ck_grade_assessment_type", "student_grades", type_="check")
    op.execute("DELETE FROM student_grades WHERE assessment_type = 'PUNCTUALITY'")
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

    op.drop_constraint("ck_assessment_config_weights", "subject_assessment_configs", type_="check")
    op.drop_constraint("ck_assessment_config_unit_count", "subject_assessment_configs", type_="check")
    op.drop_column("subject_assessment_configs", "punctuality_weight")
    op.drop_column("subject_assessment_configs", "formative_weight")
    op.drop_column("subject_assessment_configs", "unit_count")
    op.create_check_constraint(
        "ck_assessment_config_weights",
        "subject_assessment_configs",
        "(uh_weight IS NULL AND uts_weight IS NULL AND uas_weight IS NULL) OR "
        "(uh_weight IS NOT NULL AND uts_weight IS NOT NULL AND uas_weight IS NOT NULL "
        "AND uh_weight >= 0 AND uts_weight >= 0 AND uas_weight >= 0 "
        "AND (uh_weight + uts_weight + uas_weight) = 100)",
    )
