import uuid
from datetime import date, datetime
from typing import Literal
from pydantic import BaseModel, Field

AttendanceStatus = Literal["H", "S", "I", "A"]


class AttendanceClassroomOption(BaseModel):
    id: uuid.UUID
    name: str
    grade_level: int | None = None
    academic_year: str
    education_level_code: str | None = None
    student_count: int


class AttendanceOptionsResponse(BaseModel):
    role: str
    has_assignment: bool
    classrooms: list[AttendanceClassroomOption]


class DailyStudentAttendance(BaseModel):
    student_id: uuid.UUID
    student_name: str
    status: AttendanceStatus | None = None
    note: str | None = None
    updated_at: datetime | None = None


class StatusCounts(BaseModel):
    H: int = 0
    S: int = 0
    I: int = 0
    A: int = 0
    unmarked: int = 0


class DailyAttendanceResponse(BaseModel):
    classroom_id: uuid.UUID
    classroom_name: str
    attendance_date: date
    is_saved: bool
    counts: StatusCounts
    students: list[DailyStudentAttendance]


class BatchAttendanceItem(BaseModel):
    student_id: uuid.UUID
    status: AttendanceStatus
    note: str | None = Field(default=None, max_length=300)
    base_updated_at: datetime | None = None


class BatchAttendanceRequest(BaseModel):
    classroom_id: uuid.UUID
    attendance_date: date
    records: list[BatchAttendanceItem] = Field(min_length=1)
    client_mutation_id: str | None = Field(default=None, max_length=64)
    check_conflicts: bool = False
    force_overwrite: bool = False


class BatchAttendanceResponse(BaseModel):
    classroom_id: uuid.UUID
    attendance_date: date
    saved_count: int
    counts: StatusCounts


class MonthlyDateSummary(BaseModel):
    attendance_date: date
    H: int = 0
    S: int = 0
    I: int = 0
    A: int = 0


class MonthlyStudentSummary(BaseModel):
    student_id: uuid.UUID
    student_name: str
    H: int = 0
    S: int = 0
    I: int = 0
    A: int = 0
    records_by_date: dict[str, AttendanceStatus]


class MonthlyAttendanceResponse(BaseModel):
    classroom_id: uuid.UUID
    classroom_name: str
    year: int
    month: int
    dates: list[MonthlyDateSummary]
    students: list[MonthlyStudentSummary]
