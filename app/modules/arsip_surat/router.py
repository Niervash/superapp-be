import uuid
from datetime import UTC, date, datetime

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import require_roles
from app.modules.arsip_surat.models import (
    ArsipCategory,
    ArsipJenjangSetting,
    ArsipSurat,
)
from app.modules.arsip_surat.numbering import (
    NumberingError,
    preview_next_number,
    reserve_next_number,
    validate_category_code,
    validate_category_name,
    validate_format_part,
    validate_number_format,
)
from app.modules.arsip_surat.schemas import (
    ArsipCategoryCreate,
    ArsipCategoryOut,
    ArsipCategoryUpdate,
    ArsipJenjangSettingOut,
    ArsipJenjangSettingUpdate,
    ArsipStatus,
    ArsipSuratOut,
    Classification,
    DocumentAccess,
    Jenjang,
    NumberPreviewOut,
    NumberPreviewRequest,
    PublicArsipSuratOut,
)
from app.modules.arsip_surat.service import (
    ensure_jenjang_settings,
    get_latest_published,
    normalize_letter_number,
    to_arsip_out,
    to_category_out,
    to_jenjang_out,
    to_public_arsip_out,
)
from app.modules.arsip_surat.storage import (
    DocumentValidationError,
    delete_document,
    resolve_document_path,
    store_document,
)
from app.modules.auth.models import User

router = APIRouter(prefix="/arsip-surat", tags=["arsip-surat"])


def _raise_document_error(exc: DocumentValidationError):
    raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


def _raise_numbering_error(exc: NumberingError):
    raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


def _clean_required_text(value: str, field_label: str, max_length: int) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{field_label} wajib diisi.",
        )
    if len(cleaned) > max_length:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{field_label} maksimal {max_length} karakter.",
        )
    return cleaned


def _is_visible_to_teacher(surat: ArsipSurat) -> bool:
    return surat.status == "Diterbitkan" and surat.document_access == "semua_guru"


def _get_accessible_surat(
    db: Session, surat_id: uuid.UUID, current_user: User
) -> ArsipSurat:
    surat = db.get(ArsipSurat, surat_id)
    if not surat:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Arsip surat tidak ditemukan."
        )
    if current_user.role != "tu" and not _is_visible_to_teacher(surat):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Arsip surat tidak ditemukan."
        )
    return surat


def _get_category_or_404(db: Session, category_id: uuid.UUID) -> ArsipCategory:
    category = db.get(ArsipCategory, category_id)
    if not category:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Kategori surat tidak ditemukan."
        )
    return category


def _get_active_category_for_letter(
    db: Session, category_id: uuid.UUID
) -> ArsipCategory:
    category = db.scalar(
        select(ArsipCategory)
        .where(ArsipCategory.id == category_id)
        .with_for_update()
    )
    if not category:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Kategori surat tidak ditemukan."
        )
    if not category.active:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Kategori surat tidak aktif sehingga tidak dapat dipakai untuk surat baru.",
        )
    return category


def _get_jenjang_setting(
    db: Session, jenjang: str, *, commit_defaults: bool = False
) -> ArsipJenjangSetting:
    rows = ensure_jenjang_settings(db, commit=commit_defaults)
    for row in rows:
        if row.jenjang == jenjang:
            return row
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=f"Jenjang pendidikan {jenjang} tidak dikenal.",
    )


def _ensure_category_code_unique(
    db: Session,
    code_normalized: str,
    *,
    exclude_id: uuid.UUID | None = None,
) -> None:
    stmt = select(ArsipCategory.id).where(
        ArsipCategory.code_normalized == code_normalized
    )
    if exclude_id is not None:
        stmt = stmt.where(ArsipCategory.id != exclude_id)
    if db.scalar(stmt):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Kode kategori surat sudah digunakan. Gunakan kode lain.",
        )


@router.get("/categories", response_model=list[ArsipCategoryOut])
def list_categories(
    q: str | None = Query(default=None),
    active_filter: bool | None = Query(default=None, alias="active"),
    _: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    stmt = select(ArsipCategory).order_by(
        ArsipCategory.active.desc(), ArsipCategory.code.asc(), ArsipCategory.name.asc()
    )
    if active_filter is not None:
        stmt = stmt.where(ArsipCategory.active.is_(active_filter))
    if q and q.strip():
        pattern = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(ArsipCategory.name).like(pattern),
                func.lower(ArsipCategory.code).like(pattern),
            )
        )
    rows = list(db.scalars(stmt).all())
    return [to_category_out(category) for category in rows]


