import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.database import get_db
from app.core.deps import require_roles
from app.modules.auth.models import User
from app.modules.sarpras.export import ExportTemplateError, render_submission_docx
from app.modules.sarpras.models import SaranaSubmission, SaranaSubmissionItem
from app.modules.sarpras.schemas import (
    PublicEducationLevelOut,
    SarprasItemOut,
    SarprasSubmissionCreate,
    SarprasSubmissionDetailOut,
    SarprasSubmissionOut,
    SarprasSubmissionReceipt,
)
from app.modules.teaching.models import EducationLevel

router = APIRouter(prefix="/sarpras", tags=["sarpras"])

_CENT = Decimal("0.01")
_MAX_TOTAL = Decimal("99999999999999.99")
_PUBLIC_SUBMISSION_ATTEMPTS: dict[str, list[float]] = defaultdict(list)
_MAX_SUBMISSIONS_PER_WINDOW = 30
_SUBMISSION_WINDOW_SECONDS = 600


def _check_public_submission_rate_limit(request: Request) -> None:
    key = request.client.host if request.client else "unknown"
    now = time.monotonic()
    recent = [ts for ts in _PUBLIC_SUBMISSION_ATTEMPTS[key] if now - ts < _SUBMISSION_WINDOW_SECONDS]
    _PUBLIC_SUBMISSION_ATTEMPTS[key] = recent
    if len(recent) >= _MAX_SUBMISSIONS_PER_WINDOW:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Terlalu banyak pengajuan dari perangkat ini. Silakan coba lagi beberapa menit lagi.",
        )
    _PUBLIC_SUBMISSION_ATTEMPTS[key].append(now)


def _to_out(submission: SaranaSubmission) -> SarprasSubmissionOut:
    return SarprasSubmissionOut(
        id=submission.id,
        receipt_number=submission.receipt_number,
        teacher_name=submission.teacher_name,
        education_level_id=submission.education_level_id,
        education_level_code=submission.education_level.code,
        education_level_name=submission.education_level.name,
        subject=submission.subject,
        classroom=submission.classroom,
        submission_month=submission.submission_month,
        status=submission.status,
        submitted_at=submission.submitted_at,
        total_amount=submission.total_amount,
        item_count=len(submission.items),
    )


def _to_detail_out(submission: SaranaSubmission) -> SarprasSubmissionDetailOut:
    base = _to_out(submission)
    return SarprasSubmissionDetailOut(
        **base.model_dump(),
        items=[SarprasItemOut.model_validate(item) for item in submission.items],
    )


@router.get("/levels", response_model=list[PublicEducationLevelOut])
def list_public_levels(db: Session = Depends(get_db)):
    """Publicly list active education levels available for the submission form."""
    return list(
        db.scalars(
            select(EducationLevel)
            .where(EducationLevel.active.is_(True))
            .order_by(EducationLevel.min_grade.asc(), EducationLevel.code.asc())
        ).all()
    )


@router.get("/levels/all", response_model=list[PublicEducationLevelOut])
def list_management_levels(
    _: User = Depends(require_roles("admin", "tu")),
    db: Session = Depends(get_db),
):
    """List education levels for Admin/TU SARPRAS management filters."""
    return list(
        db.scalars(
            select(EducationLevel).order_by(
                EducationLevel.min_grade.asc(), EducationLevel.code.asc()
            )
        ).all()
    )


