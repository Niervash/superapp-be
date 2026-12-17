from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import require_roles
from app.modules.arsip_surat.models import ArsipSurat
from app.modules.arsip_surat.service import get_latest_published, to_arsip_out
from app.modules.auth.models import User
from app.modules.sarpras.models import SaranaSubmission
from app.modules.tu.schemas import (
    TuDashboardOut,
    TuLetterSummary,
    TuSarprasSummary,
)

router = APIRouter(prefix="/tu", tags=["tu"])


@router.get("/dashboard", response_model=TuDashboardOut)
def get_tu_dashboard(
    _: User = Depends(require_roles("tu")),
    db: Session = Depends(get_db),
):
    """Summary counts for the TU dashboard; academic roles cannot access this endpoint."""
    letter_counts = dict(
        db.execute(
            select(ArsipSurat.status, func.count(ArsipSurat.id)).group_by(ArsipSurat.status)
        ).all()
    )
    sarpras_counts = dict(
        db.execute(
            select(SaranaSubmission.status, func.count(SaranaSubmission.id)).group_by(
                SaranaSubmission.status
            )
        ).all()
    )
    latest = get_latest_published(db, public_to_all_teachers=False)

    return TuDashboardOut(
        letters=TuLetterSummary(
            total=sum(letter_counts.values()),
            published=letter_counts.get("Diterbitkan", 0),
            draft=letter_counts.get("Draft", 0),
            cancelled=letter_counts.get("Dibatalkan", 0),
            unused=letter_counts.get("Tidak Terpakai", 0),
            latest_published=to_arsip_out(latest) if latest else None,
        ),
        sarpras=TuSarprasSummary(
            total=sum(sarpras_counts.values()),
            submitted=sarpras_counts.get("Diajukan", 0),
            processed=sarpras_counts.get("Diproses", 0),
            approved=sarpras_counts.get("Disetujui", 0),
            rejected=sarpras_counts.get("Ditolak", 0),
        ),
    )