@router.post(
    "/categories", response_model=ArsipCategoryOut, status_code=status.HTTP_201_CREATED
)
def create_category(
    payload: ArsipCategoryCreate,
    current_user: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    try:
        name = validate_category_name(payload.name)
        code, code_normalized = validate_category_code(payload.code)
        number_format = (
            validate_number_format(payload.number_format)
            if payload.number_format.strip()
            else ""
        )
    except NumberingError as exc:
        _raise_numbering_error(exc)
    _ensure_category_code_unique(db, code_normalized)

    now = datetime.now(UTC)
    category = ArsipCategory(
        id=uuid.uuid4(),
        name=name,
        code=code,
        code_normalized=code_normalized,
        number_format=number_format,
        active=payload.active,
        created_by_id=current_user.id,
        updated_by_id=current_user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(category)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Kode kategori surat sudah digunakan. Gunakan kode lain.",
        ) from exc
    db.refresh(category)
    return to_category_out(category)


@router.get("/categories/{category_id}", response_model=ArsipCategoryOut)
def get_category(
    category_id: uuid.UUID,
    _: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    return to_category_out(_get_category_or_404(db, category_id))


@router.patch("/categories/{category_id}", response_model=ArsipCategoryOut)
def update_category(
    category_id: uuid.UUID,
    payload: ArsipCategoryUpdate,
    current_user: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    category = _get_category_or_404(db, category_id)
    try:
        if payload.name is not None:
            category.name = validate_category_name(payload.name)
        if payload.code is not None:
            code, code_normalized = validate_category_code(payload.code)
            if code_normalized != category.code_normalized:
                _ensure_category_code_unique(db, code_normalized, exclude_id=category.id)
            category.code = code
            category.code_normalized = code_normalized
        if payload.number_format is not None:
            category.number_format = validate_number_format(
                payload.number_format, allow_empty=True
            )
    except NumberingError as exc:
        _raise_numbering_error(exc)

    if payload.active is not None:
        category.active = payload.active
    now = datetime.now(UTC)
    category.updated_by_id = current_user.id
    category.updated_at = now
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Kode kategori surat sudah digunakan. Gunakan kode lain.",
        ) from exc
    db.refresh(category)
    return to_category_out(category)


@router.delete(
    "/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_category(
    category_id: uuid.UUID,
    _: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    category = _get_category_or_404(db, category_id)
    used = db.scalar(
        select(ArsipSurat.id)
        .where(ArsipSurat.category_id == category.id)
        .limit(1)
    )
    if used is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Kategori sudah dipakai arsip surat. Nonaktifkan kategori agar riwayat tetap utuh.",
        )
    db.delete(category)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Kategori sudah dipakai arsip surat. Nonaktifkan kategori agar riwayat tetap utuh.",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/jenjang", response_model=list[ArsipJenjangSettingOut])
def list_jenjang_settings(
    _: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    rows = ensure_jenjang_settings(db, commit=True)
    return [to_jenjang_out(row) for row in rows]


@router.patch("/jenjang/{jenjang}", response_model=ArsipJenjangSettingOut)
def update_jenjang_setting(
    jenjang: Jenjang,
    payload: ArsipJenjangSettingUpdate,
    current_user: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    setting = _get_jenjang_setting(db, jenjang)
    try:
        if payload.jenjang_code is not None:
            setting.jenjang_code = validate_format_part(
                payload.jenjang_code, "Kode jenjang", 30
            )
        if payload.school_code is not None:
            setting.school_code = validate_format_part(
                payload.school_code, "Kode sekolah", 50
            )
        if payload.location is not None:
            setting.location = validate_format_part(
                payload.location, "Lokasi", 100
            )
        if payload.number_format is not None:
            setting.number_format = validate_number_format(
                payload.number_format, allow_empty=True
            )
    except NumberingError as exc:
        _raise_numbering_error(exc)

    setting.updated_by_id = current_user.id
    setting.updated_at = datetime.now(UTC)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Pengaturan format jenjang gagal disimpan karena konflik data.",
        ) from exc
    db.refresh(setting)
    return to_jenjang_out(setting)


@router.post("/number-preview", response_model=NumberPreviewOut)
def preview_number(
    payload: NumberPreviewRequest,
    _: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    try:
        if payload.jenjang is None:
            raise NumberingError("Jenjang pendidikan wajib dipilih untuk pratinjau nomor.")
        if payload.category_id is not None:
            category = _get_category_or_404(db, payload.category_id)
            if not category.active:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Kategori surat tidak aktif sehingga tidak dapat dipakai untuk surat baru.",
                )
            code = category.code
            setting = _get_jenjang_setting(db, payload.jenjang)
            number_format = (
                validate_number_format(payload.number_format)
                if payload.number_format is not None
                else setting.number_format
            )
            jenjang_code = (
                payload.jenjang_code
                if payload.jenjang_code is not None
                else setting.jenjang_code
            )
            school_code = (
                payload.school_code
                if payload.school_code is not None
                else setting.school_code
            )
            location = (
                payload.location if payload.location is not None else setting.location
            )
        else:
            if payload.code is None or payload.number_format is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Sertakan category_id atau code dan number_format untuk pratinjau.",
                )
            code, _ = validate_category_code(payload.code)
            number_format = validate_number_format(payload.number_format)
            jenjang_code = (
                payload.jenjang_code
                if payload.jenjang_code is not None
                else payload.jenjang
            )
            school_code = payload.school_code or ""
            location = payload.location or ""
        if not number_format.strip():
            raise NumberingError(
                f"Format nomor surat untuk jenjang {payload.jenjang} belum diatur."
            )
        sequence, rendered = preview_next_number(
            db,
            jenjang=payload.jenjang,
            number_format=number_format,
            code=code,
            classification=payload.classification,
            letter_date=payload.letter_date,
            jenjang_code=jenjang_code,
            school_code=school_code,
            location=location,
        )
    except NumberingError as exc:
        _raise_numbering_error(exc)
    return NumberPreviewOut(preview=rendered, sequence=sequence)


@router.get("", response_model=list[ArsipSuratOut])
def list_arsip_surat(
    q: str | None = Query(default=None),
    number: str | None = Query(default=None),
    subject: str | None = Query(default=None),
    category_id: uuid.UUID | None = Query(default=None),
    jenjang: Jenjang | None = Query(default=None),
    classification: Classification | None = Query(default=None),
    year: int | None = Query(default=None, ge=1900, le=2100),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    status_filter: ArsipStatus | None = Query(default=None, alias="status"),
    document_access: DocumentAccess | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(require_roles("tu", "pengguna")),
    db: Session = Depends(get_db),
):
    """TU sees all archives; teachers only see issued letters allowed for all teachers."""
    if date_from and date_to and date_from > date_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Tanggal mulai tidak boleh melebihi tanggal akhir.",
        )

    stmt = (
        select(ArsipSurat)
        .order_by(
            ArsipSurat.letter_date.desc(),
            ArsipSurat.created_at.desc(),
        )
        .limit(limit)
        .offset(offset)
    )

    if status_filter:
        stmt = stmt.where(ArsipSurat.status == status_filter)
    if document_access:
        stmt = stmt.where(ArsipSurat.document_access == document_access)
    if category_id is not None:
        stmt = stmt.where(ArsipSurat.category_id == category_id)
    if jenjang is not None:
        stmt = stmt.where(ArsipSurat.jenjang == jenjang)
    if classification is not None:
        stmt = stmt.where(ArsipSurat.classification == classification)
    if current_user.role == "pengguna":
        stmt = stmt.where(
            ArsipSurat.status == "Diterbitkan",
            ArsipSurat.document_access == "semua_guru",
        )

    if q and q.strip():
        like_q = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(ArsipSurat.letter_number).like(like_q),
                func.lower(ArsipSurat.subject).like(like_q),
            )
        )
    if number and number.strip():
        stmt = stmt.where(
            func.lower(ArsipSurat.letter_number).like(f"%{number.strip().lower()}%")
        )
    if subject and subject.strip():
        stmt = stmt.where(
            func.lower(ArsipSurat.subject).like(f"%{subject.strip().lower()}%")
        )
    if year is not None:
        stmt = stmt.where(
            ArsipSurat.letter_date >= date(year, 1, 1),
            ArsipSurat.letter_date <= date(year, 12, 31),
        )
    if date_from:
        stmt = stmt.where(ArsipSurat.letter_date >= date_from)
    if date_to:
        stmt = stmt.where(ArsipSurat.letter_date <= date_to)

    rows = list(db.scalars(stmt).all())
    return [to_arsip_out(row) for row in rows]


