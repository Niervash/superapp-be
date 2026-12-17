import uuid
from datetime import UTC, datetime
from decimal import Decimal
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class SaranaSubmission(Base):
    """Public teacher submission for school facilities and infrastructure requests."""

    __tablename__ = "sarana_submissions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('Diajukan', 'Diproses', 'Disetujui', 'Ditolak')",
            name="ck_sarana_submission_status",
        ),
        CheckConstraint("total_amount > 0", name="ck_sarana_submission_total"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    receipt_number: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    teacher_name: Mapped[str] = mapped_column(String(150), nullable=False)
    education_level_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("education_levels.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    subject: Mapped[str] = mapped_column(String(120), nullable=False)
    classroom: Mapped[str] = mapped_column(String(120), nullable=False)
    submission_month: Mapped[str] = mapped_column(String(7), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="Diajukan")
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)

    education_level = relationship("EducationLevel")
    items: Mapped[list["SaranaSubmissionItem"]] = relationship(
        back_populates="submission",
        cascade="all, delete-orphan",
        order_by="SaranaSubmissionItem.line_number",
    )


class SaranaSubmissionItem(Base):
    """Line item for a facilities submission; totals are derived from price and quantity."""

    __tablename__ = "sarana_submission_items"
    __table_args__ = (
        CheckConstraint("line_number >= 1", name="ck_sarana_item_line_number"),
        CheckConstraint("unit_price > 0", name="ck_sarana_item_unit_price"),
        CheckConstraint("quantity > 0", name="ck_sarana_item_quantity"),
        CheckConstraint("line_total > 0", name="ck_sarana_item_line_total"),
        UniqueConstraint("submission_id", "line_number", name="uq_sarana_item_submission_line"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    submission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sarana_submissions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    item_name: Mapped[str] = mapped_column(String(150), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)

    submission: Mapped[SaranaSubmission] = relationship(back_populates="items")
