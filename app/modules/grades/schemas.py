import uuid
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field, model_validator

AssessmentType = Literal["UH", "UTS", "UAS"]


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


class SubjectAssessmentConfigOut(BaseModel):
    subject_id: uuid.UUID
    subject_name: str
    academic_year: str
    semester: int
    uh_count: int
    uh_weight: int | None = None
    uts_weight: int | None = None
    uas_weight: int | None = None
    is_configured: bool
    can_edit: bool
    updated_at: datetime | None = None


class SubjectAssessmentConfigUpsert(BaseModel):
    subject_id: uuid.UUID
    academic_year: str = Field(default="2026/2027", min_length=4, max_length=30)
    semester: int = Field(default=1, ge=1, le=2)
    uh_count: int = Field(ge=1, le=20)
    uh_weight: int | None = Field(default=None, ge=0, le=100)
    uts_weight: int | None = Field(default=None, ge=0, le=100)
    uas_weight: int | None = Field(default=None, ge=0, le=100)

    @model_validator(mode="after")
    def validate_weights(self):
        weights = [self.uh_weight, self.uts_weight, self.uas_weight]
        if all(w is None for w in weights):
            return self
        if any(w is None for w in weights):
            raise ValueError("Bobot UH, UTS, dan UAS harus diisi semua atau dikosongkan semua.")
        if sum(w for w in weights if w is not None) != 100:
            raise ValueError("Total bobot UH + UTS + UAS harus tepat 100%.")
        return self


class AssessmentStudentGradeRow(BaseModel):
    student_id: uuid.UUID
    student_name: str
    classroom_id: uuid.UUID
    classroom_name: str
    score: int | None = None
    updated_at: datetime | None = None


class AssessmentGradesResponse(BaseModel):
    subject_id: uuid.UUID
    subject_name: str
    academic_year: str
    semester: int
    assessment_type: AssessmentType
    uh_number: int | None = None
    uh_count: int
    filled_count: int
    unfilled_count: int
    students: list[AssessmentStudentGradeRow]


class BatchAssessmentGradeItem(BaseModel):
    student_id: uuid.UUID
    score: int | None = Field(default=None, ge=0, le=100)


class BatchAssessmentGradeRequest(BaseModel):
    subject_id: uuid.UUID
    academic_year: str = Field(default="2026/2027", min_length=4, max_length=30)
    semester: int = Field(default=1, ge=1, le=2)
    assessment_type: AssessmentType
    uh_number: int | None = Field(default=None, ge=1, le=20)
    records: list[BatchAssessmentGradeItem] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_assessment_target(self):
        if self.assessment_type == "UH" and self.uh_number is None:
            raise ValueError("Nomor Ulangan Harian wajib diisi untuk jenis penilaian UH.")
        if self.assessment_type != "UH" and self.uh_number is not None:
            raise ValueError("Nomor Ulangan Harian hanya berlaku untuk jenis penilaian UH.")
        return self


class BatchAssessmentGradeResponse(BaseModel):
    subject_id: uuid.UUID
    academic_year: str
    semester: int
    assessment_type: AssessmentType
    uh_number: int | None = None
    saved_count: int


# Backward-compatible UH schemas
class UhGradesResponse(BaseModel):
    subject_id: uuid.UUID
    subject_name: str
    uh_number: int
    filled_count: int
    unfilled_count: int
    students: list[AssessmentStudentGradeRow]


class BatchUhGradeRequest(BaseModel):
    subject_id: uuid.UUID
    uh_number: int = Field(ge=1, le=20)
    academic_year: str = Field(default="2026/2027", min_length=4, max_length=30)
    semester: int = Field(default=1, ge=1, le=2)
    records: list[BatchAssessmentGradeItem] = Field(min_length=1)


class BatchUhGradeResponse(BaseModel):
    subject_id: uuid.UUID
    uh_number: int
    saved_count: int


class AccumulationStudentRow(BaseModel):
    student_id: uuid.UUID
    student_name: str
    classroom_id: uuid.UUID
    classroom_name: str
    uh_scores: dict[str, int | None]
    uh_filled_count: int
    uh_average: float | None = None
    uts_score: int | None = None
    uas_score: int | None = None
    final_score: float | None = None


class AccumulationResponse(BaseModel):
    subject_id: uuid.UUID
    subject_name: str
    academic_year: str
    semester: int
    uh_count: int
    uh_weight: int | None = None
    uts_weight: int | None = None
    uas_weight: int | None = None
    rows: list[AccumulationStudentRow]
