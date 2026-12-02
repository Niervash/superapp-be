import uuid
from datetime import datetime
from pydantic import BaseModel, Field, model_validator


class EducationLevelOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    min_grade: int
    max_grade: int
    active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class EducationLevelCreate(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=2, max_length=80)
    min_grade: int = Field(ge=1, le=12)
    max_grade: int = Field(ge=1, le=12)

    @model_validator(mode="after")
    def validate_grade_range(self):
        if self.max_grade < self.min_grade:
            raise ValueError("Tingkat akhir harus lebih besar atau sama dengan tingkat awal.")
        return self


class EducationLevelUpdate(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=20)
    name: str | None = Field(default=None, min_length=2, max_length=80)
    min_grade: int | None = Field(default=None, ge=1, le=12)
    max_grade: int | None = Field(default=None, ge=1, le=12)
    active: bool | None = None


class SubjectOut(BaseModel):
    id: uuid.UUID
    code: str | None
    name: str
    active: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class SubjectCreate(BaseModel):
    code: str | None = Field(default=None, max_length=30)
    name: str = Field(min_length=2, max_length=120)


class SubjectUpdate(BaseModel):
    code: str | None = Field(default=None, max_length=30)
    name: str | None = Field(default=None, min_length=2, max_length=120)
    active: bool | None = None


class AssignedClassroomSummary(BaseModel):
    id: uuid.UUID
    name: str
    grade_level: int | None
    active: bool


class AssignedSubjectSummary(BaseModel):
    id: uuid.UUID
    code: str | None
    name: str
    active: bool


class TeacherAssignmentOut(BaseModel):
    id: uuid.UUID
    teacher_id: uuid.UUID
    teacher_name: str
    teacher_username: str
    teacher_active: bool
    education_level_id: uuid.UUID
    education_level_code: str
    education_level_name: str
    academic_year: str
    notes: str | None
    active: bool
    classrooms: list[AssignedClassroomSummary]
    subjects: list[AssignedSubjectSummary]
    created_at: datetime
    updated_at: datetime


class TeacherAssignmentCreate(BaseModel):
    teacher_id: uuid.UUID
    education_level_id: uuid.UUID
    academic_year: str = Field(default="2026/2027", min_length=4, max_length=30)
    classroom_ids: list[uuid.UUID] = Field(min_length=1)
    subject_ids: list[uuid.UUID] = Field(min_length=1)
    notes: str | None = Field(default=None, max_length=255)


class TeacherAssignmentUpdate(BaseModel):
    education_level_id: uuid.UUID | None = None
    academic_year: str | None = Field(default=None, min_length=4, max_length=30)
    classroom_ids: list[uuid.UUID] | None = Field(default=None, min_length=1)
    subject_ids: list[uuid.UUID] | None = Field(default=None, min_length=1)
    notes: str | None = Field(default=None, max_length=255)
    active: bool | None = None
