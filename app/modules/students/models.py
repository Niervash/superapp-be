import uuid
from datetime import UTC, datetime
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Classroom(Base):
    """Class or student group (e.g. Primary 1 Sweden)."""

    __tablename__ = "classrooms"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    homeroom_teacher: Mapped[str | None] = mapped_column(String(150), nullable=True)
    academic_year: Mapped[str] = mapped_column(String(30), nullable=False, default="2026/2027")
    education_level_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("education_levels.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    grade_level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    education_level = relationship("EducationLevel")
    students: Mapped[list["Student"]] = relationship(back_populates="classroom")


class Student(Base):
    """Student record without mandatory NIS/external_id; deduplicated by (classroom_id, name_normalized)."""

    __tablename__ = "students"
    __table_args__ = (
        UniqueConstraint("classroom_id", "name_normalized", name="uq_student_classroom_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    name_normalized: Mapped[str] = mapped_column(String(160), index=True, nullable=False)
    classroom_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("classrooms.id", ondelete="RESTRICT"), index=True, nullable=False
    )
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

    classroom: Mapped[Classroom] = relationship(back_populates="students")