@router.get("/latest", response_model=ArsipSuratOut | None)
def latest_arsip_surat(
    current_user: User = Depends(require_roles("tu", "pengguna")),
    db: Session = Depends(get_db),
):
    """Return the latest final issued letter; non-issued/cancelled letters are excluded."""
    is_teacher = current_user.role == "pengguna"
    surat = get_latest_published(db, public_to_all_teachers=is_teacher)
    return to_arsip_out(surat) if surat else None


@router.get("/public", response_model=list[PublicArsipSuratOut])
def list_public_arsip_surat(
    q: str | None = Query(default=None),
    jenjang: Jenjang | None = Query(default=None),
    year: int | None = Query(default=None, ge=1900, le=2100),
    limit: int = Query(default=100, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """Unauthenticated read-only metadata of issued letters marked public by TU."""
    stmt = (
        select(ArsipSurat)
        .where(
            ArsipSurat.status == "Diterbitkan",
            ArsipSurat.public_visible.is_(True),
        )
        .order_by(
            ArsipSurat.letter_date.desc(),
            ArsipSurat.issued_at.desc().nullslast(),
            ArsipSurat.created_at.desc(),
        )
        .limit(limit)
    )
    if jenjang is not None:
        stmt = stmt.where(ArsipSurat.jenjang == jenjang)
    if year is not None:
        stmt = stmt.where(
            ArsipSurat.letter_date >= date(year, 1, 1),
            ArsipSurat.letter_date <= date(year, 12, 31),
        )
    if q and q.strip():
        like_q = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(ArsipSurat.letter_number).like(like_q),
                func.lower(ArsipSurat.subject).like(like_q),
            )
        )
    rows = list(db.scalars(stmt).all())
    return [to_public_arsip_out(row) for row in rows]


