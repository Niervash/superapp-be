import uuid
from datetime import UTC, datetime
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class SubjectAssessmentConfig(Base):
    """Per-subject, academic year, and semester assessment configuration (UH count & optional weights)."""

    __tablename__ = "subject_assessment_configs"
    __table_args__ = (
        UniqueConstraint("subject_id", "academic_year", "semester", name="uq_subject_assessment_config"),
        CheckConstraint("semester IN (1, 2)", name="ck_assessment_config_semester"),
        CheckConstraint("uh_count >= 1 AND uh_count <= 20", name="ck_assessment_config_uh_count"),
        CheckConstraint(
            "(uh_weight IS NULL AND uts_weight IS NULL AND uas_weight IS NULL) OR "
            "(uh_weight IS NOT NULL AND uts_weight IS NOT NULL AND uas_weight IS NOT NULL "
            "AND uh_weight >= 0 AND uts_weight >= 0 AND uas_weight >= 0 "
            "AND (uh_weight + uts_weight + uas_weight) = 100)",
            name="ck_assessment_config_weights",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    subject_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subjects.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    academic_year: Mapped[str] = mapped_column(String(30), nullable=False, default="2026/2027")
    semester: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    uh_count: Mapped[int] = mapped_column(Integer, nullable=False, default=6)
    uh_weight: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uts_weight: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uas_weight: Mapped[int | None] = mapped_column(Integer, nullable=True)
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


class StudentGrade(Base):
    """Assessment score (UH 1..N, UTS, UAS) per student, subject, academic year, and semester.

    owner_id is NULL for shared (admin/petugas) grades and set to user.id for isolated 'pengguna' grades.
    subject_id is nullable only for legacy rows created before subject separation.
    """

    __tablename__ = "student_grades"
    __table_args__ = (
        Index(
            "uq_grade_shared_uh",
            "student_id",
            "subject_id",
            "academic_year",
            "semester",
            "uh_number",
            unique=True,
            postgresql_where=text("owner_id IS NULL AND subject_id IS NOT NULL AND assessment_type = 'UH'"),
        ),
        Index(
            "uq_grade_owner_uh",
            "owner_id",
            "student_id",
            "subject_id",
            "academic_year",
            "semester",
            "uh_number",
            unique=True,
            postgresql_where=text("owner_id IS NOT NULL AND subject_id IS NOT NULL AND assessment_type = 'UH'"),
        ),
        Index(
            "uq_grade_shared_exam",
            "student_id",
            "subject_id",
            "academic_year",
            "semester",
            "assessment_type",
            unique=True,
            postgresql_where=text(
                "owner_id IS NULL AND subject_id IS NOT NULL AND assessment_type IN ('UTS', 'UAS')"
            ),
        ),
        Index(
            "uq_grade_owner_exam",
            "owner_id",
            "student_id",
            "subject_id",
            "academic_year",
            "semester",
            "assessment_type",
            unique=True,
            postgresql_where=text(
                "owner_id IS NOT NULL AND subject_id IS NOT NULL AND assessment_type IN ('UTS', 'UAS')"
            ),
        ),
        Index(
            "uq_grade_shared_legacy_uh",
            "student_id",
            "academic_year",
            "semester",
            "uh_number",
            unique=True,
            postgresql_where=text("owner_id IS NULL AND subject_id IS NULL AND assessment_type = 'UH'"),
        ),
        Index(
            "uq_grade_owner_legacy_uh",
            "owner_id",
            "student_id",
            "academic_year",
            "semester",
            "uh_number",
            unique=True,
            postgresql_where=text("owner_id IS NOT NULL AND subject_id IS NULL AND assessment_type = 'UH'"),
        ),
        CheckConstraint("semester IN (1, 2)", name="ck_grade_semester"),
        CheckConstraint("assessment_type IN ('UH', 'UTS', 'UAS')", name="ck_grade_assessment_type"),
        CheckConstraint(
            "(assessment_type = 'UH' AND uh_number IS NOT NULL AND uh_number >= 1 AND uh_number <= 20) OR "
            "(assessment_type IN ('UTS', 'UAS') AND uh_number IS NULL)",
            name="ck_grade_uh_or_exam",
        ),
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
    academic_year: Mapped[str] = mapped_column(String(30), index=True, nullable=False, default="2026/2027")
    semester: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    assessment_type: Mapped[str] = mapped_column(String(10), nullable=False, default="UH")
    uh_number: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1..20 for UH, NULL for UTS/UAS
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
