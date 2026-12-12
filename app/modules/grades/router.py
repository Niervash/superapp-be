import uuid
from datetime import UTC, datetime
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.core.deps import require_roles, resolve_owner_id
from app.core.sync import (
    get_idempotent_response,
    has_optimistic_conflict,
    raise_sync_conflict,
    record_idempotent_response,
)
from app.modules.auth.models import User
from app.modules.grades.models import (
    StudentFormativeGrade,
    StudentGrade,
    SubjectAssessmentConfig,
    SubjectUnitConfig,
)
from app.modules.grades.schemas import (
    AccumulationResponse,
    AccumulationStudentRow,
    AssessmentGradesResponse,
    AssessmentStudentGradeRow,
    AssessmentType,
    BatchAssessmentGradeRequest,
    BatchAssessmentGradeResponse,
    BatchFormativeGradeRequest,
    BatchFormativeGradeResponse,
    BatchUhGradeRequest,
    BatchUhGradeResponse,
    FormativeConfigResponse,
    FormativeConfigUpsert,
    FormativeGradesResponse,
    FormativeStudentRow,
    GradeClassroomOption,
    GradeOptionsResponse,
    GradeSubjectOption,
    SubjectAssessmentConfigOut,
    SubjectAssessmentConfigUpsert,
    UhGradesResponse,
    UnitConfigItem,
)
from app.modules.students.models import Classroom, Student
from app.modules.students.schemas import normalize_name
from app.modules.teaching.models import Subject, TeacherAssignment

router = APIRouter(prefix="/grades", tags=["grades"])

DEFAULT_UH_COUNT = 6
DEFAULT_UNIT_COUNT = 4
DEFAULT_FORMATIVE_COUNT = 4


def _owner_filter(owner_id: uuid.UUID | None, model_cls=StudentGrade):
    return model_cls.owner_id == owner_id if owner_id is not None else model_cls.owner_id.is_(None)


def _get_teacher_assignments(
    db: Session,
    teacher_id: uuid.UUID,
    academic_year: str | None = None,
) -> list[TeacherAssignment]:
    stmt = (
        select(TeacherAssignment)
        .options(
            joinedload(TeacherAssignment.classrooms),
            joinedload(TeacherAssignment.subjects),
        )
        .where(
            TeacherAssignment.teacher_id == teacher_id,
            TeacherAssignment.active.is_(True),
        )
    )
    if academic_year and academic_year.strip():
        stmt = stmt.where(TeacherAssignment.academic_year == academic_year.strip())
    return list(db.scalars(stmt).unique().all())


def _resolve_grade_access(
    db: Session,
    current_user: User,
    subject_id: uuid.UUID,
    classroom_id: uuid.UUID | None = None,
    academic_year: str | None = None,
) -> tuple[Subject, set[uuid.UUID] | None]:
    """Validate subject existence/activity and enforce teacher assignment scope for 'pengguna'."""
    subject = db.get(Subject, subject_id)
    if not subject:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mata pelajaran tidak ditemukan.")
    if not subject.active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Mata pelajaran '{subject.name}' sedang nonaktif.",
        )

    if current_user.role != "pengguna":
        return subject, None

    assignments = _get_teacher_assignments(db, current_user.id, academic_year)
    matching = [
        a for a in assignments if any(s.id == subject_id and s.active for s in a.subjects)
    ]
    if not matching:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Anda tidak memiliki penugasan aktif untuk mata pelajaran ini.",
        )

    allowed_classroom_ids = {c.id for a in matching for c in a.classrooms if c.active}
    if not allowed_classroom_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tidak ada kelas aktif yang ditugaskan untuk mata pelajaran ini.",
        )

    if classroom_id is not None and classroom_id not in allowed_classroom_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Anda tidak ditugaskan untuk mengelola nilai kelas ini pada mata pelajaran tersebut.",
        )

    return subject, allowed_classroom_ids


def _get_subject_config(
    db: Session,
    subject_id: uuid.UUID,
    academic_year: str,
    semester: int,
) -> SubjectAssessmentConfig | None:
    return db.scalar(
        select(SubjectAssessmentConfig).where(
            SubjectAssessmentConfig.subject_id == subject_id,
            SubjectAssessmentConfig.academic_year == academic_year,
            SubjectAssessmentConfig.semester == semester,
        )
    )


def _get_unit_configs_map(
    db: Session,
    subject_id: uuid.UUID,
    academic_year: str,
    semester: int,
) -> dict[int, SubjectUnitConfig]:
    rows = db.scalars(
        select(SubjectUnitConfig).where(
            SubjectUnitConfig.subject_id == subject_id,
            SubjectUnitConfig.academic_year == academic_year,
            SubjectUnitConfig.semester == semester,
        )
    ).all()
    return {row.unit_number: row for row in rows}


def _validate_active_students_in_scope(
    db: Session,
    student_ids: list[uuid.UUID],
    allowed_classroom_ids: set[uuid.UUID] | None,
) -> dict[uuid.UUID, Student]:
    active_students = {
        s.id: s
        for s in db.scalars(
            select(Student).where(Student.id.in_(student_ids), Student.active.is_(True))
        ).all()
    }
    if len(active_students) != len(set(student_ids)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ada siswa yang tidak ditemukan atau tidak aktif.",
        )

    if allowed_classroom_ids is not None:
        unauthorized = [
            s.name for s in active_students.values() if s.classroom_id not in allowed_classroom_ids
        ]
        if unauthorized:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Ada siswa dari kelas yang tidak ditugaskan kepada Anda untuk mata pelajaran ini.",
            )
    return active_students


