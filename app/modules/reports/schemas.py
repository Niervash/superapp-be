import uuid
from datetime import date
from typing import Literal
from pydantic import BaseModel

RecapPeriod = Literal["month", "semester_1", "semester_2", "year"]
AttendanceBand = Literal["high", "medium", "low", "none"]


class RecapStudentRow(BaseModel):
    student_id: uuid.UUID
    student_name: str
    classroom_id: uuid.UUID
    classroom_name: str
    H: int
    S: int
    I: int
    A: int
    total_filled: int
    attendance_pct: float | None
    band: AttendanceBand


class RecapSummaryTotals(BaseModel):
    H: int = 0
    S: int = 0
    I: int = 0
    A: int = 0
    total_filled: int = 0
    attendance_pct: float | None = None


class RecapResponse(BaseModel):
    period: RecapPeriod
    period_label: str
    start_date: date
    end_date: date
    totals: RecapSummaryTotals
    rows: list[RecapStudentRow]
