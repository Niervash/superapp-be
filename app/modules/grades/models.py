import uuid
from datetime import UTC, datetime
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class StudentGrade(Base):
    """Daily quiz (Ulangan Harian 1-6) score per student & subject; null/absent row means not yet graded.

    owner_id is NULL for shared (admin/petugas) grades and set to user.id for isolated 'pengguna' grades.
    subject_id is nullable only for legacy rows created before subject separation.
    """

    __tablename__ = "student_grades"
    __table_args__ = (
        Index(
            "uq_grade_shared_student_subject_uh",
            "student_id",
            "subject_id",
            "uh_number",
            unique=True,
            postgresql_where=text("owner_id IS NULL AND subject_id IS NOT NULL"),
        ),
        Index(
            "uq_grade_owner_student_subject_uh",
            "owner_id",
            "student_id",
            "subject_id",
            "uh_number",
            unique=True,
            postgresql_where=text("owner_id IS NOT NULL AND subject_id IS NOT NULL"),
        ),
        Index(
            "uq_grade_shared_legacy_student_uh",
            "student_id",
            "uh_number",
            unique=True,
            postgresql_where=text("owner_id IS NULL AND subject_id IS NULL"),
        ),
        Index(
            "uq_grade_owner_legacy_student_uh",
            "owner_id",
            "student_id",
            "uh_number",
            unique=True,
            postgresql_where=text("owner_id IS NOT NULL AND subject_id IS NULL"),
        ),
        CheckConstraint("uh_number >= 1 AND uh_number <= 6", name="ck_grade_uh_range"),
        CheckConstraint("score IS NULL OR (score >= 0 AND score <= 100)", name="ck_grade_score_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True, nullable=True
    )
    student_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("students.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    classroom_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("classrooms.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    subject_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subjects.id", ondelete="RESTRICT"), index=True, nullable=True
    )
    uh_number: Mapped[int] = mapped_column(Integer, nullable=False)  # 1..6
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 0..100 or NULL if unfilled
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    updated_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    subject = relationship("Subject")
