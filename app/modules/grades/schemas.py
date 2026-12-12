import uuid
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field, model_validator

AssessmentType = Literal["UH", "UTS", "UAS", "UAS_PRACTICE", "PUNCTUALITY"]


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
    unit_count: int
    uas_practice_enabled: bool = False
    uh_weight: int | None = None
    formative_weight: int | None = None
    uts_weight: int | None = None
    uas_weight: int | None = None
    punctuality_weight: int | None = None
    is_configured: bool
    can_edit: bool
    updated_at: datetime | None = None


class SubjectAssessmentConfigUpsert(BaseModel):
    subject_id: uuid.UUID
    academic_year: str = Field(default="2026/2027", min_length=4, max_length=30)
    semester: int = Field(default=1, ge=1, le=2)
    uh_count: int = Field(ge=1, le=20)
    unit_count: int = Field(default=4, ge=1, le=20)
    uas_practice_enabled: bool = False
    uh_weight: int | None = Field(default=None, ge=0, le=100)
    formative_weight: int | None = Field(default=None, ge=0, le=100)
    uts_weight: int | None = Field(default=None, ge=0, le=100)
    uas_weight: int | None = Field(default=None, ge=0, le=100)
    punctuality_weight: int | None = Field(default=None, ge=0, le=100)

    @model_validator(mode="after")
    def validate_weights(self):
        weights = [
            self.uh_weight,
            self.formative_weight,
            self.uts_weight,
            self.uas_weight,
            self.punctuality_weight,
        ]
        if all(w is None for w in weights):
            return self
        if any(w is None for w in weights):
            raise ValueError(
                "Bobot UH, Formatif, UTS, UAS, dan Punctuality harus diisi semua atau dikosongkan semua."
            )
        if sum(w for w in weights if w is not None) != 100:
            raise ValueError("Total bobot UH + Formatif + UTS + UAS + Punctuality harus tepat 100%.")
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
    base_updated_at: datetime | None = None


class BatchAssessmentGradeRequest(BaseModel):
    subject_id: uuid.UUID
    academic_year: str = Field(default="2026/2027", min_length=4, max_length=30)
    semester: int = Field(default=1, ge=1, le=2)
    assessment_type: AssessmentType
    uh_number: int | None = Field(default=None, ge=1, le=20)
    records: list[BatchAssessmentGradeItem] = Field(min_length=1)
    client_mutation_id: str | None = Field(default=None, max_length=64)
    check_conflicts: bool = False
    force_overwrite: bool = False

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


class UnitConfigItem(BaseModel):
    unit_number: int
    formative_count: int
    is_configured: bool
    updated_at: datetime | None = None


class FormativeConfigResponse(BaseModel):
    subject_id: uuid.UUID
    subject_name: str
    academic_year: str
    semester: int
    unit_count: int
    units: list[UnitConfigItem]
    can_edit: bool


class FormativeConfigUpsert(BaseModel):
    subject_id: uuid.UUID
    academic_year: str = Field(default="2026/2027", min_length=4, max_length=30)
    semester: int = Field(default=1, ge=1, le=2)
    unit_count: int | None = Field(default=None, ge=1, le=20)
    unit_number: int | None = Field(default=None, ge=1, le=20)
    formative_count: int | None = Field(default=None, ge=1, le=20)

    @model_validator(mode="after")
    def validate_targets(self):
        if (self.unit_number is None) != (self.formative_count is None):
            raise ValueError("unit_number dan formative_count harus diisi bersamaan.")
        if self.unit_count is None and self.unit_number is None:
            raise ValueError("Minimal isi unit_count atau pasangan unit_number & formative_count.")
        return self


class FormativeStudentRow(BaseModel):
    student_id: uuid.UUID
    student_name: str
    classroom_id: uuid.UUID
    classroom_name: str
    scores: dict[str, int | None]
    updated_at_map: dict[str, datetime | None] = Field(default_factory=dict)
    filled_count: int
    unit_average: float | None = None


class FormativeGradesResponse(BaseModel):
    subject_id: uuid.UUID
    subject_name: str
    academic_year: str
    semester: int
    unit_number: int
    unit_count: int
    formative_count: int
    students: list[FormativeStudentRow]


class BatchFormativeGradeItem(BaseModel):
    student_id: uuid.UUID
    formative_number: int = Field(ge=1, le=20)
    score: int | None = Field(default=None, ge=0, le=100)
    base_updated_at: datetime | None = None


class BatchFormativeGradeRequest(BaseModel):
    subject_id: uuid.UUID
    academic_year: str = Field(default="2026/2027", min_length=4, max_length=30)
    semester: int = Field(default=1, ge=1, le=2)
    unit_number: int = Field(ge=1, le=20)
    records: list[BatchFormativeGradeItem] = Field(min_length=1)
    client_mutation_id: str | None = Field(default=None, max_length=64)
    check_conflicts: bool = False
    force_overwrite: bool = False


class BatchFormativeGradeResponse(BaseModel):
    subject_id: uuid.UUID
    academic_year: str
    semester: int
    unit_number: int
    saved_count: int


class AccumulationStudentRow(BaseModel):
    student_id: uuid.UUID
    student_name: str
    classroom_id: uuid.UUID
    classroom_name: str
    uh_scores: dict[str, int | None]
    uh_filled_count: int
    uh_average: float | None = None
    unit_averages: dict[str, float | None] = Field(default_factory=dict)
    formative_average: float | None = None
    uts_score: int | None = None
    uas_written_score: int | None = None
    uas_practice_score: int | None = None
    uas_score: float | None = None
    punctuality_score: int | None = None
    final_score: float | None = None


class AccumulationResponse(BaseModel):
    subject_id: uuid.UUID
    subject_name: str
    academic_year: str
    semester: int
    uh_count: int
    unit_count: int
    uas_practice_enabled: bool = False
    uh_weight: int | None = None
    formative_weight: int | None = None
    uts_weight: int | None = None
    uas_weight: int | None = None
    punctuality_weight: int | None = None
    rows: list[AccumulationStudentRow]