@router.post("", response_model=ArsipSuratOut, status_code=status.HTTP_201_CREATED)
async def create_arsip_surat(
    category_id: uuid.UUID = Form(...),
    jenjang: Jenjang = Form(...),
    classification: Classification = Form(...),
    letter_date: date = Form(...),
    subject: str = Form(...),
    status_value: ArsipStatus = Form(default="Draft", alias="status"),
    document_access: DocumentAccess = Form(default="hanya_tu"),
    public_visible: bool = Form(default=False),
    document: UploadFile | None = File(default=None),
    manual_letter_number: str | None = Form(default=None, alias="letter_number"),
    current_user: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    """TU records an archive; jenjang format generates the final number at save."""
    if manual_letter_number is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Nomor surat dibuat otomatis dari kategori, jenjang, dan format penomoran.",
        )
    category = _get_active_category_for_letter(db, category_id)
    setting = _get_jenjang_setting(db, jenjang)
    clean_subject = _clean_required_text(subject, "Perihal surat", 500)
    if status_value == "Diterbitkan" and document is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Dokumen wajib diunggah untuk surat berstatus Diterbitkan.",
        )

    stored = None
    if document is not None:
        try:
            stored = await store_document(document)
        except DocumentValidationError as exc:
            _raise_document_error(exc)

    try:
        if not setting.number_format.strip():
            raise NumberingError(
                f"Format nomor surat untuk jenjang {jenjang} belum diatur."
            )
        _, letter_number = reserve_next_number(
            db,
            jenjang=jenjang,
            number_format=setting.number_format,
            code=category.code,
            classification=classification,
            letter_date=letter_date,
            jenjang_code=setting.jenjang_code,
            school_code=setting.school_code,
            location=setting.location,
        )
    except NumberingError as exc:
        if stored:
            delete_document(stored.storage_name)
        _raise_numbering_error(exc)

    normalized = normalize_letter_number(letter_number)
    now = datetime.now(UTC)
    surat = ArsipSurat(
        id=uuid.uuid4(),
        letter_number=letter_number,
        number_normalized=normalized,
        category_id=category.id,
        category=category,
        jenjang=jenjang,
        classification=classification,
        letter_date=letter_date,
        subject=clean_subject,
        status=status_value,
        document_access=document_access,
        public_visible=public_visible,
        document_storage_name=stored.storage_name if stored else None,
        document_original_name=stored.original_name if stored else None,
        document_content_type=stored.content_type if stored else None,
        document_size=stored.size if stored else None,
        issued_at=now if status_value == "Diterbitkan" else None,
        created_by_id=current_user.id,
        updated_by_id=current_user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(surat)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if stored:
            delete_document(stored.storage_name)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Nomor surat yang dihasilkan sudah digunakan. Silakan coba simpan ulang.",
        ) from exc
    db.refresh(surat)
    return to_arsip_out(surat)


