import uuid
from datetime import UTC, date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    String,
    false,
    true,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.modules.auth.models import User

ARSIP_STATUSES = ("Draft", "Diterbitkan", "Dibatalkan", "Tidak Terpakai")
ARSIP_ACCESS_OPTIONS = ("semua_guru", "hanya_tu")
ARSIP_JENJANG_OPTIONS = ("SD", "SMP", "SMA")
ARSIP_CLASSIFICATIONS = {
    "A": "Internal",
    "B": "Eksternal",
    "C": "Istimewa",
}
DEFAULT_NUMBER_FORMAT = (
    "{nomor:3}/{kode_sekolah}-{jenjang}.{lokasi}/{kode_kategori}/{bulan_romawi}/{tahun}"
)
JENJANG_DEFAULTS = {
    "SD": {"jenjang_code": "SD", "school_code": "", "location": ""},
    "SMP": {"jenjang_code": "SMP", "school_code": "GGS", "location": "Palu"},
    "SMA": {"jenjang_code": "SMA", "school_code": "", "location": ""},
}


def jenjang_counter_scope(jenjang: str) -> str:
    return f"JENJANG:{jenjang}"


class ArsipCategory(Base):
    """TU-managed letter category with an editable numbering template."""

    __tablename__ = "arsip_surat_categories"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    code_normalized: Mapped[str] = mapped_column(
        String(30), unique=True, index=True, nullable=False
    )
    number_format: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )

    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    updated_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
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

    created_by: Mapped[User] = relationship("User", foreign_keys=[created_by_id])
    updated_by: Mapped[User] = relationship("User", foreign_keys=[updated_by_id])


class ArsipJenjangSetting(Base):
    """TU-managed numbering profile and template per education level."""

    __tablename__ = "arsip_surat_jenjang_settings"

    jenjang: Mapped[str] = mapped_column(String(10), primary_key=True)
    jenjang_code: Mapped[str] = mapped_column(String(30), nullable=False, default="")
    school_code: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    location: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    number_format: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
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

    updated_by: Mapped[User | None] = relationship("User", foreign_keys=[updated_by_id])


class ArsipSuratCounter(Base):
    """Atomic per-jenjang sequence counter for automatically generated letter numbers."""

    __tablename__ = "arsip_surat_counters"

    scope: Mapped[str] = mapped_column(String(30), primary_key=True)
    last_number: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class ArsipSurat(Base):
    """Archived letter with generated unique number, category, and protected document."""

    __tablename__ = "arsip_surat"
    __table_args__ = (
        CheckConstraint(
            "status IN ('Draft', 'Diterbitkan', 'Dibatalkan', 'Tidak Terpakai')",
            name="ck_arsip_surat_status",
        ),
        CheckConstraint(
            "document_access IN ('semua_guru', 'hanya_tu')",
            name="ck_arsip_surat_access",
        ),
        CheckConstraint(
            "jenjang IS NULL OR jenjang IN ('SD', 'SMP', 'SMA')",
            name="ck_arsip_surat_jenjang",
        ),
        CheckConstraint(
            "classification IS NULL OR classification IN ('A', 'B', 'C')",
            name="ck_arsip_surat_classification",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    letter_number: Mapped[str] = mapped_column(String(120), nullable=False)
    number_normalized: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("arsip_surat_categories.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    jenjang: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    classification: Mapped[str | None] = mapped_column(String(1), nullable=True, index=True)
    letter_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="Draft", index=True)
    document_access: Mapped[str] = mapped_column(
        String(20), nullable=False, default="hanya_tu"
    )
    public_visible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    document_storage_name: Mapped[str | None] = mapped_column(
        String(255), unique=True, nullable=True
    )
    document_original_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    document_content_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    document_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    updated_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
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

    category: Mapped[ArsipCategory | None] = relationship("ArsipCategory", lazy="joined")
    created_by: Mapped[User] = relationship("User", foreign_keys=[created_by_id])
    updated_by: Mapped[User] = relationship("User", foreign_keys=[updated_by_id])
