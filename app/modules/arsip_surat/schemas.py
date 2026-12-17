import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

ArsipStatus = Literal["Draft", "Diterbitkan", "Dibatalkan", "Tidak Terpakai"]
DocumentAccess = Literal["semua_guru", "hanya_tu"]


class ArsipSuratOut(BaseModel):
    id: uuid.UUID
    letter_number: str
    letter_date: date
    subject: str
    status: ArsipStatus
    document_access: DocumentAccess
    has_document: bool
    document_original_name: str | None = None
    document_content_type: str | None = None
    document_size: int | None = None
    issued_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
