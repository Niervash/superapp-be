"""Add owner_id to student_grades for per-user isolation of 'pengguna' role.

Revision ID: 0003_add_grade_owner_id
Revises: 0002_add_student_grades
Create Date: 2026-12-02 12:55:00
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0003_add_grade_owner_id"
down_revision: Union[str, None] = "0002_add_student_grades"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "student_grades",
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index("ix_student_grades_owner_id", "student_grades", ["owner_id"], unique=False)
    op.drop_constraint("uq_grade_student_uh", "student_grades", type_="unique")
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


def downgrade() -> None:
    op.drop_index("uq_grade_owner_student_uh", table_name="student_grades")
    op.drop_index("uq_grade_shared_student_uh", table_name="student_grades")
    op.create_unique_constraint("uq_grade_student_uh", "student_grades", ["student_id", "uh_number"])
    op.drop_index("ix_student_grades_owner_id", table_name="student_grades")
    op.drop_column("student_grades", "owner_id")
