"""Add per-jenjang numbering settings and letter classification/jenjang fields.

Revision ID: 0014_arsip_jenjang_classification
Revises: 0013_arsip_categories_numbering
Create Date: 2026-12-17 18:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0014_arsip_jenjang_classification"
down_revision: Union[str, None] = "0013_arsip_categories_numbering"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_NUMBER_FORMAT = (
    "{nomor:3}/{kode_sekolah}-{jenjang}.{lokasi}/{kode_kategori}/{bulan_romawi}/{tahun}"
)


def upgrade() -> None:
    op.create_table(
        "arsip_surat_jenjang_settings",
        sa.Column("jenjang", sa.String(length=10), primary_key=True, nullable=False),
        sa.Column("jenjang_code", sa.String(length=30), nullable=False, server_default=""),
        sa.Column("school_code", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("location", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("number_format", sa.String(length=120), nullable=False, server_default=""),
        sa.Column(
            "updated_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    settings_table = sa.table(
        "arsip_surat_jenjang_settings",
        sa.column("jenjang", sa.String(length=10)),
        sa.column("jenjang_code", sa.String(length=30)),
        sa.column("school_code", sa.String(length=50)),
        sa.column("location", sa.String(length=100)),
        sa.column("number_format", sa.String(length=120)),
    )
    op.bulk_insert(
        settings_table,
        [
            {
                "jenjang": "SD",
                "jenjang_code": "SD",
                "school_code": "",
                "location": "",
                "number_format": DEFAULT_NUMBER_FORMAT,
            },
            {
                "jenjang": "SMP",
                "jenjang_code": "SMP",
                "school_code": "GGS",
                "location": "Palu",
                "number_format": DEFAULT_NUMBER_FORMAT,
            },
            {
                "jenjang": "SMA",
                "jenjang_code": "SMA",
                "school_code": "",
                "location": "",
                "number_format": DEFAULT_NUMBER_FORMAT,
            },
        ],
    )

    op.add_column(
        "arsip_surat",
        sa.Column("jenjang", sa.String(length=10), nullable=True),
    )
    op.add_column(
        "arsip_surat",
        sa.Column("classification", sa.String(length=1), nullable=True),
    )
    op.create_index("ix_arsip_surat_jenjang", "arsip_surat", ["jenjang"], unique=False)
    op.create_index(
        "ix_arsip_surat_classification",
        "arsip_surat",
        ["classification"],
        unique=False,
    )
    op.create_check_constraint(
        "ck_arsip_surat_jenjang",
        "arsip_surat",
        "jenjang IS NULL OR jenjang IN ('SD', 'SMP', 'SMA')",
    )
    op.create_check_constraint(
        "ck_arsip_surat_classification",
        "arsip_surat",
        "classification IS NULL OR classification IN ('A', 'B', 'C')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_arsip_surat_classification", "arsip_surat", type_="check")
    op.drop_constraint("ck_arsip_surat_jenjang", "arsip_surat", type_="check")
    op.drop_index("ix_arsip_surat_classification", table_name="arsip_surat")
    op.drop_index("ix_arsip_surat_jenjang", table_name="arsip_surat")
    op.drop_column("arsip_surat", "classification")
    op.drop_column("arsip_surat", "jenjang")
    op.drop_table("arsip_surat_jenjang_settings")
