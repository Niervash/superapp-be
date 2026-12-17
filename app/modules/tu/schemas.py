from pydantic import BaseModel

from app.modules.arsip_surat.schemas import ArsipSuratOut


class TuLetterSummary(BaseModel):
    total: int
    published: int
    draft: int
    cancelled: int
    unused: int
    latest_published: ArsipSuratOut | None = None


class TuSarprasSummary(BaseModel):
    total: int
    submitted: int
    processed: int
    approved: int
    rejected: int


class TuDashboardOut(BaseModel):
    letters: TuLetterSummary
    sarpras: TuSarprasSummary