def _query_active_students(
    db: Session,
    classroom_id: uuid.UUID | None,
    q: str | None,
    allowed_classroom_ids: set[uuid.UUID] | None = None,
):
    stmt = (
        select(Student, Classroom.name)
        .join(Classroom, Student.classroom_id == Classroom.id)
        .where(Student.active.is_(True), Classroom.active.is_(True))
    )
    if allowed_classroom_ids is not None:
        if not allowed_classroom_ids:
            return []
        stmt = stmt.where(Student.classroom_id.in_(allowed_classroom_ids))
    if classroom_id is not None:
        stmt = stmt.where(Student.classroom_id == classroom_id)
    if q and q.strip():
        stmt = stmt.where(Student.name_normalized.like(f"%{normalize_name(q)}%"))
    return db.execute(stmt.order_by(Classroom.name.asc(), Student.name.asc())).all()


def _load_assessment_grades(
    db: Session,
    current_user: User,
    subject_id: uuid.UUID,
    academic_year: str,
    semester: int,
    assessment_type: AssessmentType,
    uh_number: int | None,
    classroom_id: uuid.UUID | None,
    q: str | None,
) -> AssessmentGradesResponse:
    clean_year = academic_year.strip()
    subject, allowed_classroom_ids = _resolve_grade_access(
        db, current_user, subject_id, classroom_id, clean_year
    )
    config = _get_subject_config(db, subject_id, clean_year, semester)
    uh_count = config.uh_count if config else DEFAULT_UH_COUNT

    if assessment_type == "UH":
        if uh_number is None or uh_number < 1:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Nomor UH tidak valid.")
        if uh_number > uh_count:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Jumlah Ulangan Harian untuk {subject.name} diatur sebanyak {uh_count}.",
            )
    elif assessment_type == "UAS_PRACTICE" and not (config and config.uas_practice_enabled):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"UAS Praktik belum diaktifkan untuk {subject.name}.",
        )

    owner_id = resolve_owner_id(current_user)
    student_rows = _query_active_students(db, classroom_id, q, allowed_classroom_ids)
    student_ids = [s.id for s, _ in student_rows]

    grade_map: dict[uuid.UUID, StudentGrade] = {}
    if student_ids:
        stmt = select(StudentGrade).where(
            _owner_filter(owner_id),
            StudentGrade.subject_id == subject_id,
            StudentGrade.academic_year == clean_year,
            StudentGrade.semester == semester,
            StudentGrade.assessment_type == assessment_type,
            StudentGrade.student_id.in_(student_ids),
        )
        if assessment_type == "UH":
            stmt = stmt.where(StudentGrade.uh_number == uh_number)
        else:
            stmt = stmt.where(StudentGrade.uh_number.is_(None))

        grade_map = {g.student_id: g for g in db.scalars(stmt).all()}

    items: list[AssessmentStudentGradeRow] = []
    filled_count = 0
    for student, cls_name in student_rows:
        g = grade_map.get(student.id)
        score = g.score if g else None
        if score is not None:
            filled_count += 1
        items.append(
            AssessmentStudentGradeRow(
                student_id=student.id,
                student_name=student.name,
                classroom_id=student.classroom_id,
                classroom_name=cls_name,
                score=score,
                updated_at=g.updated_at if g else None,
            )
        )

    return AssessmentGradesResponse(
        subject_id=subject.id,
        subject_name=subject.name,
        academic_year=clean_year,
        semester=semester,
        assessment_type=assessment_type,
        uh_number=uh_number if assessment_type == "UH" else None,
        uh_count=uh_count,
        filled_count=filled_count,
        unfilled_count=len(items) - filled_count,
        students=items,
    )


