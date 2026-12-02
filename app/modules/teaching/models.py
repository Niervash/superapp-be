import uuid
from datetime import UTC, datetime
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Table,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


teacher_assignment_classrooms = Table(
    "teacher_assignment_classrooms",
    Base.metadata,
    Column(
        "assignment_id",
        UUID(as_uuid=True),
        ForeignKey("teacher_assignments.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "classroom_id",
        UUID(as_uuid=True),
        ForeignKey("classrooms.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
)

teacher_assignment_subjects = Table(
    "teacher_assignment_subjects",
    Base.metadata,
    Column(
        "assignment_id",
        UUID(as_uuid=True),
        ForeignKey("teacher_assignments.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "subject_id",
        UUID(as_uuid=True),
        ForeignKey("subjects.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
)


class EducationLevel(Base):
    """Education level / jenjang (e.g. SD 1-6, SMP 7-9)."""

    __tablename__ = "education_levels"
    __table_args__ = (
        CheckConstraint("min_grade >= 1 AND max_grade >= min_grade", name="ck_education_level_grade_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    min_grade: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    max_grade: Mapped[int] = mapped_column(Integer, nullable=False, default=6)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class Subject(Base):
    """Reusable subject / mata pelajaran master record."""

    __tablename__ = "subjects"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str | None] = mapped_column(String(30), unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    name_normalized: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class TeacherAssignment(Base):
    """Assignment of a teacher ('pengguna' user) to 1+ classrooms and 1+ subjects per jenjang & academic year."""

    __tablename__ = "teacher_assignments"
    __table_args__ = (
        UniqueConstraint(
            "teacher_id",
            "education_level_id",
            "academic_year",
            name="uq_teacher_level_year",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    teacher_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    education_level_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("education_levels.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    academic_year: Mapped[str] = mapped_column(String(30), index=True, nullable=False, default="2026/2027")
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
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

    teacher = relationship("User", foreign_keys=[teacher_id])
    education_level = relationship("EducationLevel")
    classrooms = relationship("Classroom", secondary=teacher_assignment_classrooms, order_by="Classroom.name")
    subjects = relationship("Subject", secondary=teacher_assignment_subjects, order_by="Subject.name")
