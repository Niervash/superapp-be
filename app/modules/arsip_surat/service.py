from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.modules.arsip_surat.models import (
    ARSIP_CLASSIFICATIONS,
    ARSIP_JENJANG_OPTIONS,
    DEFAULT_NUMBER_FORMAT,
    JENJANG_DEFAULTS,
    ArsipCategory,
    ArsipJenjangSetting,
    ArsipSurat,
)
from app.modules.arsip_surat.schemas import (
    ArsipCategoryOut,
    ArsipJenjangSettingOut,
    ArsipSuratOut,
    PublicArsipSuratOut,
)


def normalize_letter_number(value: str) -> str:
    return " ".join(value.strip().split()).lower()


def is_jenjang_configured(setting: ArsipJenjangSetting) -> bool:
    return bool(
        setting.number_format.strip()
        and setting.jenjang_code.strip()
        and setting.school_code.strip()
        and setting.location.strip()
    )


def to_arsip_out(surat: ArsipSurat) -> ArsipSuratOut:
    category = surat.category
    classification_label = (
        ARSIP_CLASSIFICATIONS.get(surat.classification)
        if surat.classification
        else None
    )
    return ArsipSuratOut(
        id=surat.id,
        letter_number=surat.letter_number,
        category_id=surat.category_id,
        category_name=category.name if category else None,
        category_code=category.code if category else None,
        jenjang=surat.jenjang,
        classification=surat.classification,
        classification_label=classification_label,
        letter_date=surat.letter_date,
        subject=surat.subject,
        status=surat.status,
        document_access=surat.document_access,
        public_visible=surat.public_visible,
        has_document=bool(surat.document_storage_name),
        document_original_name=surat.document_original_name,
        document_content_type=surat.document_content_type,
        document_size=surat.document_size,
        issued_at=surat.issued_at,
        created_at=surat.created_at,
        updated_at=surat.updated_at,
    )


def to_public_arsip_out(surat: ArsipSurat) -> PublicArsipSuratOut:
    category = surat.category
    return PublicArsipSuratOut(
        letter_number=surat.letter_number,
        letter_date=surat.letter_date,
        subject=surat.subject,
        category_name=category.name if category else None,
        category_code=category.code if category else None,
        jenjang=surat.jenjang,
        classification=surat.classification,
        classification_label=(
            ARSIP_CLASSIFICATIONS.get(surat.classification)
            if surat.classification
            else None
        ),
        status=surat.status,
    )


def to_category_out(category: ArsipCategory) -> ArsipCategoryOut:
    return ArsipCategoryOut(
        id=category.id,
        name=category.name,
        code=category.code,
        number_format=category.number_format,
        active=category.active,
        created_at=category.created_at,
        updated_at=category.updated_at,
    )


def to_jenjang_out(setting: ArsipJenjangSetting) -> ArsipJenjangSettingOut:
    return ArsipJenjangSettingOut(
        jenjang=setting.jenjang,
        jenjang_code=setting.jenjang_code,
        school_code=setting.school_code,
        location=setting.location,
        number_format=setting.number_format,
        configured=is_jenjang_configured(setting),
        updated_at=setting.updated_at,
    )


def ensure_jenjang_settings(
    db: Session, *, commit: bool = False
) -> list[ArsipJenjangSetting]:
    existing = {
        row.jenjang: row
        for row in db.scalars(select(ArsipJenjangSetting)).all()
    }
    missing = [jenjang for jenjang in ARSIP_JENJANG_OPTIONS if jenjang not in existing]
    if missing:
        now = datetime.now(UTC)
        rows = []
        for jenjang in missing:
            defaults = JENJANG_DEFAULTS[jenjang]
            rows.append(
                {
                    "jenjang": jenjang,
                    "jenjang_code": defaults["jenjang_code"],
                    "school_code": defaults["school_code"],
                    "location": defaults["location"],
                    "number_format": DEFAULT_NUMBER_FORMAT,
                    "updated_by_id": None,
                    "created_at": now,
                    "updated_at": now,
                }
            )
        db.execute(
            pg_insert(ArsipJenjangSetting)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["jenjang"])
        )
        if commit:
            db.commit()
        else:
            db.flush()
        existing = {
            row.jenjang: row
            for row in db.scalars(select(ArsipJenjangSetting)).all()
        }
    return [existing[jenjang] for jenjang in ARSIP_JENJANG_OPTIONS]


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