def _save_assessment_grades(
    db: Session,
    current_user: User,
    payload: BatchAssessmentGradeRequest,
) -> BatchAssessmentGradeResponse:
    cached_resp = get_idempotent_response(
        db, current_user.id, payload.client_mutation_id, BatchAssessmentGradeResponse
    )
    if cached_resp is not None:
        return cached_resp

    clean_year = payload.academic_year.strip()
    subject, allowed_classroom_ids = _resolve_grade_access(
        db, current_user, payload.subject_id, None, clean_year
    )

    if payload.assessment_type == "UH":
        config = _get_subject_config(db, payload.subject_id, clean_year, payload.semester)
        uh_count = config.uh_count if config else DEFAULT_UH_COUNT
        if payload.uh_number is None or payload.uh_number > uh_count:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Nomor UH melebihi batas konfigurasi ({uh_count}) untuk {subject.name}.",
            )
    elif payload.assessment_type == "UAS_PRACTICE":
        config = _get_subject_config(db, payload.subject_id, clean_year, payload.semester)
        if not (config and config.uas_practice_enabled):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"UAS Praktik belum diaktifkan untuk {subject.name}.",
            )

    student_ids = [item.student_id for item in payload.records]
    active_students = _validate_active_students_in_scope(db, student_ids, allowed_classroom_ids)

    owner_id = resolve_owner_id(current_user)
    existing_stmt = select(StudentGrade).where(
        _owner_filter(owner_id),
        StudentGrade.subject_id == payload.subject_id,
        StudentGrade.academic_year == clean_year,
        StudentGrade.semester == payload.semester,
        StudentGrade.assessment_type == payload.assessment_type,
        StudentGrade.student_id.in_(student_ids),
    )
    if payload.assessment_type == "UH":
        existing_stmt = existing_stmt.where(StudentGrade.uh_number == payload.uh_number)
    else:
        existing_stmt = existing_stmt.where(StudentGrade.uh_number.is_(None))

    existing_map = {g.student_id: g for g in db.scalars(existing_stmt).all()}

    if payload.check_conflicts and not payload.force_overwrite:
        conflicts = []
        for item in payload.records:
            existing = existing_map.get(item.student_id)
            if existing and has_optimistic_conflict(existing.updated_at, item.base_updated_at):
                student = active_students[item.student_id]
                conflicts.append(
                    {
                        "student_id": str(item.student_id),
                        "student_name": student.name,
                        "field": f"{payload.assessment_type}"
                        + (f" {payload.uh_number}" if payload.uh_number else ""),
                        "local_value": item.score,
                        "server_value": existing.score,
                        "server_updated_at": existing.updated_at.isoformat(),
                    }
                )
        if conflicts:
            raise_sync_conflict(conflicts)

    now = datetime.now(UTC)
    try:
        for item in payload.records:
            student = active_students[item.student_id]
            existing = existing_map.get(item.student_id)
            if existing:
                existing.score = item.score
                existing.classroom_id = student.classroom_id
                existing.updated_by = current_user.id
                existing.updated_at = now
            elif item.score is not None:
                db.add(
                    StudentGrade(
                        owner_id=owner_id,
                        student_id=item.student_id,
                        classroom_id=student.classroom_id,
                        subject_id=payload.subject_id,
                        academic_year=clean_year,
                        semester=payload.semester,
                        assessment_type=payload.assessment_type,
                        uh_number=payload.uh_number if payload.assessment_type == "UH" else None,
                        score=item.score,
                        created_by=current_user.id,
                        updated_by=current_user.id,
                        created_at=now,
                        updated_at=now,
                    )
                )
        resp = BatchAssessmentGradeResponse(
            subject_id=payload.subject_id,
            academic_year=clean_year,
            semester=payload.semester,
            assessment_type=payload.assessment_type,
            uh_number=payload.uh_number if payload.assessment_type == "UH" else None,
            saved_count=len(payload.records),
        )
        record_idempotent_response(
            db, current_user.id, payload.client_mutation_id, "grade_assessment_batch", resp
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal menyimpan nilai: {exc}",
        )

    return resp


