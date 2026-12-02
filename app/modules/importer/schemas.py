import uuid
from datetime import datetime
from typing import Literal
from pydantic import BaseModel


class ParsedStudentRow(BaseModel):
    row_number: int
    name: str
    classroom_name: str
    homeroom_teacher: str | None = None
    academic_year: str = "2026/2027"
    status: Literal["new", "duplicate_in_db"] = "new"


class ImportErrorRow(BaseModel):
    row_number: int
    raw_name: str | None = None
    classroom_name: str | None = None
    reason: str


class ImportPreviewResponse(BaseModel):
    filename: str
    template_type: Literal["ggis_xlsx", "tabular"]
    detected_headers: list[str]
    detected_classroom: str | None = None
    detected_homeroom_teacher: str | None = None
    detected_academic_year: str | None = None
    total_rows: int
    valid_count: int
    new_count: int
    duplicate_count: int
    error_count: int
    preview_rows: list[ParsedStudentRow]
    errors: list[ImportErrorRow]


class ImportCommitResponse(BaseModel):
    run_id: uuid.UUID
    filename: str
    template_type: str
    conflict_policy: str
    inserted_count: int
    updated_count: int
    skipped_count: int
    error_count: int
    status: str


class ImportRunOut(BaseModel):
    id: uuid.UUID
    filename: str
    template_type: str
    conflict_policy: str
    imported_by: uuid.UUID
    total_rows: int
    inserted_count: int
    updated_count: int
    skipped_count: int
    error_count: int
    status: str
    started_at: datetime
    completed_at: datetime

    model_config = {"from_attributes": True}
