"""Add education levels, subjects, classroom level mapping, and teacher assignments.

Revision ID: 0005_add_teaching_management
Revises: 0004_add_attendance_owner_id
Create Date: 2026-12-02 14:45:00
"""
from typing import Sequence, Union
import uuid
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0005_add_teaching_management"
down_revision: Union[str, None] = "0004_add_attendance_owner_id"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "education_levels",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("min_grade", sa.Integer(), nullable=False),
        sa.Column("max_grade", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("min_grade >= 1 AND max_grade >= min_grade", name="ck_education_level_grade_range"),
        sa.UniqueConstraint("code", name="uq_education_levels_code"),
    )
    op.create_index("ix_education_levels_code", "education_levels", ["code"], unique=True)

    # Seed default SD and SMP education levels
    education_levels_table = sa.table(
        "education_levels",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String),
        sa.column("name", sa.String),
        sa.column("min_grade", sa.Integer),
        sa.column("max_grade", sa.Integer),
        sa.column("active", sa.Boolean),
    )
    op.bulk_insert(
        education_levels_table,
        [
            {
                "id": uuid.uuid4(),
                "code": "SD",
                "name": "Sekolah Dasar",
                "min_grade": 1,
                "max_grade": 6,
                "active": True,
            },
            {
                "id": uuid.uuid4(),
                "code": "SMP",
                "name": "Sekolah Menengah Pertama",
                "min_grade": 7,
                "max_grade": 9,
                "active": True,
            },
        ],
    )

    op.add_column(
        "classrooms",
        sa.Column(
            "education_level_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("education_levels.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column("classrooms", sa.Column("grade_level", sa.Integer(), nullable=True))
    op.create_index("ix_classrooms_education_level_id", "classrooms", ["education_level_id"], unique=False)

    op.create_table(
        "subjects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("code", sa.String(length=30), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("name_normalized", sa.String(length=120), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("code", name="uq_subjects_code"),
    )
    op.create_index("ix_subjects_name_normalized", "subjects", ["name_normalized"], unique=True)

    op.create_table(
        "teacher_assignments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "teacher_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "education_level_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("education_levels.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("academic_year", sa.String(length=30), nullable=False, server_default="2026/2027"),
        sa.Column("notes", sa.String(length=255), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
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
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("teacher_id", "education_level_id", "academic_year", name="uq_teacher_level_year"),
    )
    op.create_index("ix_teacher_assignments_teacher_id", "teacher_assignments", ["teacher_id"], unique=False)
    op.create_index(
        "ix_teacher_assignments_education_level_id", "teacher_assignments", ["education_level_id"], unique=False
    )
    op.create_index("ix_teacher_assignments_academic_year", "teacher_assignments", ["academic_year"], unique=False)

    op.create_table(
        "teacher_assignment_classrooms",
        sa.Column(
            "assignment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("teacher_assignments.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "classroom_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("classrooms.id", ondelete="RESTRICT"),
            primary_key=True,
            nullable=False,
        ),
    )

    op.create_table(
        "teacher_assignment_subjects",
        sa.Column(
            "assignment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("teacher_assignments.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "subject_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("subjects.id", ondelete="RESTRICT"),
            primary_key=True,
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("teacher_assignment_subjects")
    op.drop_table("teacher_assignment_classrooms")
    op.drop_index("ix_teacher_assignments_academic_year", table_name="teacher_assignments")
    op.drop_index("ix_teacher_assignments_education_level_id", table_name="teacher_assignments")
    op.drop_index("ix_teacher_assignments_teacher_id", table_name="teacher_assignments")
    op.drop_table("teacher_assignments")
    op.drop_index("ix_subjects_name_normalized", table_name="subjects")
    op.drop_table("subjects")
    op.drop_index("ix_classrooms_education_level_id", table_name="classrooms")
    op.drop_column("classrooms", "grade_level")
    op.drop_column("classrooms", "education_level_id")
    op.drop_index("ix_education_levels_code", table_name="education_levels")
    op.drop_table("education_levels")