@router.get("/{surat_id}", response_model=ArsipSuratOut)
def get_arsip_surat(
    surat_id: uuid.UUID,
    current_user: User = Depends(require_roles("tu", "pengguna")),
    db: Session = Depends(get_db),
):
    surat = _get_accessible_surat(db, surat_id, current_user)
    return to_arsip_out(surat)


@router.patch("/{surat_id}", response_model=ArsipSuratOut)
async def update_arsip_surat(
    surat_id: uuid.UUID,
    letter_date: date | None = Form(default=None),
    subject: str | None = Form(default=None),
    status_value: ArsipStatus | None = Form(default=None, alias="status"),
    document_access: DocumentAccess | None = Form(default=None),
    public_visible: bool | None = Form(default=None),
    document: UploadFile | None = File(default=None),
    manual_letter_number: str | None = Form(default=None, alias="letter_number"),
    next_category_id: uuid.UUID | None = Form(default=None, alias="category_id"),
    next_jenjang: Jenjang | None = Form(default=None, alias="jenjang"),
    next_classification: Classification | None = Form(default=None, alias="classification"),
    current_user: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    """TU updates archive metadata/document. Number/category/jenjang/classification are immutable."""
    if (
        manual_letter_number is not None
        or next_category_id is not None
        or next_jenjang is not None
        or next_classification is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Nomor, kategori, jenjang, dan klasifikasi surat tidak dapat diubah setelah surat disimpan.",
        )
    surat = _get_accessible_surat(db, surat_id, current_user)

    clean_subject = surat.subject
    if subject is not None:
        clean_subject = _clean_required_text(subject, "Perihal surat", 500)

    next_status = status_value if status_value is not None else surat.status
    has_existing_document = bool(surat.document_storage_name)
    if next_status == "Diterbitkan" and not has_existing_document and document is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Dokumen wajib diunggah sebelum surat berstatus Diterbitkan.",
        )

    stored = None
    if document is not None:
        try:
            stored = await store_document(document)
        except DocumentValidationError as exc:
            _raise_document_error(exc)

    old_storage_name = surat.document_storage_name
    now = datetime.now(UTC)
    if letter_date is not None:
        surat.letter_date = letter_date
    surat.subject = clean_subject
    if status_value is not None:
        if status_value == "Diterbitkan" and (
            surat.status != "Diterbitkan" or surat.issued_at is None
        ):
            surat.issued_at = now
        surat.status = status_value
    elif surat.status == "Diterbitkan" and surat.issued_at is None:
        surat.issued_at = now
    if document_access is not None:
        surat.document_access = document_access
    if public_visible is not None:
        surat.public_visible = public_visible
    if stored is not None:
        surat.document_storage_name = stored.storage_name
        surat.document_original_name = stored.original_name
        surat.document_content_type = stored.content_type
        surat.document_size = stored.size
    surat.updated_by_id = current_user.id
    surat.updated_at = now

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if stored:
            delete_document(stored.storage_name)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Data arsip surat gagal disimpan karena konflik data.",
        ) from exc

    if stored is not None and old_storage_name and old_storage_name != stored.storage_name:
        delete_document(old_storage_name)
    db.refresh(surat)
    return to_arsip_out(surat)


@router.get("/{surat_id}/dokumen")
def download_dokumen_arsip(
    surat_id: uuid.UUID,
    current_user: User = Depends(require_roles("tu", "pengguna")),
    db: Session = Depends(get_db),
):
    """Protected document download for TU and teachers with allowed issued letters."""
    surat = _get_accessible_surat(db, surat_id, current_user)
    if not surat.document_storage_name:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dokumen tidak tersedia untuk surat ini.",
        )

    try:
        path = resolve_document_path(surat.document_storage_name)
    except DocumentValidationError as exc:
        _raise_document_error(exc)
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File dokumen tidak ditemukan di penyimpanan server.",
        )

    filename = surat.document_original_name or f"surat-{surat.letter_number}{path.suffix}"
    return FileResponse(
        path=path,
        media_type=surat.document_content_type or "application/octet-stream",
        filename=filename,
    )
