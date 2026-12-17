from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.arsip_surat.models import ArsipSurat
from app.modules.arsip_surat.schemas import ArsipSuratOut


def normalize_letter_number(value: str) -> str:
    return " ".join(value.strip().split()).lower()


def to_arsip_out(surat: ArsipSurat) -> ArsipSuratOut:
    return ArsipSuratOut(
        id=surat.id,
        letter_number=surat.letter_number,
        letter_date=surat.letter_date,
        subject=surat.subject,
        status=surat.status,
        document_access=surat.document_access,
        has_document=bool(surat.document_storage_name),
        document_original_name=surat.document_original_name,
        document_content_type=surat.document_content_type,
        document_size=surat.document_size,
        issued_at=surat.issued_at,
        created_at=surat.created_at,
        updated_at=surat.updated_at,
    )


def latest_published_statement(*, public_to_all_teachers: bool):
    stmt = (
        select(ArsipSurat)
        .where(ArsipSurat.status == "Diterbitkan")
        .order_by(
            ArsipSurat.letter_date.desc(),
            ArsipSurat.issued_at.desc().nullslast(),
            ArsipSurat.created_at.desc(),
        )
        .limit(1)
    )
    if public_to_all_teachers:
        stmt = stmt.where(ArsipSurat.document_access == "semua_guru")
    return stmt


def get_latest_published(
    db: Session, *, public_to_all_teachers: bool
) -> ArsipSurat | None:
    return db.scalar(latest_published_statement(public_to_all_teachers=public_to_all_teachers))
