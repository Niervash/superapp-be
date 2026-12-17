import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

ArsipStatus = Literal["Draft", "Diterbitkan", "Dibatalkan", "Tidak Terpakai"]
DocumentAccess = Literal["semua_guru", "hanya_tu"]


class ArsipCategoryOut(BaseModel):
    id: uuid.UUID
    name: str
    code: str
    number_format: str
    active: bool
    created_at: datetime
    updated_at: datetime


class ArsipCategoryCreate(BaseModel):
    name: str
    code: str
    number_format: str
    active: bool = True


class ArsipCategoryUpdate(BaseModel):
    name: str | None = None
    code: str | None = None
    number_format: str | None = None
    active: bool | None = None


class NumberPreviewRequest(BaseModel):
    category_id: uuid.UUID | None = None
    code: str | None = None
    number_format: str | None = None
    letter_date: date | None = None


class NumberPreviewOut(BaseModel):
    preview: str
    sequence: int


class ArsipSuratOut(BaseModel):
    id: uuid.UUID
    letter_number: str
    category_id: uuid.UUID | None = None
    category_name: str | None = None
    category_code: str | None = None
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
