import re
import uuid
from datetime import datetime
from pydantic import BaseModel, Field


def normalize_name(name: str) -> str:
    """Normalize student or classroom names for case/whitespace-insensitive matching."""
    return re.sub(r"\s+", " ", name.strip()).lower()


class ClassroomOut(BaseModel):
    id: uuid.UUID
    name: str
    homeroom_teacher: str | None
    academic_year: str
    education_level_id: uuid.UUID | None = None
    education_level_code: str | None = None
    education_level_name: str | None = None
    grade_level: int | None = None
    active: bool
    student_count: int = 0
    created_at: datetime

    model_config = {"from_attributes": True}


class ClassroomCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    homeroom_teacher: str | None = Field(default=None, max_length=150)
    academic_year: str = Field(default="2026/2027", max_length=30)
    education_level_id: uuid.UUID | None = None
    grade_level: int | None = Field(default=None, ge=1, le=12)


class ClassroomUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    homeroom_teacher: str | None = Field(default=None, max_length=150)
    academic_year: str | None = Field(default=None, max_length=30)
    education_level_id: uuid.UUID | None = None
    grade_level: int | None = Field(default=None, ge=1, le=12)
    active: bool | None = None


class StudentOut(BaseModel):
    id: uuid.UUID
    name: str
    classroom_id: uuid.UUID
    classroom_name: str
    active: bool
    created_at: datetime
    updated_at: datetime


class StudentListResponse(BaseModel):
    items: list[StudentOut]
    total: int
    page: int
    page_size: int


class StudentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    classroom_id: uuid.UUID


class StudentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    classroom_id: uuid.UUID | None = None
    active: bool | None = None
