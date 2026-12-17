import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import require_roles
from app.modules.arsip_surat.models import ArsipSurat
from app.modules.arsip_surat.schemas import (
    ArsipStatus,
    ArsipSuratOut,
    DocumentAccess,
)
from app.modules.arsip_surat.service import (
    get_latest_published,
    normalize_letter_number,
    to_arsip_out,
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


def _like_filter(column, value: str):
    return func.lower(column).like(f"%{value.strip().lower()}%")


def _ensure_unique_number(
    db: Session,
    normalized_number: str,
    *,
    exclude_id: uuid.UUID | None = None,
) -> None:
    stmt = select(ArsipSurat.id).where(ArsipSurat.number_normalized == normalized_number)
    if exclude_id is not None:
        stmt = stmt.where(ArsipSurat.id != exclude_id)
    if db.scalar(stmt):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Nomor surat sudah tercatat, termasuk pada arsip yang dibatalkan atau tidak "
                "terpakai. Nomor tidak boleh digunakan ulang."
            ),
        )


@router.get("", response_model=list[ArsipSuratOut])
def list_arsip_surat(
    q: str | None = Query(default=None),
    number: str | None = Query(default=None),
    subject: str | None = Query(default=None),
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
        stmt = stmt.where(_like_filter(ArsipSurat.letter_number, number))
    if subject and subject.strip():
        stmt = stmt.where(_like_filter(ArsipSurat.subject, subject))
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


@router.post("", response_model=ArsipSuratOut, status_code=status.HTTP_201_CREATED)
async def create_arsip_surat(
    letter_number: str = Form(...),
    letter_date: date = Form(...),
    subject: str = Form(...),
    status_value: ArsipStatus = Form(default="Draft", alias="status"),
    document_access: DocumentAccess = Form(default="hanya_tu"),
    document: UploadFile | None = File(default=None),
    current_user: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    """TU records a letter archive. Numbers are entered manually and are never reused."""
    clean_number = " ".join(letter_number.strip().split())
    clean_number = _clean_required_text(clean_number, "Nomor surat", 120)
    clean_subject = _clean_required_text(subject, "Perihal surat", 500)
    normalized = normalize_letter_number(clean_number)
    _ensure_unique_number(db, normalized)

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

    now = datetime.now(UTC)
    surat = ArsipSurat(
        id=uuid.uuid4(),
        letter_number=clean_number,
        number_normalized=normalized,
        letter_date=letter_date,
        subject=clean_subject,
        status=status_value,
        document_access=document_access,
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
            detail="Nomor surat sudah tercatat dan tidak boleh digunakan ulang.",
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
    letter_number: str | None = Form(default=None),
    letter_date: date | None = Form(default=None),
    subject: str | None = Form(default=None),
    status_value: ArsipStatus | None = Form(default=None, alias="status"),
    document_access: DocumentAccess | None = Form(default=None),
    document: UploadFile | None = File(default=None),
    current_user: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    """TU updates archive metadata/document. Archived rows are retained; no delete/reuse."""
    surat = _get_accessible_surat(db, surat_id, current_user)

    clean_number = surat.letter_number
    normalized = surat.number_normalized
    if letter_number is not None:
        clean_number = " ".join(letter_number.strip().split())
        clean_number = _clean_required_text(clean_number, "Nomor surat", 120)
        normalized = normalize_letter_number(clean_number)
        if normalized != surat.number_normalized:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Nomor surat tidak dapat diubah setelah arsip disimpan. Nomor yang "
                    "sudah tercatat tidak dapat digunakan ulang."
                ),
            )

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
    surat.letter_number = clean_number
    surat.number_normalized = normalized
    if letter_date is not None:
        surat.letter_date = letter_date
    surat.subject = clean_subject
    if status_value is not None:
        if status_value == "Diterbitkan" and (
            surat.status != "Diterbitkan" or surat.issued_at is None
        ):
            surat.issued_at = now
        surat.status = status_value
    if document_access is not None:
        surat.document_access = document_access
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
            detail="Nomor surat sudah tercatat dan tidak boleh digunakan ulang.",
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