@router.get("/options", response_model=GradeOptionsResponse)
def get_grade_options(
    academic_year: str | None = Query(default=None),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    counts = dict(
        db.execute(
            select(Student.classroom_id, func.count(Student.id))
            .where(Student.active.is_(True))
            .group_by(Student.classroom_id)
        ).all()
    )

    if current_user.role == "pengguna":
        all_assignments = _get_teacher_assignments(db, current_user.id, None)
        academic_years = sorted({a.academic_year for a in all_assignments}, reverse=True)
        filtered = (
            [a for a in all_assignments if a.academic_year == academic_year.strip()]
            if academic_year and academic_year.strip()
            else all_assignments
        )

        subject_map: dict[uuid.UUID, Subject] = {}
        subject_years: dict[uuid.UUID, set[str]] = {}
        classroom_map: dict[uuid.UUID, Classroom] = {}
        subject_classrooms: dict[str, set[uuid.UUID]] = {}

        for a in filtered:
            active_cls = [c for c in a.classrooms if c.active]
            for c in active_cls:
                classroom_map[c.id] = c
            for s in a.subjects:
                if not s.active:
                    continue
                subject_map[s.id] = s
                subject_years.setdefault(s.id, set()).add(a.academic_year)
                sc_set = subject_classrooms.setdefault(str(s.id), set())
                for c in active_cls:
                    sc_set.add(c.id)

        subjects_out = [
            GradeSubjectOption(
                id=s.id,
                code=s.code,
                name=s.name,
                academic_years=sorted(subject_years.get(s.id, set()), reverse=True),
            )
            for s in sorted(subject_map.values(), key=lambda item: item.name.lower())
        ]
        classrooms_out = [
            GradeClassroomOption(
                id=c.id,
                name=c.name,
                grade_level=c.grade_level,
                academic_year=c.academic_year,
                student_count=int(counts.get(c.id, 0)),
            )
            for c in sorted(
                classroom_map.values(),
                key=lambda item: (item.grade_level is None, item.grade_level or 0, item.name.lower()),
            )
        ]
        return GradeOptionsResponse(
            role=current_user.role,
            has_assignment=len(all_assignments) > 0,
            academic_years=academic_years,
            subjects=subjects_out,
            classrooms=classrooms_out,
            subject_classrooms={
                sid: sorted(cids, key=str) for sid, cids in subject_classrooms.items()
            },
        )

    # Admin & Petugas: all active subjects & classrooms
    active_subjects = list(
        db.scalars(select(Subject).where(Subject.active.is_(True)).order_by(Subject.name.asc())).all()
    )
    cls_stmt = select(Classroom).where(Classroom.active.is_(True))
    all_active_cls = list(
        db.scalars(cls_stmt.order_by(Classroom.grade_level.asc().nulls_last(), Classroom.name.asc())).all()
    )
    academic_years = sorted({c.academic_year for c in all_active_cls}, reverse=True)
    if academic_year and academic_year.strip():
        target_year = academic_year.strip()
        all_active_cls = [c for c in all_active_cls if c.academic_year == target_year]

    return GradeOptionsResponse(
        role=current_user.role,
        has_assignment=True,
        academic_years=academic_years,
        subjects=[
            GradeSubjectOption(id=s.id, code=s.code, name=s.name, academic_years=academic_years)
            for s in active_subjects
        ],
        classrooms=[
            GradeClassroomOption(
                id=c.id,
                name=c.name,
                grade_level=c.grade_level,
                academic_year=c.academic_year,
                student_count=int(counts.get(c.id, 0)),
            )
            for c in all_active_cls
        ],
        subject_classrooms={},
    )


@router.get("/config", response_model=SubjectAssessmentConfigOut)
def get_subject_assessment_config(
    subject_id: uuid.UUID = Query(...),
    academic_year: str = Query(default="2026/2027", min_length=4, max_length=30),
    semester: int = Query(default=1, ge=1, le=2),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    clean_year = academic_year.strip()
    subject, _ = _resolve_grade_access(db, current_user, subject_id, None, clean_year)
    config = _get_subject_config(db, subject_id, clean_year, semester)

    return SubjectAssessmentConfigOut(
        subject_id=subject.id,
        subject_name=subject.name,
        academic_year=clean_year,
        semester=semester,
        uh_count=config.uh_count if config else DEFAULT_UH_COUNT,
        unit_count=config.unit_count if config else DEFAULT_UNIT_COUNT,
        uas_practice_enabled=config.uas_practice_enabled if config else False,
        uh_weight=config.uh_weight if config else None,
        formative_weight=config.formative_weight if config else None,
        uts_weight=config.uts_weight if config else None,
        uas_weight=config.uas_weight if config else None,
        punctuality_weight=config.punctuality_weight if config else None,
        is_configured=config is not None,
        can_edit=current_user.role in ("admin", "pengguna"),
        updated_at=config.updated_at if config else None,
    )


@router.put("/config", response_model=SubjectAssessmentConfigOut)
def upsert_subject_assessment_config(
    payload: SubjectAssessmentConfigUpsert,
    current_user: User = Depends(require_roles("admin", "pengguna")),
    db: Session = Depends(get_db),
):
    clean_year = payload.academic_year.strip()
    subject, _ = _resolve_grade_access(db, current_user, payload.subject_id, None, clean_year)
    config = _get_subject_config(db, payload.subject_id, clean_year, payload.semester)

    now = datetime.now(UTC)
    if config:
        config.uh_count = payload.uh_count
        config.unit_count = payload.unit_count
        config.uas_practice_enabled = payload.uas_practice_enabled
        config.uh_weight = payload.uh_weight
        config.formative_weight = payload.formative_weight
        config.uts_weight = payload.uts_weight
        config.uas_weight = payload.uas_weight
        config.punctuality_weight = payload.punctuality_weight
        config.updated_by = current_user.id
        config.updated_at = now
    else:
        config = SubjectAssessmentConfig(
            subject_id=payload.subject_id,
            academic_year=clean_year,
            semester=payload.semester,
            uh_count=payload.uh_count,
            unit_count=payload.unit_count,
            uas_practice_enabled=payload.uas_practice_enabled,
            uh_weight=payload.uh_weight,
            formative_weight=payload.formative_weight,
            uts_weight=payload.uts_weight,
            uas_weight=payload.uas_weight,
            punctuality_weight=payload.punctuality_weight,
            updated_by=current_user.id,
            created_at=now,
            updated_at=now,
        )
        db.add(config)

    db.commit()
    db.refresh(config)

    return SubjectAssessmentConfigOut(
        subject_id=subject.id,
        subject_name=subject.name,
        academic_year=clean_year,
        semester=payload.semester,
        uh_count=config.uh_count,
        unit_count=config.unit_count,
        uas_practice_enabled=config.uas_practice_enabled,
        uh_weight=config.uh_weight,
        formative_weight=config.formative_weight,
        uts_weight=config.uts_weight,
        uas_weight=config.uas_weight,
        punctuality_weight=config.punctuality_weight,
        is_configured=True,
        can_edit=True,
        updated_at=config.updated_at,
    )


@router.get("/assessment", response_model=AssessmentGradesResponse)
def get_assessment_grades(
    subject_id: uuid.UUID = Query(...),
    academic_year: str = Query(default="2026/2027", min_length=4, max_length=30),
    semester: int = Query(default=1, ge=1, le=2),
    assessment_type: AssessmentType = Query(default="UH"),
    uh_number: int | None = Query(default=None, ge=1, le=20),
    classroom_id: uuid.UUID | None = Query(default=None),
    q: str | None = Query(default=None),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    return _load_assessment_grades(
        db=db,
        current_user=current_user,
        subject_id=subject_id,
        academic_year=academic_year,
        semester=semester,
        assessment_type=assessment_type,
        uh_number=uh_number,
        classroom_id=classroom_id,
        q=q,
    )


@router.put("/assessment/batch", response_model=BatchAssessmentGradeResponse)
def upsert_assessment_grades_batch(
    payload: BatchAssessmentGradeRequest,
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    return _save_assessment_grades(db=db, current_user=current_user, payload=payload)


# Backward-compatible UH endpoints
@router.get("/uh", response_model=UhGradesResponse)
def get_uh_grades(
    subject_id: uuid.UUID = Query(...),
    uh_number: int = Query(..., ge=1, le=20),
    classroom_id: uuid.UUID | None = Query(default=None),
    academic_year: str = Query(default="2026/2027", min_length=4, max_length=30),
    semester: int = Query(default=1, ge=1, le=2),
    q: str | None = Query(default=None),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    res = _load_assessment_grades(
        db=db,
        current_user=current_user,
        subject_id=subject_id,
        academic_year=academic_year,
        semester=semester,
        assessment_type="UH",
        uh_number=uh_number,
        classroom_id=classroom_id,
        q=q,
    )
    return UhGradesResponse(
        subject_id=res.subject_id,
        subject_name=res.subject_name,
        uh_number=uh_number,
        filled_count=res.filled_count,
        unfilled_count=res.unfilled_count,
        students=res.students,
    )


@router.put("/uh/batch", response_model=BatchUhGradeResponse)
def upsert_uh_grades_batch(
    payload: BatchUhGradeRequest,
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    res = _save_assessment_grades(
        db=db,
        current_user=current_user,
        payload=BatchAssessmentGradeRequest(
            subject_id=payload.subject_id,
            academic_year=payload.academic_year,
            semester=payload.semester,
            assessment_type="UH",
            uh_number=payload.uh_number,
            records=payload.records,
        ),
    )
    return BatchUhGradeResponse(
        subject_id=res.subject_id,
        uh_number=payload.uh_number,
        saved_count=res.saved_count,
    )


@router.get("/formative/config", response_model=FormativeConfigResponse)
def get_formative_config(
    subject_id: uuid.UUID = Query(...),
    academic_year: str = Query(default="2026/2027", min_length=4, max_length=30),
    semester: int = Query(default=1, ge=1, le=2),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    clean_year = academic_year.strip()
    subject, _ = _resolve_grade_access(db, current_user, subject_id, None, clean_year)
    config = _get_subject_config(db, subject_id, clean_year, semester)
    unit_count = config.unit_count if config else DEFAULT_UNIT_COUNT
    unit_map = _get_unit_configs_map(db, subject_id, clean_year, semester)

    units = [
        UnitConfigItem(
            unit_number=u,
            formative_count=unit_map[u].formative_count if u in unit_map else DEFAULT_FORMATIVE_COUNT,
            is_configured=u in unit_map,
            updated_at=unit_map[u].updated_at if u in unit_map else None,
        )
        for u in range(1, unit_count + 1)
    ]

    return FormativeConfigResponse(
        subject_id=subject.id,
        subject_name=subject.name,
        academic_year=clean_year,
        semester=semester,
        unit_count=unit_count,
        units=units,
        can_edit=current_user.role in ("admin", "pengguna"),
    )


@router.put("/formative/config", response_model=FormativeConfigResponse)
def upsert_formative_config(
    payload: FormativeConfigUpsert,
    current_user: User = Depends(require_roles("admin", "pengguna")),
    db: Session = Depends(get_db),
):
    clean_year = payload.academic_year.strip()
    subject, _ = _resolve_grade_access(db, current_user, payload.subject_id, None, clean_year)
    config = _get_subject_config(db, payload.subject_id, clean_year, payload.semester)

    now = datetime.now(UTC)
    if payload.unit_count is not None:
        if config:
            config.unit_count = payload.unit_count
            config.updated_by = current_user.id
            config.updated_at = now
        else:
            config = SubjectAssessmentConfig(
                subject_id=payload.subject_id,
                academic_year=clean_year,
                semester=payload.semester,
                uh_count=DEFAULT_UH_COUNT,
                unit_count=payload.unit_count,
                updated_by=current_user.id,
                created_at=now,
                updated_at=now,
            )
            db.add(config)
        db.flush()

    effective_unit_count = payload.unit_count or (config.unit_count if config else DEFAULT_UNIT_COUNT)

    if payload.unit_number is not None and payload.formative_count is not None:
        if payload.unit_number > effective_unit_count:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Nomor Unit ({payload.unit_number}) melebihi jumlah Unit ({effective_unit_count}).",
            )
        unit_cfg = db.scalar(
            select(SubjectUnitConfig).where(
                SubjectUnitConfig.subject_id == payload.subject_id,
                SubjectUnitConfig.academic_year == clean_year,
                SubjectUnitConfig.semester == payload.semester,
                SubjectUnitConfig.unit_number == payload.unit_number,
            )
        )
        if unit_cfg:
            unit_cfg.formative_count = payload.formative_count
            unit_cfg.updated_by = current_user.id
            unit_cfg.updated_at = now
        else:
            db.add(
                SubjectUnitConfig(
                    subject_id=payload.subject_id,
                    academic_year=clean_year,
                    semester=payload.semester,
                    unit_number=payload.unit_number,
                    formative_count=payload.formative_count,
                    updated_by=current_user.id,
                    created_at=now,
                    updated_at=now,
                )
            )

    db.commit()
    unit_map = _get_unit_configs_map(db, payload.subject_id, clean_year, payload.semester)
    units = [
        UnitConfigItem(
            unit_number=u,
            formative_count=unit_map[u].formative_count if u in unit_map else DEFAULT_FORMATIVE_COUNT,
            is_configured=u in unit_map,
            updated_at=unit_map[u].updated_at if u in unit_map else None,
        )
        for u in range(1, effective_unit_count + 1)
    ]

    return FormativeConfigResponse(
        subject_id=subject.id,
        subject_name=subject.name,
        academic_year=clean_year,
        semester=payload.semester,
        unit_count=effective_unit_count,
        units=units,
        can_edit=True,
    )


@router.get("/formative", response_model=FormativeGradesResponse)
def get_formative_grades(
    subject_id: uuid.UUID = Query(...),
    unit_number: int = Query(default=1, ge=1, le=20),
    classroom_id: uuid.UUID | None = Query(default=None),
    academic_year: str = Query(default="2026/2027", min_length=4, max_length=30),
    semester: int = Query(default=1, ge=1, le=2),
    q: str | None = Query(default=None),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    clean_year = academic_year.strip()
    subject, allowed_classroom_ids = _resolve_grade_access(
        db, current_user, subject_id, classroom_id, clean_year
    )
    config = _get_subject_config(db, subject_id, clean_year, semester)
    unit_count = config.unit_count if config else DEFAULT_UNIT_COUNT
    if unit_number > unit_count:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Jumlah Unit untuk {subject.name} diatur sebanyak {unit_count}.",
        )

    unit_map = _get_unit_configs_map(db, subject_id, clean_year, semester)
    formative_count = unit_map[unit_number].formative_count if unit_number in unit_map else DEFAULT_FORMATIVE_COUNT

    owner_id = resolve_owner_id(current_user)
    student_rows = _query_active_students(db, classroom_id, q, allowed_classroom_ids)
    student_ids = [s.id for s, _ in student_rows]

    scores_by_student: dict[uuid.UUID, dict[int, int | None]] = {sid: {} for sid in student_ids}
    updated_by_student: dict[uuid.UUID, dict[int, datetime | None]] = {sid: {} for sid in student_ids}
    if student_ids:
        for g in db.scalars(
            select(StudentFormativeGrade).where(
                _owner_filter(owner_id, StudentFormativeGrade),
                StudentFormativeGrade.subject_id == subject_id,
                StudentFormativeGrade.academic_year == clean_year,
                StudentFormativeGrade.semester == semester,
                StudentFormativeGrade.unit_number == unit_number,
                StudentFormativeGrade.student_id.in_(student_ids),
            )
        ).all():
            scores_by_student[g.student_id][g.formative_number] = g.score
            updated_by_student[g.student_id][g.formative_number] = g.updated_at

    rows: list[FormativeStudentRow] = []
    for student, cls_name in student_rows:
        smap = scores_by_student[student.id]
        umap = updated_by_student[student.id]
        scores = {str(i): smap.get(i) for i in range(1, formative_count + 1)}
        updated_at_map = {str(i): umap.get(i) for i in range(1, formative_count + 1)}
        filled = [smap[i] for i in range(1, formative_count + 1) if smap.get(i) is not None]
        filled_count = len(filled)
        unit_avg = round(sum(filled) / filled_count, 1) if filled_count > 0 else None
        rows.append(
            FormativeStudentRow(
                student_id=student.id,
                student_name=student.name,
                classroom_id=student.classroom_id,
                classroom_name=cls_name,
                scores=scores,
                updated_at_map=updated_at_map,
                filled_count=filled_count,
                unit_average=unit_avg,
            )
        )

    return FormativeGradesResponse(
        subject_id=subject.id,
        subject_name=subject.name,
        academic_year=clean_year,
        semester=semester,
        unit_number=unit_number,
        unit_count=unit_count,
        formative_count=formative_count,
        students=rows,
    )


@router.put("/formative/batch", response_model=BatchFormativeGradeResponse)
def upsert_formative_grades_batch(
    payload: BatchFormativeGradeRequest,
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    cached_resp = get_idempotent_response(
        db, current_user.id, payload.client_mutation_id, BatchFormativeGradeResponse
    )
    if cached_resp is not None:
        return cached_resp

    clean_year = payload.academic_year.strip()
    subject, allowed_classroom_ids = _resolve_grade_access(
        db, current_user, payload.subject_id, None, clean_year
    )
    config = _get_subject_config(db, payload.subject_id, clean_year, payload.semester)
    unit_count = config.unit_count if config else DEFAULT_UNIT_COUNT
    if payload.unit_number > unit_count:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Nomor Unit melebihi batas konfigurasi ({unit_count}) untuk {subject.name}.",
        )

    unit_map = _get_unit_configs_map(db, payload.subject_id, clean_year, payload.semester)
    formative_count = (
        unit_map[payload.unit_number].formative_count
        if payload.unit_number in unit_map
        else DEFAULT_FORMATIVE_COUNT
    )
    for item in payload.records:
        if item.formative_number > formative_count:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Nomor formatif ({item.formative_number}) melebihi jumlah penilaian formatif "
                    f"Unit {payload.unit_number} ({formative_count})."
                ),
            )

    student_ids = [item.student_id for item in payload.records]
    active_students = _validate_active_students_in_scope(db, student_ids, allowed_classroom_ids)

    owner_id = resolve_owner_id(current_user)
    existing_map: dict[tuple[uuid.UUID, int], StudentFormativeGrade] = {
        (g.student_id, g.formative_number): g
        for g in db.scalars(
            select(StudentFormativeGrade).where(
                _owner_filter(owner_id, StudentFormativeGrade),
                StudentFormativeGrade.subject_id == payload.subject_id,
                StudentFormativeGrade.academic_year == clean_year,
                StudentFormativeGrade.semester == payload.semester,
                StudentFormativeGrade.unit_number == payload.unit_number,
                StudentFormativeGrade.student_id.in_(student_ids),
            )
        ).all()
    }

    if payload.check_conflicts and not payload.force_overwrite:
        conflicts = []
        for item in payload.records:
            existing = existing_map.get((item.student_id, item.formative_number))
            if existing and has_optimistic_conflict(existing.updated_at, item.base_updated_at):
                student = active_students[item.student_id]
                conflicts.append(
                    {
                        "student_id": str(item.student_id),
                        "student_name": student.name,
                        "field": f"Unit {payload.unit_number} F{item.formative_number}",
                        "local_value": item.score,
                        "server_value": existing.score,
                        "server_updated_at": existing.updated_at.isoformat(),
                    }
                )
        if conflicts:
            raise_sync_conflict(conflicts)

    now = datetime.now(UTC)
    try:
        for item in payload.records:
            student = active_students[item.student_id]
            key = (item.student_id, item.formative_number)
            existing = existing_map.get(key)
            if existing:
                existing.score = item.score
                existing.classroom_id = student.classroom_id
                existing.updated_by = current_user.id
                existing.updated_at = now
            elif item.score is not None:
                db.add(
                    StudentFormativeGrade(
                        owner_id=owner_id,
                        student_id=item.student_id,
                        classroom_id=student.classroom_id,
                        subject_id=payload.subject_id,
                        academic_year=clean_year,
                        semester=payload.semester,
                        unit_number=payload.unit_number,
                        formative_number=item.formative_number,
                        score=item.score,
                        created_by=current_user.id,
                        updated_by=current_user.id,
                        created_at=now,
                        updated_at=now,
                    )
                )
        resp = BatchFormativeGradeResponse(
            subject_id=payload.subject_id,
            academic_year=clean_year,
            semester=payload.semester,
            unit_number=payload.unit_number,
            saved_count=len(payload.records),
        )
        record_idempotent_response(
            db, current_user.id, payload.client_mutation_id, "grade_formative_batch", resp
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal menyimpan nilai formatif: {exc}",
        )

    return resp


@router.get("/accumulation", response_model=AccumulationResponse)
def get_grades_accumulation(
    subject_id: uuid.UUID = Query(...),
    classroom_id: uuid.UUID | None = Query(default=None),
    academic_year: str = Query(default="2026/2027", min_length=4, max_length=30),
    semester: int = Query(default=1, ge=1, le=2),
    q: str | None = Query(default=None),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    clean_year = academic_year.strip()
    subject, allowed_classroom_ids = _resolve_grade_access(
        db, current_user, subject_id, classroom_id, clean_year
    )
    config = _get_subject_config(db, subject_id, clean_year, semester)
    uh_count = config.uh_count if config else DEFAULT_UH_COUNT
    unit_count = config.unit_count if config else DEFAULT_UNIT_COUNT
    uas_practice_enabled = config.uas_practice_enabled if config else False
    uh_weight = config.uh_weight if config else None
    formative_weight = config.formative_weight if config else None
    uts_weight = config.uts_weight if config else None
    uas_weight = config.uas_weight if config else None
    punctuality_weight = config.punctuality_weight if config else None

    unit_map = _get_unit_configs_map(db, subject_id, clean_year, semester)

    owner_id = resolve_owner_id(current_user)
    student_rows = _query_active_students(db, classroom_id, q, allowed_classroom_ids)
    student_ids = [s.id for s, _ in student_rows]

    uh_by_student: dict[uuid.UUID, dict[int, int | None]] = {sid: {} for sid in student_ids}
    uts_by_student: dict[uuid.UUID, int | None] = {}
    uas_written_by_student: dict[uuid.UUID, int | None] = {}
    uas_practice_by_student: dict[uuid.UUID, int | None] = {}
    punctuality_by_student: dict[uuid.UUID, int | None] = {}
    formative_by_student: dict[uuid.UUID, dict[int, dict[int, int | None]]] = {
        sid: {} for sid in student_ids
    }

    if student_ids:
        for g in db.scalars(
            select(StudentGrade).where(
                _owner_filter(owner_id, StudentGrade),
                StudentGrade.subject_id == subject_id,
                StudentGrade.academic_year == clean_year,
                StudentGrade.semester == semester,
                StudentGrade.student_id.in_(student_ids),
            )
        ).all():
            if g.assessment_type == "UH" and g.uh_number is not None:
                uh_by_student[g.student_id][g.uh_number] = g.score
            elif g.assessment_type == "UTS":
                uts_by_student[g.student_id] = g.score
            elif g.assessment_type == "UAS":
                uas_written_by_student[g.student_id] = g.score
            elif g.assessment_type == "UAS_PRACTICE":
                uas_practice_by_student[g.student_id] = g.score
            elif g.assessment_type == "PUNCTUALITY":
                punctuality_by_student[g.student_id] = g.score

        for fg in db.scalars(
            select(StudentFormativeGrade).where(
                _owner_filter(owner_id, StudentFormativeGrade),
                StudentFormativeGrade.subject_id == subject_id,
                StudentFormativeGrade.academic_year == clean_year,
                StudentFormativeGrade.semester == semester,
                StudentFormativeGrade.unit_number <= unit_count,
                StudentFormativeGrade.student_id.in_(student_ids),
            )
        ).all():
            formative_by_student[fg.student_id].setdefault(fg.unit_number, {})[fg.formative_number] = fg.score

    weights_ready = (
        uh_weight is not None
        and formative_weight is not None
        and uts_weight is not None
        and uas_weight is not None
        and punctuality_weight is not None
    )

    rows: list[AccumulationStudentRow] = []
    for student, cls_name in student_rows:
        smap = uh_by_student[student.id]
        uh_scores = {str(i): smap.get(i) for i in range(1, uh_count + 1)}
        filled_scores = [smap[i] for i in range(1, uh_count + 1) if smap.get(i) is not None]
        uh_filled_count = len(filled_scores)
        uh_avg = round(sum(filled_scores) / uh_filled_count, 1) if uh_filled_count > 0 else None

        unit_averages: dict[str, float | None] = {}
        filled_unit_avgs: list[float] = []
        fmap = formative_by_student[student.id]
        for u in range(1, unit_count + 1):
            f_count = unit_map[u].formative_count if u in unit_map else DEFAULT_FORMATIVE_COUNT
            u_scores = fmap.get(u, {})
            u_filled = [u_scores[i] for i in range(1, f_count + 1) if u_scores.get(i) is not None]
            if u_filled:
                u_avg = round(sum(u_filled) / len(u_filled), 1)
                unit_averages[str(u)] = u_avg
                filled_unit_avgs.append(u_avg)
            else:
                unit_averages[str(u)] = None

        formative_avg = (
            round(sum(filled_unit_avgs) / len(filled_unit_avgs), 1) if filled_unit_avgs else None
        )

        uts_score = uts_by_student.get(student.id)
        uas_written_score = uas_written_by_student.get(student.id)
        if uas_practice_enabled:
            uas_practice_score = uas_practice_by_student.get(student.id)
            if uas_written_score is not None and uas_practice_score is not None:
                uas_score: float | None = round((uas_written_score + uas_practice_score) / 2.0, 1)
            else:
                uas_score = None
        else:
            uas_practice_score = None
            uas_score = float(uas_written_score) if uas_written_score is not None else None
        punctuality_score = punctuality_by_student.get(student.id)

        final_score: float | None = None
        if weights_ready:
            has_uh = uh_weight == 0 or uh_avg is not None
            has_formative = formative_weight == 0 or formative_avg is not None
            has_uts = uts_weight == 0 or uts_score is not None
            has_uas = uas_weight == 0 or uas_score is not None
            has_punctuality = punctuality_weight == 0 or punctuality_score is not None
            if has_uh and has_formative and has_uts and has_uas and has_punctuality:
                final_score = round(
                    (
                        (uh_avg or 0.0) * (uh_weight or 0)
                        + (formative_avg or 0.0) * (formative_weight or 0)
                        + (uts_score or 0) * (uts_weight or 0)
                        + (uas_score or 0.0) * (uas_weight or 0)
                        + (punctuality_score or 0) * (punctuality_weight or 0)
                    )
                    / 100.0,
                    1,
                )

        rows.append(
            AccumulationStudentRow(
                student_id=student.id,
                student_name=student.name,
                classroom_id=student.classroom_id,
                classroom_name=cls_name,
                uh_scores=uh_scores,
                uh_filled_count=uh_filled_count,
                uh_average=uh_avg,
                unit_averages=unit_averages,
                formative_average=formative_avg,
                uts_score=uts_score,
                uas_written_score=uas_written_score,
                uas_practice_score=uas_practice_score,
                uas_score=uas_score,
                punctuality_score=punctuality_score,
                final_score=final_score,
            )
        )

    return AccumulationResponse(
        subject_id=subject.id,
        subject_name=subject.name,
        academic_year=clean_year,
        semester=semester,
        uh_count=uh_count,
        unit_count=unit_count,
        uas_practice_enabled=uas_practice_enabled,
        uh_weight=uh_weight,
        formative_weight=formative_weight,
        uts_weight=uts_weight,
        uas_weight=uas_weight,
        punctuality_weight=punctuality_weight,
        rows=rows,
    )
