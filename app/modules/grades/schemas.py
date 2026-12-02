import uuid
from datetime import datetime
from pydantic import BaseModel, Field


class UhStudentGradeRow(BaseModel):
    student_id: uuid.UUID
    student_name: str
    classroom_id: uuid.UUID
    classroom_name: str
    score: int | None = None
    updated_at: datetime | None = None


class UhGradesResponse(BaseModel):
    uh_number: int
    filled_count: int
    unfilled_count: int
    students: list[UhStudentGradeRow]


class BatchUhGradeItem(BaseModel):
    student_id: uuid.UUID
    score: int | None = Field(default=None, ge=0, le=100)


class BatchUhGradeRequest(BaseModel):
    uh_number: int = Field(ge=1, le=6)
    records: list[BatchUhGradeItem] = Field(min_length=1)


class BatchUhGradeResponse(BaseModel):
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
    rows: list[AccumulationStudentRow]
