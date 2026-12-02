import uuid
from datetime import datetime
from pydantic import BaseModel, Field


class GradeSubjectOption(BaseModel):
    id: uuid.UUID
    code: str | None = None
    name: str
    academic_years: list[str] = Field(default_factory=list)


class GradeClassroomOption(BaseModel):
    id: uuid.UUID
    name: str
    grade_level: int | None = None
    academic_year: str
    student_count: int


class GradeOptionsResponse(BaseModel):
    role: str
    has_assignment: bool
    academic_years: list[str]
    subjects: list[GradeSubjectOption]
    classrooms: list[GradeClassroomOption]
    subject_classrooms: dict[str, list[uuid.UUID]]


class UhStudentGradeRow(BaseModel):
    student_id: uuid.UUID
    student_name: str
    classroom_id: uuid.UUID
    classroom_name: str
    score: int | None = None
    updated_at: datetime | None = None


class UhGradesResponse(BaseModel):
    subject_id: uuid.UUID
    subject_name: str
    uh_number: int
    filled_count: int
    unfilled_count: int
    students: list[UhStudentGradeRow]


class BatchUhGradeItem(BaseModel):
    student_id: uuid.UUID
    score: int | None = Field(default=None, ge=0, le=100)


class BatchUhGradeRequest(BaseModel):
    subject_id: uuid.UUID
    uh_number: int = Field(ge=1, le=6)
    records: list[BatchUhGradeItem] = Field(min_length=1)


class BatchUhGradeResponse(BaseModel):
    subject_id: uuid.UUID
    uh_number: int
    saved_count: int


class AccumulationStudentRow(BaseModel):
    student_id: uuid.UUID
    student_name: str
    classroom_id: uuid.UUID
    classroom_name: str
    uh1: int | None = None
    uh2: int | None = None
    uh3: int | None = None
    uh4: int | None = None
    uh5: int | None = None
    uh6: int | None = None
    filled_count: int
    average: float | None = None


class AccumulationResponse(BaseModel):
    subject_id: uuid.UUID
    subject_name: str
    rows: list[AccumulationStudentRow]