@router.post(
    "/submissions",
    response_model=SarprasSubmissionReceipt,
    status_code=status.HTTP_201_CREATED,
)
def create_submission(
    payload: SarprasSubmissionCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    """Accept a public facilities submission without login and compute totals server-side."""
    _check_public_submission_rate_limit(request)

    level = db.get(EducationLevel, payload.education_level_id)
    if not level or not level.active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Jenjang sekolah tidak ditemukan atau sedang nonaktif.",
        )

    submission_id = uuid.uuid4()
    submitted_at = datetime.now(UTC)
    receipt_number = f"PGJ-{payload.submission_month.replace('-', '')}-{submission_id.hex[:8].upper()}"

    items: list[SaranaSubmissionItem] = []
    total_amount = Decimal("0.00")
    for index, item in enumerate(payload.items, start=1):
        unit_price = item.unit_price.quantize(_CENT, rounding=ROUND_HALF_UP)
        quantity = item.quantity.quantize(_CENT, rounding=ROUND_HALF_UP)
        line_total = (unit_price * quantity).quantize(_CENT, rounding=ROUND_HALF_UP)
        if line_total <= 0:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Total harga baris {index} harus lebih dari 0.",
            )
        total_amount += line_total
        items.append(
            SaranaSubmissionItem(
                id=uuid.uuid4(),
                line_number=index,
                item_name=item.item_name,
                unit_price=unit_price,
                quantity=quantity,
                line_total=line_total,
            )
        )

    if total_amount > _MAX_TOTAL:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Total seluruh pengajuan melebihi batas nilai yang didukung.",
        )

    submission = SaranaSubmission(
        id=submission_id,
        receipt_number=receipt_number,
        teacher_name=payload.teacher_name,
        education_level_id=level.id,
        subject=payload.subject,
        classroom=payload.classroom,
        submission_month=payload.submission_month,
        status="Diajukan",
        submitted_at=submitted_at,
        total_amount=total_amount,
        items=items,
    )
    db.add(submission)
    db.commit()

    return SarprasSubmissionReceipt(
        receipt_number=receipt_number,
        status=submission.status,
        submitted_at=submitted_at,
        total_amount=total_amount,
        item_count=len(items),
    )


def _like_filter(column, value: str):
    return func.lower(column).like(f"%{value.strip().lower()}%")


@router.get("/submissions", response_model=list[SarprasSubmissionOut])
def list_submissions(
    q: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    education_level_id: uuid.UUID | None = Query(default=None),
    month: str | None = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    teacher_name: str | None = Query(default=None),
    subject: str | None = Query(default=None),
    classroom: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _: User = Depends(require_roles("admin", "tu")),
    db: Session = Depends(get_db),
):
    """Admin/TU review list of submitted facilities requests."""
    stmt = (
        select(SaranaSubmission)
        .options(
            joinedload(SaranaSubmission.education_level),
            selectinload(SaranaSubmission.items),
        )
        .order_by(SaranaSubmission.submitted_at.desc())
        .limit(limit)
        .offset(offset)
    )
    if status_filter and status_filter.strip():
        stmt = stmt.where(SaranaSubmission.status == status_filter.strip())
    if education_level_id is not None:
        stmt = stmt.where(SaranaSubmission.education_level_id == education_level_id)
    if month:
        stmt = stmt.where(SaranaSubmission.submission_month == month)
    if teacher_name and teacher_name.strip():
        stmt = stmt.where(_like_filter(SaranaSubmission.teacher_name, teacher_name))
    if subject and subject.strip():
        stmt = stmt.where(_like_filter(SaranaSubmission.subject, subject))
    if classroom and classroom.strip():
        stmt = stmt.where(_like_filter(SaranaSubmission.classroom, classroom))
    if q and q.strip():
        like_q = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(SaranaSubmission.teacher_name).like(like_q),
                func.lower(SaranaSubmission.subject).like(like_q),
                func.lower(SaranaSubmission.classroom).like(like_q),
                func.lower(SaranaSubmission.receipt_number).like(like_q),
            )
        )
    rows = list(db.scalars(stmt).unique().all())
    return [_to_out(row) for row in rows]


def _get_submission(db: Session, submission_id: uuid.UUID) -> SaranaSubmission | None:
    return db.scalar(
        select(SaranaSubmission)
        .options(
            joinedload(SaranaSubmission.education_level),
            selectinload(SaranaSubmission.items),
        )
        .where(SaranaSubmission.id == submission_id)
    )


@router.get("/submissions/{submission_id}", response_model=SarprasSubmissionDetailOut)
def get_submission(
    submission_id: uuid.UUID,
    _: User = Depends(require_roles("admin", "tu")),
    db: Session = Depends(get_db),
):
    """Admin/TU detail view including line items."""
    submission = _get_submission(db, submission_id)
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pengajuan tidak ditemukan.")
    return _to_detail_out(submission)


@router.get("/submissions/{submission_id}/export")
def export_submission(
    submission_id: uuid.UUID,
    _: User = Depends(require_roles("admin", "tu")),
    db: Session = Depends(get_db),
):
    """Admin/TU DOCX export generated from the configured template."""
    submission = _get_submission(db, submission_id)
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pengajuan tidak ditemukan.")

    try:
        document_bytes = render_submission_docx(submission)
    except ExportTemplateError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc

    filename = f"Pengajuan-Sarpras-{submission.receipt_number}.docx"
    return Response(
        content=document_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
