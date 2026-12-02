import json
from datetime import UTC, datetime
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import require_admin
from app.modules.auth.models import User
from app.modules.importer.models import ImportRun
from app.modules.importer.parser import parse_spreadsheet
from app.modules.importer.schemas import ImportCommitResponse, ImportPreviewResponse, ImportRunOut
from app.modules.students.models import Classroom, Student
from app.modules.students.schemas import normalize_name

router = APIRouter(prefix="/imports", tags=["imports"])


def _annotate_duplicates(db: Session, parsed_rows):
    classrooms = {c.name.lower(): c for c in db.scalars(select(Classroom)).all()}
    existing_students = {
        (s.classroom_id, s.name_normalized): s for s in db.scalars(select(Student)).all()
    }
    dup_count = 0
    for row in parsed_rows:
        cls = classrooms.get(row.classroom_name.lower())
        if cls and (cls.id, normalize_name(row.name)) in existing_students:
            row.status = "duplicate_in_db"
            dup_count += 1
        else:
            row.status = "new"
    return dup_count


@router.post("/preview", response_model=ImportPreviewResponse)
async def preview_import(
    file: UploadFile = File(...),
    mode: str = Form(default="auto"),
    name_col: str | None = Form(default=None),
    classroom_col: str | None = Form(default=None),
    default_classroom: str | None = Form(default=None),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    content = await file.read()
    filename = file.filename or "upload.xlsx"
    parsed = parse_spreadsheet(
        file_bytes=content,
        filename=filename,
        mode=mode,
        name_col=name_col,
        classroom_col=classroom_col,
        default_classroom=default_classroom,
    )
    dup_count = _annotate_duplicates(db, parsed.valid_rows)
    new_count = len(parsed.valid_rows) - dup_count

    return ImportPreviewResponse(
        filename=filename,
        template_type=parsed.template_type,  # type: ignore[arg-type]
        detected_headers=parsed.detected_headers,
        detected_classroom=parsed.detected_classroom,
        detected_homeroom_teacher=parsed.detected_homeroom_teacher,
        detected_academic_year=parsed.detected_academic_year,
        total_rows=len(parsed.valid_rows) + len(parsed.errors),
        valid_count=len(parsed.valid_rows),
        new_count=new_count,
        duplicate_count=dup_count,
        error_count=len(parsed.errors),
        preview_rows=parsed.valid_rows,
        errors=parsed.errors,
    )


@router.post("/commit", response_model=ImportCommitResponse)
async def commit_import(
    file: UploadFile = File(...),
    conflict_policy: str = Form(default="skip"),
    mode: str = Form(default="auto"),
    name_col: str | None = Form(default=None),
    classroom_col: str | None = Form(default=None),
    default_classroom: str | None = Form(default=None),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if conflict_policy not in ("skip", "update", "abort"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Kebijakan konflik tidak valid.")

    started_at = datetime.now(UTC)
    content = await file.read()
    filename = file.filename or "upload.xlsx"
    parsed = parse_spreadsheet(
        file_bytes=content,
        filename=filename,
        mode=mode,
        name_col=name_col,
        classroom_col=classroom_col,
        default_classroom=default_classroom,
    )
    dup_count = _annotate_duplicates(db, parsed.valid_rows)

    if conflict_policy == "abort" and (dup_count > 0 or len(parsed.errors) > 0):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Impor dibatalkan sesuai kebijakan: ditemukan {dup_count} duplikat dan {len(parsed.errors)} baris bermasalah.",
        )

    if not parsed.valid_rows:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tidak ada baris siswa valid untuk diimpor.",
        )

    inserted = 0
    updated = 0
    skipped = 0

    try:
        classroom_cache: dict[str, Classroom] = {
            c.name.lower(): c for c in db.scalars(select(Classroom)).all()
        }

        for row in parsed.valid_rows:
            cls_key = row.classroom_name.lower()
            classroom = classroom_cache.get(cls_key)
            if not classroom:
                classroom = Classroom(
                    name=row.classroom_name.strip(),
                    homeroom_teacher=row.homeroom_teacher,
                    academic_year=row.academic_year,
                    active=True,
                )
                db.add(classroom)
                db.flush()
                classroom_cache[cls_key] = classroom
            elif conflict_policy == "update" and row.homeroom_teacher:
                classroom.homeroom_teacher = row.homeroom_teacher

            norm = normalize_name(row.name)
            existing = db.scalar(
                select(Student).where(
                    Student.classroom_id == classroom.id,
                    Student.name_normalized == norm,
                )
            )
            if existing:
                if conflict_policy == "skip":
                    skipped += 1
                elif conflict_policy == "update":
                    existing.name = row.name.strip()
                    existing.active = True
                    updated += 1
            else:
                db.add(
                    Student(
                        name=row.name.strip(),
                        name_normalized=norm,
                        classroom_id=classroom.id,
                        active=True,
                    )
                )
                inserted += 1

        run = ImportRun(
            filename=filename,
            template_type=parsed.template_type,
            conflict_policy=conflict_policy,
            imported_by=current_admin.id,
            total_rows=len(parsed.valid_rows) + len(parsed.errors),
            inserted_count=inserted,
            updated_count=updated,
            skipped_count=skipped,
            error_count=len(parsed.errors),
            status="success",
            summary_json=json.dumps(
                {
                    "classroom": parsed.detected_classroom,
                    "academic_year": parsed.detected_academic_year,
                }
            ),
            started_at=started_at,
            completed_at=datetime.now(UTC),
        )
        db.add(run)
        db.commit()
        db.refresh(run)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Impor gagal: {exc}")

    return ImportCommitResponse(
        run_id=run.id,
        filename=run.filename,
        template_type=run.template_type,
        conflict_policy=run.conflict_policy,
        inserted_count=inserted,
        updated_count=updated,
        skipped_count=skipped,
        error_count=len(parsed.errors),
        status=run.status,
    )


@router.get("/runs", response_model=list[ImportRunOut])
def list_import_runs(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    return list(db.scalars(select(ImportRun).order_by(ImportRun.started_at.desc()).limit(30)).all())
