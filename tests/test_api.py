import os
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.database import Base, get_db
from app.core.security import hash_password
from app.main import app
from app.modules.auth.models import User


@pytest.fixture(scope="module")
def db_engine():
    settings = get_settings()
    db_url = os.environ.get("TEST_DATABASE_URL", settings.DATABASE_URL)
    engine = create_engine(db_url, pool_pre_ping=True)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client(db_engine):
    TestingSessionLocal = sessionmaker(bind=db_engine, autocommit=False, autoflush=False)

    # Clean all tables between tests
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE arsip_surat, arsip_surat_categories, arsip_surat_jenjang_settings, arsip_surat_counters, "
                "sarana_submission_items, sarana_submissions, "
                "student_formative_grades, subject_unit_configs, "
                "subject_assessment_configs, teacher_assignment_subjects, "
                "teacher_assignment_classrooms, teacher_assignments, subjects, student_grades, "
                "import_runs, attendances, students, classrooms, education_levels, users "
                "RESTART IDENTITY CASCADE"
            )
        )

    with TestingSessionLocal() as db:
        db.add(
            User(
                name="Admin Test",
                username="admin",
                password_hash=hash_password("admin123"),
                role="admin",
                active=True,
            )
        )
        db.add(
            User(
                name="Petugas Test",
                username="petugas",
                password_hash=hash_password("petugas123"),
                role="petugas",
                active=True,
            )
        )
        db.commit()

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    token = res.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_unauthenticated_blocked(client: TestClient):
    assert client.get("/api/students").status_code == 401
    assert client.get("/api/classrooms").status_code == 401
    assert client.get("/api/reports/recap").status_code == 401


def test_rbac_petugas_cannot_import_or_manage_users(client: TestClient):
    headers = _login(client, "petugas", "petugas123")
    assert client.get("/api/auth/users", headers=headers).status_code == 403
    assert client.post("/api/classrooms", json={"name": "Test"}, headers=headers).status_code == 403


def test_import_real_ggis_xlsx_and_conflict_policies(client: TestClient):
    headers = _login(client, "admin", "admin123")
    doc_dir = Path(__file__).resolve().parents[2] / "doc"
    p1_path = doc_dir / "ABSENSI_IT_P1_SWEDEN_TA_2026-2027.xlsx"
    assert p1_path.exists()

    with p1_path.open("rb") as f:
        preview = client.post(
            "/api/imports/preview",
            files={"file": (p1_path.name, f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            headers=headers,
        )
    assert preview.status_code == 200, preview.text
    pdata = preview.json()
    assert pdata["template_type"] == "ggis_xlsx"
    assert pdata["detected_classroom"] == "Primary 1 Sweden"
    assert pdata["valid_count"] == 28
    assert pdata["new_count"] == 28
    assert pdata["error_count"] == 0

    with p1_path.open("rb") as f:
        commit = client.post(
            "/api/imports/commit",
            files={"file": (p1_path.name, f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"conflict_policy": "skip"},
            headers=headers,
        )
    assert commit.status_code == 200, commit.text
    assert commit.json()["inserted_count"] == 28

    # Re-import with abort must fail with 409 and leave count at 28
    with p1_path.open("rb") as f:
        abort_res = client.post(
            "/api/imports/commit",
            files={"file": (p1_path.name, f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"conflict_policy": "abort"},
            headers=headers,
        )
    assert abort_res.status_code == 409

    # Re-import with update must update 28
    with p1_path.open("rb") as f:
        upd_res = client.post(
            "/api/imports/commit",
            files={"file": (p1_path.name, f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"conflict_policy": "update"},
            headers=headers,
        )
    assert upd_res.status_code == 200
    assert upd_res.json()["updated_count"] == 28


def test_attendance_and_monthly_semester_recap_csv(client: TestClient):
    admin_headers = _login(client, "admin", "admin123")
    petugas_headers = _login(client, "petugas", "petugas123")

    cls_res = client.post("/api/classrooms", json={"name": "Primary 3"}, headers=admin_headers)
    assert cls_res.status_code == 201
    cls_id = cls_res.json()["id"]

    s1 = client.post("/api/students", json={"name": "Aisyah", "classroom_id": cls_id}, headers=admin_headers).json()
    s2 = client.post("/api/students", json={"name": "Abid", "classroom_id": cls_id}, headers=admin_headers).json()

    batch = client.put(
        "/api/attendance/batch",
        json={
            "classroom_id": cls_id,
            "attendance_date": "2026-07-13",
            "records": [
                {"student_id": s1["id"], "status": "H"},
                {"student_id": s2["id"], "status": "S", "note": "Demam"},
            ],
        },
        headers=petugas_headers,
    )
    assert batch.status_code == 200, batch.text
    assert batch.json()["counts"]["H"] == 1
    assert batch.json()["counts"]["S"] == 1

    # Monthly view
    monthly = client.get(f"/api/attendance/monthly?classroom_id={cls_id}&year=2026&month=7", headers=petugas_headers)
    assert monthly.status_code == 200
    assert len(monthly.json()["dates"]) == 1

    # Semester 1 recap
    recap = client.get(
        f"/api/reports/recap?period=semester_1&year=2026&classroom_id={cls_id}",
        headers=petugas_headers,
    )
    assert recap.status_code == 200
    rdata = recap.json()
    assert rdata["totals"]["H"] == 1
    assert rdata["totals"]["S"] == 1
    assert rdata["totals"]["attendance_pct"] == 50.0

    # CSV export
    csv_res = client.get(
        f"/api/reports/export.csv?period=semester_1&year=2026&classroom_id={cls_id}",
        headers=petugas_headers,
    )
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert "Aisyah" in csv_res.text


def test_grades_uh_and_accumulation(client: TestClient):
    # Unauthenticated blocked (check before logging in so TestClient has no session cookie)
    assert client.get("/api/grades/options").status_code == 401
    assert client.get("/api/grades/uh?uh_number=1&subject_id=00000000-0000-0000-0000-000000000001").status_code == 401
    assert client.get("/api/grades/accumulation?subject_id=00000000-0000-0000-0000-000000000001").status_code == 401

    admin_headers = _login(client, "admin", "admin123")
    petugas_headers = _login(client, "petugas", "petugas123")

    subj = client.post("/api/teaching/subjects", json={"code": "MTK", "name": "Matematika"}, headers=admin_headers).json()
    cls_res = client.post("/api/classrooms", json={"name": "Primary 2 Iceland"}, headers=admin_headers)
    cls_id = cls_res.json()["id"]
    s1 = client.post("/api/students", json={"name": "Aisha", "classroom_id": cls_id}, headers=admin_headers).json()
    s2 = client.post("/api/students", json={"name": "Ganendra", "classroom_id": cls_id}, headers=admin_headers).json()

    # Out-of-range score must fail validation (422)
    bad = client.put(
        "/api/grades/uh/batch",
        json={"subject_id": subj["id"], "uh_number": 1, "records": [{"student_id": s1["id"], "score": 105}]},
        headers=petugas_headers,
    )
    assert bad.status_code == 422

    # Save UH 1: s1=0 (explicit zero), s2=None (unfilled)
    res1 = client.put(
        "/api/grades/uh/batch",
        json={
            "subject_id": subj["id"],
            "uh_number": 1,
            "records": [
                {"student_id": s1["id"], "score": 0},
                {"student_id": s2["id"], "score": None},
            ],
        },
        headers=petugas_headers,
    )
    assert res1.status_code == 200

    # Save UH 2: s1=90
    res2 = client.put(
        "/api/grades/uh/batch",
        json={"subject_id": subj["id"], "uh_number": 2, "records": [{"student_id": s1["id"], "score": 90}]},
        headers=petugas_headers,
    )
    assert res2.status_code == 200

    # Check UH 1 view distinguishes 0 vs unfilled (None)
    uh1 = client.get(
        f"/api/grades/uh?subject_id={subj['id']}&uh_number=1&classroom_id={cls_id}",
        headers=petugas_headers,
    ).json()
    assert uh1["subject_name"] == "Matematika"
    assert uh1["filled_count"] == 1
    assert uh1["unfilled_count"] == 1
    by_id = {r["student_id"]: r for r in uh1["students"]}
    assert by_id[s1["id"]]["score"] == 0
    assert by_id[s2["id"]]["score"] is None

    # Check Accumulation: s1 has (0 + 90) / 2 = 45.0; s2 has filled_count=0, average=None
    acc = client.get(
        f"/api/grades/accumulation?subject_id={subj['id']}&classroom_id={cls_id}",
        headers=petugas_headers,
    ).json()
    acc_by_id = {r["student_id"]: r for r in acc["rows"]}
    assert acc_by_id[s1["id"]]["uh_scores"]["1"] == 0
    assert acc_by_id[s1["id"]]["uh_scores"]["2"] == 90
    assert acc_by_id[s1["id"]]["uh_scores"]["3"] is None
    assert acc_by_id[s1["id"]]["uh_filled_count"] == 2
    assert acc_by_id[s1["id"]]["uh_average"] == 45.0
    assert acc_by_id[s2["id"]]["uh_filled_count"] == 0
    assert acc_by_id[s2["id"]]["uh_average"] is None


def test_pengguna_role_shares_students_but_isolates_grades(client: TestClient):
    admin_headers = _login(client, "admin", "admin123")

    # Admin creates level, subject, shared classroom & student
    sd = client.post(
        "/api/teaching/levels",
        json={"code": "SD", "name": "Sekolah Dasar", "min_grade": 1, "max_grade": 6},
        headers=admin_headers,
    ).json()
    subj = client.post("/api/teaching/subjects", json={"code": "IPA", "name": "IPA"}, headers=admin_headers).json()
    cls_res = client.post(
        "/api/classrooms",
        json={"name": "Primary 4", "education_level_id": sd["id"], "grade_level": 4},
        headers=admin_headers,
    )
    assert cls_res.status_code == 201
    cls_id = cls_res.json()["id"]
    student = client.post("/api/students", json={"name": "Budi", "classroom_id": cls_id}, headers=admin_headers).json()

    # Admin creates two 'pengguna' accounts and assigns both to the same classroom & subject
    u1_res = client.post(
        "/api/auth/users",
        json={"name": "Guru A", "username": "gurua", "password": "password123", "role": "pengguna"},
        headers=admin_headers,
    )
    u2_res = client.post(
        "/api/auth/users",
        json={"name": "Guru B", "username": "gurub", "password": "password123", "role": "pengguna"},
        headers=admin_headers,
    )
    assert u1_res.status_code == 201, u1_res.text
    assert u2_res.status_code == 201, u2_res.text
    u1_id = u1_res.json()["id"]
    u2_id = u2_res.json()["id"]

    for tid in (u1_id, u2_id):
        asg_res = client.post(
            "/api/teaching/assignments",
            json={
                "teacher_id": tid,
                "education_level_id": sd["id"],
                "academic_year": "2026/2027",
                "classroom_ids": [cls_id],
                "subject_ids": [subj["id"]],
            },
            headers=admin_headers,
        )
        assert asg_res.status_code == 201, asg_res.text

    u1_headers = _login(client, "gurua", "password123")
    u2_headers = _login(client, "gurub", "password123")

    # 'pengguna' cannot manage users or classrooms
    assert client.get("/api/auth/users", headers=u1_headers).status_code == 403
    assert client.post("/api/classrooms", json={"name": "X"}, headers=u1_headers).status_code == 403

    # Each role records a different UH 1 score for the same shared student & subject
    assert client.put(
        "/api/grades/uh/batch",
        json={"subject_id": subj["id"], "uh_number": 1, "records": [{"student_id": student["id"], "score": 85}]},
        headers=u1_headers,
    ).status_code == 200
    assert client.put(
        "/api/grades/uh/batch",
        json={"subject_id": subj["id"], "uh_number": 1, "records": [{"student_id": student["id"], "score": 60}]},
        headers=u2_headers,
    ).status_code == 200
    assert client.put(
        "/api/grades/uh/batch",
        json={"subject_id": subj["id"], "uh_number": 1, "records": [{"student_id": student["id"], "score": 95}]},
        headers=admin_headers,
    ).status_code == 200

    # Verify strict isolation in UH view and Accumulation view
    u1_uh = client.get(
        f"/api/grades/uh?subject_id={subj['id']}&uh_number=1&classroom_id={cls_id}", headers=u1_headers
    ).json()
    u2_uh = client.get(
        f"/api/grades/uh?subject_id={subj['id']}&uh_number=1&classroom_id={cls_id}", headers=u2_headers
    ).json()
    adm_uh = client.get(
        f"/api/grades/uh?subject_id={subj['id']}&uh_number=1&classroom_id={cls_id}", headers=admin_headers
    ).json()

    assert u1_uh["students"][0]["score"] == 85
    assert u2_uh["students"][0]["score"] == 60
    assert adm_uh["students"][0]["score"] == 95

    u1_acc = client.get(
        f"/api/grades/accumulation?subject_id={subj['id']}&classroom_id={cls_id}", headers=u1_headers
    ).json()
    u2_acc = client.get(
        f"/api/grades/accumulation?subject_id={subj['id']}&classroom_id={cls_id}", headers=u2_headers
    ).json()
    assert u1_acc["rows"][0]["uh_scores"]["1"] == 85
    assert u1_acc["rows"][0]["uh_average"] == 85.0
    assert u2_acc["rows"][0]["uh_scores"]["1"] == 60
    assert u2_acc["rows"][0]["uh_average"] == 60.0

    # Each 'pengguna' also has isolated attendance & reports for the same shared student
    assert client.put(
        "/api/attendance/batch",
        json={
            "classroom_id": cls_id,
            "attendance_date": "2026-07-13",
            "records": [{"student_id": student["id"], "status": "H"}],
        },
        headers=u1_headers,
    ).status_code == 200

    # pengguna 2 must NOT see pengguna 1's attendance in daily, monthly, or recap
    u2_daily_before = client.get(
        f"/api/attendance/daily?classroom_id={cls_id}&date=2026-07-13", headers=u2_headers
    ).json()
    assert u2_daily_before["is_saved"] is False
    assert u2_daily_before["students"][0]["status"] is None

    u2_recap_before = client.get(
        f"/api/reports/recap?period=month&year=2026&month=7&classroom_id={cls_id}", headers=u2_headers
    ).json()
    assert u2_recap_before["totals"]["total_filled"] == 0

    # pengguna 2 marks S on the same date; pengguna 1 still sees H
    assert client.put(
        "/api/attendance/batch",
        json={
            "classroom_id": cls_id,
            "attendance_date": "2026-07-13",
            "records": [{"student_id": student["id"], "status": "S"}],
        },
        headers=u2_headers,
    ).status_code == 200

    u1_daily = client.get(f"/api/attendance/daily?classroom_id={cls_id}&date=2026-07-13", headers=u1_headers).json()
    u2_daily = client.get(f"/api/attendance/daily?classroom_id={cls_id}&date=2026-07-13", headers=u2_headers).json()
    adm_daily = client.get(f"/api/attendance/daily?classroom_id={cls_id}&date=2026-07-13", headers=admin_headers).json()
    assert u1_daily["students"][0]["status"] == "H"
    assert u2_daily["students"][0]["status"] == "S"
    assert adm_daily["students"][0]["status"] is None


def test_teaching_management_and_assignments(client: TestClient):
    admin_headers = _login(client, "admin", "admin123")
    petugas_headers = _login(client, "petugas", "petugas123")

    # Non-admin must be blocked from teaching management endpoints
    assert client.get("/api/teaching/levels", headers=petugas_headers).status_code == 403
    assert client.get("/api/teaching/subjects", headers=petugas_headers).status_code == 403
    assert client.get("/api/teaching/assignments", headers=petugas_headers).status_code == 403

    # Create SD & SMP levels
    sd = client.post(
        "/api/teaching/levels",
        json={"code": "SD", "name": "Sekolah Dasar", "min_grade": 1, "max_grade": 6},
        headers=admin_headers,
    ).json()
    smp = client.post(
        "/api/teaching/levels",
        json={"code": "SMP", "name": "Sekolah Menengah Pertama", "min_grade": 7, "max_grade": 9},
        headers=admin_headers,
    ).json()

    # Create classrooms linked to existing Classroom table with jenjang + grade_level
    bad_cls = client.post(
        "/api/classrooms",
        json={"name": "SD Invalid", "education_level_id": sd["id"], "grade_level": 8},
        headers=admin_headers,
    )
    assert bad_cls.status_code == 400

    cls_1 = client.post(
        "/api/classrooms",
        json={"name": "1A Sweden", "education_level_id": sd["id"], "grade_level": 1, "academic_year": "2026/2027"},
        headers=admin_headers,
    ).json()
    cls_2 = client.post(
        "/api/classrooms",
        json={"name": "2A Iceland", "education_level_id": sd["id"], "grade_level": 2, "academic_year": "2026/2027"},
        headers=admin_headers,
    ).json()
    cls_smp = client.post(
        "/api/classrooms",
        json={"name": "7A Finland", "education_level_id": smp["id"], "grade_level": 7, "academic_year": "2026/2027"},
        headers=admin_headers,
    ).json()

    # Create subjects & test duplicate + deactivation
    mtk = client.post("/api/teaching/subjects", json={"code": "MTK", "name": "Matematika"}, headers=admin_headers).json()
    ipa = client.post("/api/teaching/subjects", json={"code": "IPA", "name": "Ilmu Pengetahuan Alam"}, headers=admin_headers).json()
    inactive_subj = client.post("/api/teaching/subjects", json={"code": "NON", "name": "Nonaktif Mapel"}, headers=admin_headers).json()
    assert (
        client.patch(f"/api/teaching/subjects/{inactive_subj['id']}", json={"active": False}, headers=admin_headers).status_code
        == 200
    )

    dup_subj = client.post("/api/teaching/subjects", json={"name": "matematika"}, headers=admin_headers)
    assert dup_subj.status_code == 409

    # Create a teacher ('pengguna') user and fetch petugas user id
    guru = client.post(
        "/api/auth/users",
        json={"name": "Guru Budi", "username": "gurubudi", "password": "password123", "role": "pengguna"},
        headers=admin_headers,
    ).json()
    users = client.get("/api/auth/users", headers=admin_headers).json()
    petugas_user = next(u for u in users if u["username"] == "petugas")

    # Reject assignment to non-pengguna user (petugas)
    reject_role = client.post(
        "/api/teaching/assignments",
        json={
            "teacher_id": petugas_user["id"],
            "education_level_id": sd["id"],
            "academic_year": "2026/2027",
            "classroom_ids": [cls_1["id"]],
            "subject_ids": [mtk["id"]],
        },
        headers=admin_headers,
    )
    assert reject_role.status_code == 400

    # Reject inactive subject
    reject_inactive = client.post(
        "/api/teaching/assignments",
        json={
            "teacher_id": guru["id"],
            "education_level_id": sd["id"],
            "academic_year": "2026/2027",
            "classroom_ids": [cls_1["id"]],
            "subject_ids": [inactive_subj["id"]],
        },
        headers=admin_headers,
    )
    assert reject_inactive.status_code == 400

    # Reject classroom from wrong jenjang (SMP class in SD assignment)
    reject_mismatch = client.post(
        "/api/teaching/assignments",
        json={
            "teacher_id": guru["id"],
            "education_level_id": sd["id"],
            "academic_year": "2026/2027",
            "classroom_ids": [cls_smp["id"]],
            "subject_ids": [mtk["id"]],
        },
        headers=admin_headers,
    )
    assert reject_mismatch.status_code == 400

    # Create valid multi-class & multi-subject assignment for Guru Budi
    created = client.post(
        "/api/teaching/assignments",
        json={
            "teacher_id": guru["id"],
            "education_level_id": sd["id"],
            "academic_year": "2026/2027",
            "classroom_ids": [cls_1["id"], cls_2["id"]],
            "subject_ids": [mtk["id"], ipa["id"]],
            "notes": "Guru kelas & mapel SD",
        },
        headers=admin_headers,
    )
    assert created.status_code == 201
    asg = created.json()
    assert len(asg["classrooms"]) == 2
    assert len(asg["subjects"]) == 2

    # Duplicate assignment for same (teacher, level, year) must return 409
    dup_asg = client.post(
        "/api/teaching/assignments",
        json={
            "teacher_id": guru["id"],
            "education_level_id": sd["id"],
            "academic_year": "2026/2027",
            "classroom_ids": [cls_1["id"]],
            "subject_ids": [mtk["id"]],
        },
        headers=admin_headers,
    )
    assert dup_asg.status_code == 409

    # Filter assignments by name and subject
    filtered = client.get(f"/api/teaching/assignments?q=Budi&subject_id={ipa['id']}", headers=admin_headers).json()
    assert len(filtered) == 1
    assert filtered[0]["teacher_name"] == "Guru Budi"

    # Update assignment to 1 classroom & 1 subject
    updated = client.patch(
        f"/api/teaching/assignments/{asg['id']}",
        json={"classroom_ids": [cls_1["id"]], "subject_ids": [mtk["id"]]},
        headers=admin_headers,
    )
    assert updated.status_code == 200
    assert len(updated.json()["classrooms"]) == 1
    assert len(updated.json()["subjects"]) == 1


def test_grades_separated_by_subject_and_teacher_assignment(client: TestClient):
    admin_headers = _login(client, "admin", "admin123")

    sd = client.post(
        "/api/teaching/levels",
        json={"code": "SD", "name": "Sekolah Dasar", "min_grade": 1, "max_grade": 6},
        headers=admin_headers,
    ).json()
    mtk = client.post("/api/teaching/subjects", json={"code": "MTK", "name": "Matematika"}, headers=admin_headers).json()
    ipa = client.post("/api/teaching/subjects", json={"code": "IPA", "name": "IPA"}, headers=admin_headers).json()
    bind = client.post("/api/teaching/subjects", json={"code": "IND", "name": "Bahasa Indonesia"}, headers=admin_headers).json()

    cls_1 = client.post(
        "/api/classrooms",
        json={"name": "1A Sweden", "education_level_id": sd["id"], "grade_level": 1, "academic_year": "2026/2027"},
        headers=admin_headers,
    ).json()
    cls_2 = client.post(
        "/api/classrooms",
        json={"name": "2A Iceland", "education_level_id": sd["id"], "grade_level": 2, "academic_year": "2026/2027"},
        headers=admin_headers,
    ).json()

    s_cls1 = client.post("/api/students", json={"name": "Raka", "classroom_id": cls_1["id"]}, headers=admin_headers).json()
    s_cls2 = client.post("/api/students", json={"name": "Sinta", "classroom_id": cls_2["id"]}, headers=admin_headers).json()

    guru = client.post(
        "/api/auth/users",
        json={"name": "Guru Multi", "username": "gurumulti", "password": "password123", "role": "pengguna"},
        headers=admin_headers,
    ).json()
    guru_headers = _login(client, "gurumulti", "password123")

    # Before assignment: has_assignment is False, grade endpoints return 403
    opts_before = client.get("/api/grades/options", headers=guru_headers).json()
    assert opts_before["has_assignment"] is False
    assert opts_before["subjects"] == []
    assert client.get(f"/api/grades/uh?subject_id={mtk['id']}&uh_number=1", headers=guru_headers).status_code == 403

    # Assign Guru Multi to MTK & IPA in cls_1 only (NOT cls_2, NOT Bahasa Indonesia)
    asg = client.post(
        "/api/teaching/assignments",
        json={
            "teacher_id": guru["id"],
            "education_level_id": sd["id"],
            "academic_year": "2026/2027",
            "classroom_ids": [cls_1["id"]],
            "subject_ids": [mtk["id"], ipa["id"]],
        },
        headers=admin_headers,
    )
    assert asg.status_code == 201

    opts_after = client.get("/api/grades/options", headers=guru_headers).json()
    assert opts_after["has_assignment"] is True
    assert {s["id"] for s in opts_after["subjects"]} == {mtk["id"], ipa["id"]}
    assert [c["id"] for c in opts_after["classrooms"]] == [cls_1["id"]]

    # Guru records different scores for the same student in MTK vs IPA
    assert client.put(
        "/api/grades/uh/batch",
        json={"subject_id": mtk["id"], "uh_number": 1, "records": [{"student_id": s_cls1["id"], "score": 80}]},
        headers=guru_headers,
    ).status_code == 200
    assert client.put(
        "/api/grades/uh/batch",
        json={"subject_id": ipa["id"], "uh_number": 1, "records": [{"student_id": s_cls1["id"], "score": 95}]},
        headers=guru_headers,
    ).status_code == 200

    # Verify MTK and IPA recaps are completely separate
    acc_mtk = client.get(f"/api/grades/accumulation?subject_id={mtk['id']}", headers=guru_headers).json()
    acc_ipa = client.get(f"/api/grades/accumulation?subject_id={ipa['id']}", headers=guru_headers).json()
    assert len(acc_mtk["rows"]) == 1
    assert acc_mtk["rows"][0]["uh_scores"]["1"] == 80
    assert acc_mtk["rows"][0]["uh_average"] == 80.0
    assert len(acc_ipa["rows"]) == 1
    assert acc_ipa["rows"][0]["uh_scores"]["1"] == 95
    assert acc_ipa["rows"][0]["uh_average"] == 95.0

    # Guru is blocked (403) from unassigned subject or unassigned classroom
    assert client.get(f"/api/grades/uh?subject_id={bind['id']}&uh_number=1", headers=guru_headers).status_code == 403
    assert client.get(
        f"/api/grades/uh?subject_id={mtk['id']}&uh_number=1&classroom_id={cls_2['id']}", headers=guru_headers
    ).status_code == 403
    assert client.put(
        "/api/grades/uh/batch",
        json={"subject_id": mtk["id"], "uh_number": 1, "records": [{"student_id": s_cls2["id"], "score": 70}]},
        headers=guru_headers,
    ).status_code == 403

    # Admin can see all active subjects and classrooms
    adm_opts = client.get("/api/grades/options", headers=admin_headers).json()
    assert {s["id"] for s in adm_opts["subjects"]} >= {mtk["id"], ipa["id"], bind["id"]}
    assert {c["id"] for c in adm_opts["classrooms"]} >= {cls_1["id"], cls_2["id"]}


def test_attendance_and_reports_restricted_by_teacher_assignment(client: TestClient):
    admin_headers = _login(client, "admin", "admin123")
    petugas_headers = _login(client, "petugas", "petugas123")

    sd = client.post(
        "/api/teaching/levels",
        json={"code": "SD", "name": "Sekolah Dasar", "min_grade": 1, "max_grade": 6},
        headers=admin_headers,
    ).json()
    subj = client.post("/api/teaching/subjects", json={"code": "MAT", "name": "Matematika"}, headers=admin_headers).json()

    cls_assigned = client.post(
        "/api/classrooms",
        json={"name": "2A Assigned", "education_level_id": sd["id"], "grade_level": 2, "academic_year": "2026/2027"},
        headers=admin_headers,
    ).json()
    cls_other = client.post(
        "/api/classrooms",
        json={"name": "2B Unassigned", "education_level_id": sd["id"], "grade_level": 2, "academic_year": "2026/2027"},
        headers=admin_headers,
    ).json()

    s_assigned = client.post(
        "/api/students",
        json={"name": "Siswa Terassign", "classroom_id": cls_assigned["id"]},
        headers=admin_headers,
    ).json()
    s_other = client.post(
        "/api/students",
        json={"name": "Siswa Lain", "classroom_id": cls_other["id"]},
        headers=admin_headers,
    ).json()

    guru = client.post(
        "/api/auth/users",
        json={"name": "Guru Absen", "username": "guru_absen", "password": "password123", "role": "pengguna"},
        headers=admin_headers,
    ).json()
    guru_headers = _login(client, "guru_absen", "password123")

    # Before assignment: guru sees empty classroom list in attendance options and empty report
    opts_before = client.get("/api/attendance/options", headers=guru_headers).json()
    assert opts_before["has_assignment"] is False
    assert opts_before["classrooms"] == []
    assert client.get("/api/reports/recap", headers=guru_headers).json()["rows"] == []

    # Assign guru to cls_assigned only
    assert client.post(
        "/api/teaching/assignments",
        json={
            "teacher_id": guru["id"],
            "education_level_id": sd["id"],
            "academic_year": "2026/2027",
            "classroom_ids": [cls_assigned["id"]],
            "subject_ids": [subj["id"]],
        },
        headers=admin_headers,
    ).status_code == 201

    opts_after = client.get("/api/attendance/options", headers=guru_headers).json()
    assert opts_after["has_assignment"] is True
    assert [c["id"] for c in opts_after["classrooms"]] == [cls_assigned["id"]]

    # Guru can manage attendance for assigned classroom
    assert client.put(
        "/api/attendance/batch",
        json={
            "classroom_id": cls_assigned["id"],
            "attendance_date": "2026-07-15",
            "records": [{"student_id": s_assigned["id"], "status": "H"}],
        },
        headers=guru_headers,
    ).status_code == 200
    assert client.get(
        f"/api/attendance/daily?classroom_id={cls_assigned['id']}&date=2026-07-15",
        headers=guru_headers,
    ).status_code == 200
    assert client.get(
        f"/api/attendance/monthly?classroom_id={cls_assigned['id']}&year=2026&month=7",
        headers=guru_headers,
    ).status_code == 200

    # Guru is blocked (403) from unassigned classroom in attendance & reports
    assert client.get(
        f"/api/attendance/daily?classroom_id={cls_other['id']}&date=2026-07-15",
        headers=guru_headers,
    ).status_code == 403
    assert client.get(
        f"/api/attendance/monthly?classroom_id={cls_other['id']}&year=2026&month=7",
        headers=guru_headers,
    ).status_code == 403
    assert client.put(
        "/api/attendance/batch",
        json={
            "classroom_id": cls_other["id"],
            "attendance_date": "2026-07-15",
            "records": [{"student_id": s_other["id"], "status": "H"}],
        },
        headers=guru_headers,
    ).status_code == 403
    assert client.get(
        f"/api/reports/recap?classroom_id={cls_other['id']}",
        headers=guru_headers,
    ).status_code == 403
    assert client.get(
        f"/api/reports/export.csv?classroom_id={cls_other['id']}",
        headers=guru_headers,
    ).status_code == 403

    # Unfiltered report for guru only includes assigned classroom students
    recap_guru = client.get("/api/reports/recap", headers=guru_headers).json()
    assert [r["student_id"] for r in recap_guru["rows"]] == [s_assigned["id"]]

    # Admin and Petugas still see all classrooms
    adm_opts = client.get("/api/attendance/options", headers=admin_headers).json()
    pet_opts = client.get("/api/attendance/options", headers=petugas_headers).json()
    assert {c["id"] for c in adm_opts["classrooms"]} >= {cls_assigned["id"], cls_other["id"]}
    assert {c["id"] for c in pet_opts["classrooms"]} >= {cls_assigned["id"], cls_other["id"]}


def test_subject_assessment_config_semester_uts_uas_and_preserve_old_grades(client: TestClient):
    admin_headers = _login(client, "admin", "admin123")
    petugas_headers = _login(client, "petugas", "petugas123")

    sd = client.post(
        "/api/teaching/levels",
        json={"code": "SD", "name": "Sekolah Dasar", "min_grade": 1, "max_grade": 6},
        headers=admin_headers,
    ).json()
    mtk = client.post("/api/teaching/subjects", json={"code": "MTK", "name": "Matematika"}, headers=admin_headers).json()
    cls_1 = client.post(
        "/api/classrooms",
        json={"name": "3A", "education_level_id": sd["id"], "grade_level": 3, "academic_year": "2026/2027"},
        headers=admin_headers,
    ).json()
    student = client.post(
        "/api/students",
        json={"name": "Budi Santoso", "classroom_id": cls_1["id"]},
        headers=admin_headers,
    ).json()

    guru = client.post(
        "/api/auth/users",
        json={"name": "Guru Nilai", "username": "guru_nilai", "password": "password123", "role": "pengguna"},
        headers=admin_headers,
    ).json()
    assert client.post(
        "/api/teaching/assignments",
        json={
            "teacher_id": guru["id"],
            "education_level_id": sd["id"],
            "academic_year": "2026/2027",
            "classroom_ids": [cls_1["id"]],
            "subject_ids": [mtk["id"]],
        },
        headers=admin_headers,
    ).status_code == 201
    guru_headers = _login(client, "guru_nilai", "password123")

    # Petugas cannot edit assessment config (403); assigned guru & admin can
    assert client.put(
        "/api/grades/config",
        json={"subject_id": mtk["id"], "academic_year": "2026/2027", "semester": 1, "uh_count": 4},
        headers=petugas_headers,
    ).status_code == 403

    cfg_res = client.put(
        "/api/grades/config",
        json={
            "subject_id": mtk["id"],
            "academic_year": "2026/2027",
            "semester": 1,
            "uh_count": 4,
            "unit_count": 2,
            "uh_weight": 40,
            "formative_weight": 0,
            "uts_weight": 30,
            "uas_weight": 30,
            "punctuality_weight": 0,
        },
        headers=guru_headers,
    )
    assert cfg_res.status_code == 200
    assert cfg_res.json()["uh_count"] == 4

    # Fill UH 1..4, UTS, UAS for Semester 1
    for uh_num, score in [(1, 80), (2, 90), (3, 70), (4, 100)]:
        assert client.put(
            "/api/grades/assessment/batch",
            json={
                "subject_id": mtk["id"],
                "academic_year": "2026/2027",
                "semester": 1,
                "assessment_type": "UH",
                "uh_number": uh_num,
                "records": [{"student_id": student["id"], "score": score}],
            },
            headers=guru_headers,
        ).status_code == 200

    assert client.put(
        "/api/grades/assessment/batch",
        json={
            "subject_id": mtk["id"],
            "academic_year": "2026/2027",
            "semester": 1,
            "assessment_type": "UTS",
            "records": [{"student_id": student["id"], "score": 85}],
        },
        headers=guru_headers,
    ).status_code == 200
    assert client.put(
        "/api/grades/assessment/batch",
        json={
            "subject_id": mtk["id"],
            "academic_year": "2026/2027",
            "semester": 1,
            "assessment_type": "UAS",
            "records": [{"student_id": student["id"], "score": 90}],
        },
        headers=guru_headers,
    ).status_code == 200

    # UH avg = (80+90+70+100)/4 = 85.0; final = 85*0.4 + 85*0.3 + 90*0.3 = 34 + 25.5 + 27 = 86.5
    acc1 = client.get(
        f"/api/grades/accumulation?subject_id={mtk['id']}&academic_year=2026/2027&semester=1",
        headers=guru_headers,
    ).json()
    assert acc1["uh_count"] == 4
    row1 = acc1["rows"][0]
    assert row1["uh_average"] == 85.0
    assert row1["uts_score"] == 85
    assert row1["uas_score"] == 90
    assert row1["final_score"] == 86.5

    # Semester 2 is independent (empty)
    acc2 = client.get(
        f"/api/grades/accumulation?subject_id={mtk['id']}&academic_year=2026/2027&semester=2",
        headers=guru_headers,
    ).json()
    assert acc2["rows"][0]["uh_filled_count"] == 0
    assert acc2["rows"][0]["uts_score"] is None
    assert acc2["rows"][0]["uas_score"] is None

    # Reduce uh_count from 4 to 2 -> must NOT delete UH 3 & UH 4 scores in DB
    assert client.put(
        "/api/grades/config",
        json={
            "subject_id": mtk["id"],
            "academic_year": "2026/2027",
            "semester": 1,
            "uh_count": 2,
            "unit_count": 2,
            "uh_weight": 40,
            "formative_weight": 0,
            "uts_weight": 30,
            "uas_weight": 30,
            "punctuality_weight": 0,
        },
        headers=admin_headers,
    ).status_code == 200

    acc1_reduced = client.get(
        f"/api/grades/accumulation?subject_id={mtk['id']}&academic_year=2026/2027&semester=1",
        headers=guru_headers,
    ).json()
    assert acc1_reduced["uh_count"] == 2
    assert list(acc1_reduced["rows"][0]["uh_scores"].keys()) == ["1", "2"]

    # Increase back to 4 -> UH 3 & UH 4 scores are still preserved!
    assert client.put(
        "/api/grades/config",
        json={
            "subject_id": mtk["id"],
            "academic_year": "2026/2027",
            "semester": 1,
            "uh_count": 4,
            "unit_count": 2,
            "uh_weight": 40,
            "formative_weight": 0,
            "uts_weight": 30,
            "uas_weight": 30,
            "punctuality_weight": 0,
        },
        headers=admin_headers,
    ).status_code == 200
    acc1_restored = client.get(
        f"/api/grades/accumulation?subject_id={mtk['id']}&academic_year=2026/2027&semester=1",
        headers=guru_headers,
    ).json()
    assert acc1_restored["rows"][0]["uh_scores"]["3"] == 70
    assert acc1_restored["rows"][0]["uh_scores"]["4"] == 100

    # Formative config & grades per Unit + Punctuality + 5-component final score
    assert client.put(
        "/api/grades/formative/config",
        json={
            "subject_id": mtk["id"],
            "academic_year": "2026/2027",
            "semester": 1,
            "unit_count": 2,
            "unit_number": 1,
            "formative_count": 2,
        },
        headers=guru_headers,
    ).status_code == 200
    assert client.put(
        "/api/grades/formative/config",
        json={
            "subject_id": mtk["id"],
            "academic_year": "2026/2027",
            "semester": 1,
            "unit_number": 2,
            "formative_count": 2,
        },
        headers=guru_headers,
    ).status_code == 200

    assert client.put(
        "/api/grades/formative/batch",
        json={
            "subject_id": mtk["id"],
            "academic_year": "2026/2027",
            "semester": 1,
            "unit_number": 1,
            "records": [
                {"student_id": student["id"], "formative_number": 1, "score": 80},
                {"student_id": student["id"], "formative_number": 2, "score": 100},
            ],
        },
        headers=guru_headers,
    ).status_code == 200
    assert client.put(
        "/api/grades/formative/batch",
        json={
            "subject_id": mtk["id"],
            "academic_year": "2026/2027",
            "semester": 1,
            "unit_number": 2,
            "records": [
                {"student_id": student["id"], "formative_number": 1, "score": 70},
                {"student_id": student["id"], "formative_number": 2, "score": 90},
            ],
        },
        headers=guru_headers,
    ).status_code == 200

    # Punctuality score
    assert client.put(
        "/api/grades/assessment/batch",
        json={
            "subject_id": mtk["id"],
            "academic_year": "2026/2027",
            "semester": 1,
            "assessment_type": "PUNCTUALITY",
            "records": [{"student_id": student["id"], "score": 90}],
        },
        headers=guru_headers,
    ).status_code == 200

    # Weight sum validation (!= 100% -> 422)
    assert client.put(
        "/api/grades/config",
        json={
            "subject_id": mtk["id"],
            "academic_year": "2026/2027",
            "semester": 1,
            "uh_count": 4,
            "unit_count": 2,
            "uh_weight": 35,
            "formative_weight": 5,
            "uts_weight": 25,
            "uas_weight": 30,
            "punctuality_weight": 10,
        },
        headers=guru_headers,
    ).status_code == 422

    # Valid 5-component weights: UH 35%, Formatif 5%, UTS 25%, UAS 30%, Punctuality 5%
    assert client.put(
        "/api/grades/config",
        json={
            "subject_id": mtk["id"],
            "academic_year": "2026/2027",
            "semester": 1,
            "uh_count": 4,
            "unit_count": 2,
            "uh_weight": 35,
            "formative_weight": 5,
            "uts_weight": 25,
            "uas_weight": 30,
            "punctuality_weight": 5,
        },
        headers=guru_headers,
    ).status_code == 200

    # Unit 1 avg = 90.0, Unit 2 avg = 80.0 -> formative_average = 85.0
    # Final = (85.0*35 + 85.0*5 + 85*25 + 90*30 + 90*5) / 100 = (2975+425+2125+2700+450)/100 = 86.75 -> 86.8
    acc_full = client.get(
        f"/api/grades/accumulation?subject_id={mtk['id']}&academic_year=2026/2027&semester=1",
        headers=guru_headers,
    ).json()
    row_full = acc_full["rows"][0]
    assert row_full["unit_averages"] == {"1": 90.0, "2": 80.0}
    assert row_full["formative_average"] == 85.0
    assert row_full["punctuality_score"] == 90
    assert row_full["final_score"] == 86.8





def test_sarpras_public_levels_submission_and_admin_review(client: TestClient):
    from decimal import Decimal

    admin_headers = _login(client, "admin", "admin123")
    for code, name, min_grade, max_grade in [
        ("SD", "Sekolah Dasar", 1, 6),
        ("SMP", "Sekolah Menengah Pertama", 7, 9),
        ("SMA", "Sekolah Menengah Atas", 10, 12),
    ]:
        created_level = client.post(
            "/api/teaching/levels",
            json={"code": code, "name": name, "min_grade": min_grade, "max_grade": max_grade},
            headers=admin_headers,
        )
        assert created_level.status_code == 201, created_level.text
    client.post("/api/auth/logout")

    levels_res = client.get("/api/sarpras/levels")
    assert levels_res.status_code == 200, levels_res.text
    levels = levels_res.json()
    codes = {level["code"] for level in levels}
    assert {"SD", "SMP", "SMA"} <= codes
    sd = next(level for level in levels if level["code"] == "SD")

    payload = {
        "teacher_name": "Guru Sari",
        "education_level_id": sd["id"],
        "subject": "Matematika",
        "classroom": "4A",
        "submission_month": "2026-12",
        "items": [
            {"item_name": "Spidol", "unit_price": 12500.5, "quantity": 2},
            {"item_name": "Kertas HVS", "unit_price": 50000, "quantity": 1.5},
        ],
    }
    res = client.post("/api/sarpras/submissions", json=payload)
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["receipt_number"].startswith("PGJ-202612-")
    assert data["status"] == "Diajukan"
    assert data["item_count"] == 2
    assert Decimal(str(data["total_amount"])) == Decimal("100001.00")
    assert data["submitted_at"]

    # Public users cannot list or inspect other submissions.
    assert client.get("/api/sarpras/submissions").status_code == 401
    assert client.get("/api/sarpras/submissions/00000000-0000-0000-0000-000000000001").status_code == 401

    petugas_headers = _login(client, "petugas", "petugas123")
    assert client.get("/api/sarpras/submissions", headers=petugas_headers).status_code == 403

    admin_headers = _login(client, "admin", "admin123")
    listed = client.get("/api/sarpras/submissions?status=Diajukan", headers=admin_headers)
    assert listed.status_code == 200, listed.text
    rows = listed.json()
    assert len(rows) == 1
    assert rows[0]["teacher_name"] == "Guru Sari"
    assert rows[0]["education_level_code"] == "SD"
    assert rows[0]["item_count"] == 2
    assert Decimal(str(rows[0]["total_amount"])) == Decimal("100001.00")

    detail = client.get(f"/api/sarpras/submissions/{rows[0]['id']}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    items = detail.json()["items"]
    assert [item["item_name"] for item in items] == ["Spidol", "Kertas HVS"]
    assert Decimal(str(items[0]["line_total"])) == Decimal("25001.00")
    assert Decimal(str(items[1]["line_total"])) == Decimal("75000.00")


def test_sarpras_submission_validation(client: TestClient):
    admin_headers = _login(client, "admin", "admin123")
    assert (
        client.post(
            "/api/teaching/levels",
            json={"code": "SD", "name": "Sekolah Dasar", "min_grade": 1, "max_grade": 6},
            headers=admin_headers,
        ).status_code
        == 201
    )
    client.post("/api/auth/logout")

    levels = client.get("/api/sarpras/levels").json()
    sd = next(level for level in levels if level["code"] == "SD")
    base = {
        "teacher_name": "Guru Sari",
        "education_level_id": sd["id"],
        "subject": "IPA",
        "classroom": "5B",
        "submission_month": "2026-12",
        "items": [{"item_name": "Kaca pembesar", "unit_price": 25000, "quantity": 1}],
    }

    assert client.post("/api/sarpras/submissions", json={**base, "items": []}).status_code == 422
    assert (
        client.post(
            "/api/sarpras/submissions",
            json={**base, "items": [{"item_name": "X", "unit_price": 0, "quantity": 1}]},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/sarpras/submissions",
            json={**base, "items": [{"item_name": "X", "unit_price": 1000, "quantity": -1}]},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/sarpras/submissions",
            json={**base, "items": [{"item_name": "   ", "unit_price": 1000, "quantity": 1}]},
        ).status_code
        == 422
    )
    assert client.post("/api/sarpras/submissions", json={**base, "teacher_name": "  "}).status_code == 422
    assert client.post("/api/sarpras/submissions", json={**base, "submission_month": "2026-13"}).status_code == 422
    assert (
        client.post(
            "/api/sarpras/submissions",
            json={**base, "education_level_id": "00000000-0000-0000-0000-000000000001"},
        ).status_code
        == 400
    )
    assert client.post("/api/sarpras/submissions", json={**base, "total_amount": 1}).status_code == 422

    admin_headers = _login(client, "admin", "admin123")
    deactivate = client.patch(f"/api/teaching/levels/{sd['id']}", json={"active": False}, headers=admin_headers)
    assert deactivate.status_code == 200
    assert client.post("/api/sarpras/submissions", json=base).status_code == 400


def _docx_all_text(document) -> str:
    chunks = [paragraph.text for paragraph in document.paragraphs]

    def collect_container(container):
        for table in container.tables:
            for row in table.rows:
                for cell in row.cells:
                    chunks.extend(paragraph.text for paragraph in cell.paragraphs)
                    for nested in cell.tables:
                        collect_container(nested)

    collect_container(document)
    for section in document.sections:
        chunks.extend(paragraph.text for paragraph in section.header.paragraphs)
        chunks.extend(paragraph.text for paragraph in section.footer.paragraphs)
        collect_container(section.header)
        collect_container(section.footer)
    return "\n".join(chunks)


def test_sarpras_admin_filters_and_docx_export(client: TestClient, tmp_path, monkeypatch):
    from decimal import Decimal
    from io import BytesIO

    from docx import Document

    from app.core.config import get_settings

    admin_headers = _login(client, "admin", "admin123")
    level_ids = {}
    for code, name, min_grade, max_grade in [
        ("SD", "Sekolah Dasar", 1, 6),
        ("SMP", "Sekolah Menengah Pertama", 7, 9),
    ]:
        created = client.post(
            "/api/teaching/levels",
            json={"code": code, "name": name, "min_grade": min_grade, "max_grade": max_grade},
            headers=admin_headers,
        )
        assert created.status_code == 201, created.text
        level_ids[code] = created.json()["id"]

    sari_payload = {
        "teacher_name": "Guru Sari",
        "education_level_id": level_ids["SD"],
        "subject": "Matematika",
        "classroom": "4A",
        "submission_month": "2026-12",
        "items": [
            {"item_name": "Spidol", "unit_price": 12500.5, "quantity": 2},
            {"item_name": "Kertas HVS", "unit_price": 50000, "quantity": 1.5},
        ],
    }
    budi_payload = {
        "teacher_name": "Guru Budi",
        "education_level_id": level_ids["SMP"],
        "subject": "IPA",
        "classroom": "8B",
        "submission_month": "2026-11",
        "items": [{"item_name": "Proyektor", "unit_price": 750000, "quantity": 1}],
    }
    sari_res = client.post("/api/sarpras/submissions", json=sari_payload)
    assert sari_res.status_code == 201, sari_res.text
    budi_res = client.post("/api/sarpras/submissions", json=budi_payload)
    assert budi_res.status_code == 201, budi_res.text
    sari = sari_res.json()
    budi = budi_res.json()

    def list_rows(**params):
        res = client.get("/api/sarpras/submissions", params=params, headers=admin_headers)
        assert res.status_code == 200, res.text
        return res.json()

    assert {row["teacher_name"] for row in list_rows(month="2026-12")} == {"Guru Sari"}
    assert {row["teacher_name"] for row in list_rows(teacher_name="sari")} == {"Guru Sari"}
    assert {row["teacher_name"] for row in list_rows(subject="matematika")} == {"Guru Sari"}
    assert {row["teacher_name"] for row in list_rows(classroom="8b")} == {"Guru Budi"}
    assert {row["teacher_name"] for row in list_rows(education_level_id=level_ids["SMP"])} == {
        "Guru Budi"
    }
    assert {row["teacher_name"] for row in list_rows(status="Diajukan")} == {
        "Guru Sari",
        "Guru Budi",
    }
    assert list_rows(month="2026-12", subject="IPA") == []
    assert client.get(
        "/api/sarpras/submissions?month=2026-13", headers=admin_headers
    ).status_code == 422
    sari_id = next(
        row["id"] for row in list_rows() if row["receipt_number"] == sari["receipt_number"]
    )

    export_url = f"/api/sarpras/submissions/{sari_id}/export"
    client.cookies.clear()
    assert client.get(export_url).status_code == 401
    petugas_headers = _login(client, "petugas", "petugas123")
    assert client.get(export_url, headers=petugas_headers).status_code == 403
    assert client.get(
        "/api/sarpras/submissions/00000000-0000-0000-0000-000000000001/export",
        headers=admin_headers,
    ).status_code == 404

    exported = client.get(export_url, headers=admin_headers)
    assert exported.status_code == 200, exported.text
    assert (
        exported.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    expected_filename = f"Pengajuan-Sarpras-{sari['receipt_number']}.docx"
    assert f'filename="{expected_filename}"' in exported.headers["content-disposition"]

    document = Document(BytesIO(exported.content))
    text = _docx_all_text(document)
    assert "{{" not in text
    assert sari["receipt_number"] in text
    assert "Guru Sari" in text
    assert "SD — Sekolah Dasar" in text
    assert "Matematika" in text
    assert "4A" in text
    assert "Desember 2026" in text
    assert "Diajukan" in text
    assert text.count("Spidol") == 1
    assert text.count("Kertas HVS") == 1
    assert "Rp 12.500,50" in text
    assert "Rp 25.001,00" in text
    assert "Rp 75.000,00" in text
    assert "Rp 100.001,00" in text
    assert "1,5" in text
    assert "Jumlah baris: 2" in text
    assert "Proyektor" not in text

    monkeypatch.setenv("SARPRAS_TEMPLATE_PATH", str(tmp_path / "template-tidak-ada.docx"))
    get_settings.cache_clear()
    try:
        missing_res = client.get(export_url, headers=admin_headers)
        assert missing_res.status_code == 500
        assert "Template ekspor tidak ditemukan" in missing_res.json()["detail"]
    finally:
        monkeypatch.delenv("SARPRAS_TEMPLATE_PATH", raising=False)
        get_settings.cache_clear()

    custom_path = tmp_path / "template-kustom.docx"
    custom_doc = Document()
    heading = custom_doc.add_paragraph()
    heading.add_run("KUSTOM ")
    heading.add_run("{{receipt_")
    heading.add_run("number}} | {{teacher_name}}")
    custom_doc.add_paragraph("TOTAL {{total_amount}}")
    custom_table = custom_doc.add_table(rows=2, cols=2)
    custom_table.cell(0, 0).text = "Barang"
    custom_table.cell(0, 1).text = "Total"
    item_paragraph = custom_table.cell(1, 0).paragraphs[0]
    item_paragraph.add_run("{{item_")
    item_paragraph.add_run("no}} - {{item_name}}")
    custom_table.cell(1, 1).text = "{{line_total}}"
    custom_doc.save(custom_path)

    monkeypatch.setenv("SARPRAS_TEMPLATE_PATH", str(custom_path))
    get_settings.cache_clear()
    try:
        custom_res = client.get(export_url, headers=admin_headers)
        assert custom_res.status_code == 200, custom_res.text
        custom_text = _docx_all_text(Document(BytesIO(custom_res.content)))
        assert "{{" not in custom_text
        assert f"KUSTOM {sari['receipt_number']} | Guru Sari" in custom_text
        assert "1 - Spidol" in custom_text
        assert "2 - Kertas HVS" in custom_text
        assert "Rp 25.001,00" in custom_text
        assert "Rp 75.000,00" in custom_text
        assert "TOTAL Rp 100.001,00" in custom_text
        assert Decimal("100001.00") == Decimal(str(sari["total_amount"]))
    finally:
        monkeypatch.delenv("SARPRAS_TEMPLATE_PATH", raising=False)
        get_settings.cache_clear()


@pytest.fixture()
def arsip_storage(tmp_path, monkeypatch):
    storage_dir = tmp_path / "arsip"
    monkeypatch.setenv("ARSIP_UPLOAD_DIR", str(storage_dir))
    get_settings.cache_clear()
    yield storage_dir
    monkeypatch.delenv("ARSIP_UPLOAD_DIR", raising=False)
    get_settings.cache_clear()


def test_tu_role_arsip_surat_security_and_dashboard(
    client: TestClient, arsip_storage, monkeypatch
):
    admin_headers = _login(client, "admin", "admin123")

    tu_user_res = client.post(
        "/api/auth/users",
        json={
            "name": "TU Sekolah",
            "username": "tuuser",
            "password": "tu12345",
            "role": "tu",
        },
        headers=admin_headers,
    )
    assert tu_user_res.status_code == 201, tu_user_res.text
    assert tu_user_res.json()["role"] == "tu"

    guru_user_res = client.post(
        "/api/auth/users",
        json={
            "name": "Guru Pembaca",
            "username": "gurupembaca",
            "password": "guru12345",
            "role": "pengguna",
        },
        headers=admin_headers,
    )
    assert guru_user_res.status_code == 201, guru_user_res.text

    petugas_headers = _login(client, "petugas", "petugas123")
    tu_headers = _login(client, "tuuser", "tu12345")
    guru_headers = _login(client, "gurupembaca", "guru12345")
    admin_headers = _login(client, "admin", "admin123")

    # Role boundaries: TU gets administration, not academic management or akun management.
    assert client.get("/api/auth/users", headers=tu_headers).status_code == 403
    assert client.get("/api/teaching/levels", headers=tu_headers).status_code == 403
    assert client.post("/api/classrooms", json={"name": "X"}, headers=tu_headers).status_code == 403
    assert client.get("/api/students", headers=tu_headers).status_code == 403
    assert client.get("/api/classrooms", headers=tu_headers).status_code == 403

    # Academic roles cannot manage/see Arsip Surat or the TU dashboard.
    for headers in (admin_headers, petugas_headers):
        assert client.get("/api/arsip-surat", headers=headers).status_code == 403
        assert client.get("/api/arsip-surat/latest", headers=headers).status_code == 403
        assert client.get("/api/tu/dashboard", headers=headers).status_code == 403
    assert client.get("/api/tu/dashboard", headers=guru_headers).status_code == 403
    assert (
        client.post(
            "/api/arsip-surat",
            data={
                "letter_number": "999/TU/2026",
                "letter_date": "2026-12-01",
                "subject": "Admin tidak boleh membuat",
                "status": "Draft",
                "document_access": "semua_guru",
            },
            headers=admin_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/arsip-surat",
            data={
                "letter_number": "998/TU/2026",
                "letter_date": "2026-12-01",
                "subject": "Guru tidak boleh membuat",
                "status": "Draft",
                "document_access": "semua_guru",
            },
            headers=guru_headers,
        ).status_code
        == 403
    )

    # Existing SARPRAS admin flow is shared with TU, but still blocked for petugas/guru.
    levels_res = client.get("/api/teaching/levels", headers=admin_headers)
    assert levels_res.status_code == 200, levels_res.text
    level_id = next(level["id"] for level in levels_res.json() if level["code"] == "SD")
    sarpras_res = client.post(
        "/api/sarpras/submissions",
        json={
            "teacher_name": "Guru Sarpras",
            "education_level_id": level_id,
            "subject": "Matematika",
            "classroom": "4A",
            "submission_month": "2026-12",
            "items": [{"item_name": "Spidol", "unit_price": 10000, "quantity": 2}],
        },
    )
    assert sarpras_res.status_code == 201, sarpras_res.text
    assert client.get("/api/sarpras/submissions", headers=petugas_headers).status_code == 403
    assert client.get("/api/sarpras/submissions", headers=guru_headers).status_code == 403
    assert client.get("/api/sarpras/levels/all", headers=petugas_headers).status_code == 403
    assert client.get("/api/sarpras/levels/all", headers=guru_headers).status_code == 403
    for headers in (admin_headers, tu_headers):
        managed_levels = client.get("/api/sarpras/levels/all", headers=headers)
        assert managed_levels.status_code == 200, managed_levels.text
        assert any(level["id"] == level_id for level in managed_levels.json())
        listed_sarpras = client.get("/api/sarpras/submissions", headers=headers)
        assert listed_sarpras.status_code == 200, listed_sarpras.text
        sarpras_id = listed_sarpras.json()[0]["id"]
        assert client.get(f"/api/sarpras/submissions/{sarpras_id}", headers=headers).status_code == 200
        exported_sarpras = client.get(
            f"/api/sarpras/submissions/{sarpras_id}/export", headers=headers
        )
        assert exported_sarpras.status_code == 200, exported_sarpras.text
        assert exported_sarpras.content.startswith(b"PK")

    def create_category(name, code, number_format, active=True, headers=None):
        return client.post(
            "/api/arsip-surat/categories",
            json={
                "name": name,
                "code": code,
                "number_format": number_format,
                "active": active,
            },
            headers=tu_headers if headers is None else headers,
        )

    def preview_number(payload, headers=None):
        return client.post(
            "/api/arsip-surat/number-preview",
            json=payload,
            headers=tu_headers if headers is None else headers,
        )

    def update_jenjang(jenjang, payload, headers=None):
        return client.patch(
            f"/api/arsip-surat/jenjang/{jenjang}",
            json=payload,
            headers=tu_headers if headers is None else headers,
        )

    def create_surat(
        category_id,
        date_value,
        subject,
        status_value,
        access,
        *,
        jenjang="SMP",
        classification="A",
        public_visible=False,
        filename=None,
        content=None,
        mime=None,
        headers=None,
        **extra,
    ):
        data = {
            "category_id": category_id,
            "jenjang": jenjang,
            "classification": classification,
            "letter_date": date_value,
            "subject": subject,
            "status": status_value,
            "document_access": access,
            "public_visible": str(public_visible).lower(),
        }
        data.update(extra)
        files = None
        if content is not None:
            files = {"document": (filename, content, mime)}
        return client.post(
            "/api/arsip-surat",
            data=data,
            files=files,
            headers=tu_headers if headers is None else headers,
        )

    def list_tu(**params):
        res = client.get("/api/arsip-surat", params=params, headers=tu_headers)
        assert res.status_code == 200, res.text
        return res.json()

    # Clear the login cookie set by _login so unauthenticated calls are truly anonymous.
    client.cookies.clear()
    # Category and preview endpoints are TU-only and require authentication.
    assert client.get("/api/arsip-surat/categories").status_code == 401
    assert client.post("/api/arsip-surat/categories", json={}).status_code == 401
    assert client.get("/api/arsip-surat/jenjang").status_code == 401
    assert client.patch("/api/arsip-surat/jenjang/SMP", json={}).status_code == 401
    assert preview_number({}, headers={}).status_code == 401
    public_empty = client.get("/api/arsip-surat/public")
    assert public_empty.status_code == 200
    assert public_empty.json() == []
    for headers in (admin_headers, petugas_headers, guru_headers):
        assert client.get("/api/arsip-surat/categories", headers=headers).status_code == 403
        assert client.post("/api/arsip-surat/categories", json={}, headers=headers).status_code == 403
        assert client.get("/api/arsip-surat/jenjang", headers=headers).status_code == 403
        assert update_jenjang("SMP", {}, headers=headers).status_code == 403
        assert preview_number({}, headers=headers).status_code == 403

    # Default jenjang profiles are seeded: SMP is ready, SD/SMA need TU configuration.
    jenjang_rows = client.get("/api/arsip-surat/jenjang", headers=tu_headers)
    assert jenjang_rows.status_code == 200, jenjang_rows.text
    jenjang_by_code = {row["jenjang"]: row for row in jenjang_rows.json()}
    assert set(jenjang_by_code) == {"SD", "SMP", "SMA"}
    assert jenjang_by_code["SMP"]["jenjang_code"] == "SMP"
    assert jenjang_by_code["SMP"]["school_code"] == "GGS"
    assert jenjang_by_code["SMP"]["location"] == "Palu"
    assert jenjang_by_code["SMP"]["configured"] is True
    assert jenjang_by_code["SD"]["configured"] is False
    assert jenjang_by_code["SMA"]["configured"] is False
    assert jenjang_by_code["SD"]["school_code"] == ""
    assert jenjang_by_code["SMA"]["location"] == ""

    # Category and format validation happens before anything is persisted.
    invalid_categories = [
        {"name": " ", "code": "SK", "number_format": "SK/{nomor:3}"}
    ]
    invalid_categories += [
        {"name": "Kategori", "code": code, "number_format": "SK/{nomor:3}"}
        for code in ("", "SK 01", "SK/01", "x" * 31)
    ]
    invalid_categories += [
        {"name": name, "code": "SK", "number_format": number_format}
        for name, number_format in (
            ("x" * 101, "SK/{nomor:3}"),
            ("Kategori", "SK/{tahun}"),
            ("Kategori", "SK/{nomor}/{unknown}"),
            ("Kategori", "SK/{nomor:0}"),
            ("Kategori", "SK/{nomor:11}"),
            ("Kategori", "SK/{{nomor}}"),
            ("Kategori", "SK/{nomor}" + "x" * 120),
        )
    ]
    for payload in invalid_categories:
        res = create_category(**payload)
        assert res.status_code == 422, (payload, res.text)
    assert client.get("/api/arsip-surat/categories", headers=tu_headers).json() == []

    sk_res = create_category(
        "  Surat   Keputusan  ",
        " SK ",
        "  SK/{nomor:3}/{kode}/{bulan_romawi}/{tahun}  ",
    )
    assert sk_res.status_code == 201, sk_res.text
    sk = sk_res.json()
    assert sk["name"] == "Surat Keputusan"
    assert sk["code"] == "SK"
    assert sk["number_format"] == "SK/{nomor:3}/{kode}/{bulan_romawi}/{tahun}"
    assert sk["active"] is True

    und_res = create_category(
        "Undangan", "UND", "UND/{nomor:3}/{kode}/{bulan}/{tahun_2}"
    )
    assert und_res.status_code == 201, und_res.text
    und = und_res.json()

    duplicate_code = create_category("Duplikat", "sk", "DUP/{nomor}")
    assert duplicate_code.status_code == 409, duplicate_code.text
    duplicate_update = client.patch(
        f"/api/arsip-surat/categories/{und['id']}",
        json={"code": "sk"},
        headers=tu_headers,
    )
    assert duplicate_update.status_code == 409, duplicate_update.text
    own_code_update = client.patch(
        f"/api/arsip-surat/categories/{und['id']}",
        json={"code": "UND"},
        headers=tu_headers,
    )
    assert own_code_update.status_code == 200, own_code_update.text
    invalid_update = client.patch(
        f"/api/arsip-surat/categories/{sk['id']}",
        json={"number_format": "{tahun}"},
        headers=tu_headers,
    )
    assert invalid_update.status_code == 422, invalid_update.text
    assert client.get(
        f"/api/arsip-surat/categories/{sk['id']}", headers=tu_headers
    ).json()["number_format"] == sk["number_format"]

    assert [row["code"] for row in client.get(
        "/api/arsip-surat/categories", params={"q": "undangan"}, headers=tu_headers
    ).json()] == ["UND"]
    assert [row["id"] for row in client.get(
        "/api/arsip-surat/categories", params={"active": False}, headers=tu_headers
    ).json()] == []
    assert client.get(
        "/api/arsip-surat/categories/00000000-0000-0000-0000-000000000000",
        headers=tu_headers,
    ).status_code == 404

    # Preview is per jenjang, does not reserve a sequence, and supports unsaved formats.
    assert preview_number(
        {"category_id": sk["id"], "letter_date": "2026-12-01"}
    ).status_code == 422
    preview_sk = preview_number(
        {
            "category_id": sk["id"],
            "jenjang": "SMP",
            "classification": "A",
            "letter_date": "2026-12-01",
        }
    )
    assert preview_sk.status_code == 200, preview_sk.text
    assert preview_sk.json() == {
        "preview": "001/GGS-SMP.Palu/SK/XII/2026",
        "sequence": 1,
    }
    preview_und = preview_number(
        {
            "category_id": und["id"],
            "jenjang": "SMP",
            "classification": "B",
            "letter_date": "2026-12-05",
        }
    )
    assert preview_und.status_code == 200, preview_und.text
    assert preview_und.json() == {
        "preview": "001/GGS-SMP.Palu/UND/XII/2026",
        "sequence": 1,
    }
    preview_raw = preview_number(
        {
            "code": "X",
            "number_format": (
                "{nomor:2}/{kode_sekolah}-{jenjang}.{lokasi}/{kode_kategori}/"
                "{klasifikasi}/{bulan_romawi}/{tahun}"
            ),
            "jenjang": "SMP",
            "classification": "B",
            "jenjang_code": "SMP",
            "school_code": "GGS",
            "location": "Palu",
            "letter_date": "2026-12-01",
        }
    )
    assert preview_raw.status_code == 200, preview_raw.text
    assert preview_raw.json() == {
        "preview": "01/GGS-SMP.Palu/X/B/XII/2026",
        "sequence": 1,
    }
    assert preview_number(
        {
            "code": "X",
            "number_format": "{nomor:2}/{klasifikasi}/{kode_sekolah}-{jenjang}.{lokasi}/{bulan_romawi}/{tahun}",
            "jenjang": "SMP",
            "classification": "A",
            "jenjang_code": "SMP",
            "school_code": "GGS",
            "location": "Palu",
            "letter_date": "2026-12-01",
        }
    ).json() == {"preview": "01/A/GGS-SMP.Palu/XII/2026", "sequence": 1}
    assert preview_number(
        {
            "code": "X",
            "number_format": "{nomor:2}/{klasifikasi}/{kode_sekolah}-{jenjang}.{lokasi}/{bulan_romawi}/{tahun}",
            "jenjang": "SMP",
            "jenjang_code": "SMP",
            "school_code": "GGS",
            "location": "Palu",
            "letter_date": "2026-12-01",
        }
    ).status_code == 422
    assert preview_number({}).status_code == 422
    assert preview_number({"code": "X"}).status_code == 422
    assert preview_number(
        {
            "code": "X",
            "number_format": "{tahun}",
            "jenjang": "SMP",
            "letter_date": "2026-12-01",
        }
    ).status_code == 422
    assert preview_number(
        {
            "category_id": "00000000-0000-0000-0000-000000000000",
            "jenjang": "SMP",
            "letter_date": "2026-12-01",
        }
    ).status_code == 404

    # SD/SMA formats have no invented school/location values until TU fills them.
    assert preview_number(
        {
            "category_id": sk["id"],
            "jenjang": "SD",
            "classification": "A",
            "letter_date": "2026-12-01",
        }
    ).status_code == 422
    assert preview_number(
        {
            "category_id": sk["id"],
            "jenjang": "SMA",
            "classification": "A",
            "letter_date": "2026-12-01",
        }
    ).status_code == 422

    # Inactive categories cannot be used to create letters or reserve a number.
    inactive_res = create_category("Nonaktif", "OFF", "OFF/{nomor}", active=False)
    assert inactive_res.status_code == 201, inactive_res.text
    inactive = inactive_res.json()
    assert client.post(
        "/api/arsip-surat/number-preview",
        json={
            "category_id": inactive["id"],
            "jenjang": "SMP",
            "classification": "A",
            "letter_date": "2026-12-01",
        },
        headers=tu_headers,
    ).status_code == 422
    assert create_surat(
        inactive["id"], "2026-12-01", "Gagal", "Draft", "hanya_tu"
    ).status_code == 422
    assert client.delete(
        f"/api/arsip-surat/categories/{inactive['id']}", headers=tu_headers
    ).status_code == 204
    assert client.get(
        f"/api/arsip-surat/categories/{inactive['id']}", headers=tu_headers
    ).status_code == 404

    pdf_001 = b"%PDF-1.4\nIsi surat 001"
    pdf_002 = b"%PDF-1.4\nIsi surat 002"
    docx_003 = b"PK\x03\x04Isi dokumen 003"

    # No issued letter yet: latest is null, teachers see nothing.
    assert client.get("/api/arsip-surat/latest", headers=tu_headers).json() is None
    assert client.get("/api/arsip-surat/latest", headers=guru_headers).json() is None
    assert client.get("/api/arsip-surat", headers=guru_headers).json() == []

    # TU cannot override automatic numbering or use missing/inactive categories.
    manual_res = create_surat(
        sk["id"],
        "2026-12-01",
        "Manual",
        "Draft",
        "hanya_tu",
        letter_number="999/TU/2026",
    )
    assert manual_res.status_code == 422, manual_res.text
    assert client.post(
        "/api/arsip-surat",
        data={"letter_date": "2026-12-01", "subject": "Tanpa Kategori"},
        headers=tu_headers,
    ).status_code == 422
    assert create_surat(
        "00000000-0000-0000-0000-000000000000",
        "2026-12-01",
        "Kategori Hilang",
        "Draft",
        "hanya_tu",
    ).status_code == 404
    assert preview_number(
        {
            "category_id": sk["id"],
            "jenjang": "SMP",
            "classification": "A",
            "letter_date": "2026-12-01",
        }
    ).json()["sequence"] == 1

    # First saved letter consumes SMP sequence 1 even though it is a Draft.
    res_001 = create_surat(
        sk["id"],
        "2026-12-01",
        "Undangan Rapat",
        "Draft",
        "semua_guru",
        classification="A",
        filename="undangan.pdf",
        content=pdf_001,
        mime="application/pdf",
    )
    assert res_001.status_code == 201, res_001.text
    surat_001 = res_001.json()
    assert surat_001["letter_number"] == "001/GGS-SMP.Palu/SK/XII/2026"
    assert surat_001["category_id"] == sk["id"]
    assert surat_001["category_name"] == "Surat Keputusan"
    assert surat_001["category_code"] == "SK"
    assert surat_001["jenjang"] == "SMP"
    assert surat_001["classification"] == "A"
    assert surat_001["classification_label"] == "Internal"
    assert surat_001["has_document"] is True
    assert surat_001["issued_at"] is None
    assert client.get("/api/arsip-surat/latest", headers=tu_headers).json() is None
    assert client.get("/api/arsip-surat", headers=guru_headers).json() == []
    assert client.get(
        f"/api/arsip-surat/{surat_001['id']}", headers=guru_headers
    ).status_code == 404
    assert client.get(
        f"/api/arsip-surat/{surat_001['id']}/dokumen", headers=guru_headers
    ).status_code == 404
    tu_draft_doc = client.get(
        f"/api/arsip-surat/{surat_001['id']}/dokumen", headers=tu_headers
    )
    assert tu_draft_doc.status_code == 200
    assert tu_draft_doc.content == pdf_001
    assert client.delete(
        f"/api/arsip-surat/categories/{sk['id']}", headers=tu_headers
    ).status_code == 409

    # Different category within SMP uses the same SMP sequence: 002, not reset to 001.
    res_002 = create_surat(
        und["id"],
        "2026-12-05",
        "Rapat Guru",
        "Diterbitkan",
        "semua_guru",
        classification="B",
        public_visible=True,
        filename="rapat-guru.pdf",
        content=pdf_002,
        mime="application/pdf",
    )
    assert res_002.status_code == 201, res_002.text
    surat_002 = res_002.json()
    assert surat_002["letter_number"] == "002/GGS-SMP.Palu/UND/XII/2026"
    assert surat_002["classification"] == "B"
    assert surat_002["classification_label"] == "Eksternal"
    assert surat_002["public_visible"] is True
    assert surat_002["issued_at"] is not None

    # Public metadata endpoint is anonymous, read-only, and only exposes issued public letters.
    public_rows = client.get("/api/arsip-surat/public")
    assert public_rows.status_code == 200, public_rows.text
    assert public_rows.json() == [
        {
            "letter_number": surat_002["letter_number"],
            "letter_date": "2026-12-05",
            "subject": "Rapat Guru",
            "category_name": "Undangan",
            "category_code": "UND",
            "jenjang": "SMP",
            "classification": "B",
            "classification_label": "Eksternal",
            "status": "Diterbitkan",
        }
    ]
    assert client.get(
        "/api/arsip-surat/public", params={"q": "rapat", "jenjang": "SMP", "year": 2026}
    ).json() == public_rows.json()
    assert client.get("/api/arsip-surat/public", params={"jenjang": "SD"}).json() == []
    assert client.get("/api/arsip-surat/public", params={"year": 2025}).json() == []
    assert client.get("/api/arsip-surat/latest", headers=tu_headers).json()["letter_number"] == surat_002["letter_number"]
    assert client.get("/api/arsip-surat/latest", headers=guru_headers).json()["letter_number"] == surat_002["letter_number"]
    guru_rows = client.get("/api/arsip-surat", headers=guru_headers).json()
    assert [row["letter_number"] for row in guru_rows] == [surat_002["letter_number"]]
    assert guru_rows[0]["document_access"] == "semua_guru"
    assert client.get(f"/api/arsip-surat/{surat_002['id']}", headers=guru_headers).status_code == 200
    guru_doc = client.get(
        f"/api/arsip-surat/{surat_002['id']}/dokumen", headers=guru_headers
    )
    assert guru_doc.status_code == 200
    assert guru_doc.content == pdf_002
    assert guru_doc.headers["content-type"].startswith("application/pdf")
    assert "rapat-guru.pdf" in guru_doc.headers["content-disposition"]

    res_003 = create_surat(
        sk["id"],
        "2026-12-10",
        "Laporan Internal",
        "Diterbitkan",
        "hanya_tu",
        filename="laporan-internal.docx",
        content=docx_003,
        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert res_003.status_code == 201, res_003.text
    surat_003 = res_003.json()
    assert surat_003["letter_number"] == "003/GGS-SMP.Palu/SK/XII/2026"
    assert client.get("/api/arsip-surat/latest", headers=tu_headers).json()["letter_number"] == surat_003["letter_number"]
    assert client.get("/api/arsip-surat/latest", headers=guru_headers).json()["letter_number"] == surat_002["letter_number"]
    assert [row["letter_number"] for row in client.get("/api/arsip-surat", headers=guru_headers).json()] == [
        surat_002["letter_number"]
    ]
    assert client.get(f"/api/arsip-surat/{surat_003['id']}", headers=guru_headers).status_code == 404
    assert client.get(
        f"/api/arsip-surat/{surat_003['id']}/dokumen", headers=guru_headers
    ).status_code == 404
    tu_internal_doc = client.get(
        f"/api/arsip-surat/{surat_003['id']}/dokumen", headers=tu_headers
    )
    assert tu_internal_doc.status_code == 200
    assert tu_internal_doc.content == docx_003
    assert [row["letter_number"] for row in client.get("/api/arsip-surat/public").json()] == [
        surat_002["letter_number"]
    ]

    # Canceled and unused letters keep permanent numbers and never become latest.
    res_004 = create_surat(
        sk["id"], "2026-12-15", "Surat Batal", "Dibatalkan", "semua_guru"
    )
    assert res_004.status_code == 201, res_004.text
    surat_004 = res_004.json()
    assert surat_004["letter_number"] == "004/GGS-SMP.Palu/SK/XII/2026"
    res_005 = create_surat(
        und["id"], "2026-12-16", "Nomor Cadangan", "Tidak Terpakai", "semua_guru"
    )
    assert res_005.status_code == 201, res_005.text
    surat_005 = res_005.json()
    assert surat_005["letter_number"] == "005/GGS-SMP.Palu/UND/XII/2026"
    assert client.get("/api/arsip-surat/latest", headers=tu_headers).json()["letter_number"] == surat_003["letter_number"]
    assert client.get("/api/arsip-surat/latest", headers=guru_headers).json()["letter_number"] == surat_002["letter_number"]
    assert [row["letter_number"] for row in client.get("/api/arsip-surat", headers=guru_headers).json()] == [
        surat_002["letter_number"]
    ]

    # Preview now advances to 006 without reserving it.
    next_preview = preview_number(
        {
            "category_id": und["id"],
            "jenjang": "SMP",
            "classification": "C",
            "letter_date": "2026-12-18",
        }
    )
    assert next_preview.json() == {
        "preview": "006/GGS-SMP.Palu/UND/XII/2026",
        "sequence": 6,
    }
    assert preview_number(
        {
            "category_id": und["id"],
            "jenjang": "SMP",
            "classification": "C",
            "letter_date": "2026-12-18",
        }
    ).json() == next_preview.json()

    # Filters for TU and forced visibility for teachers.
    assert {row["letter_number"] for row in list_tu(q="rapat")} == {
        surat_001["letter_number"],
        surat_002["letter_number"],
    }
    assert [row["letter_number"] for row in list_tu(number="003/GGS-SMP")] == [surat_003["letter_number"]]
    assert [row["letter_number"] for row in list_tu(subject="undangan")] == [surat_001["letter_number"]]
    assert {row["letter_number"] for row in list_tu(jenjang="SMP")} == {
        surat_001["letter_number"],
        surat_002["letter_number"],
        surat_003["letter_number"],
        surat_004["letter_number"],
        surat_005["letter_number"],
    }
    assert list_tu(jenjang="SD") == []
    assert {row["letter_number"] for row in list_tu(classification="A")} == {
        surat_001["letter_number"],
        surat_003["letter_number"],
        surat_004["letter_number"],
        surat_005["letter_number"],
    }
    assert [row["letter_number"] for row in list_tu(classification="B")] == [
        surat_002["letter_number"]
    ]
    assert [row["letter_number"] for row in list_tu(category_id=sk["id"])] == [
        surat_004["letter_number"],
        surat_003["letter_number"],
        surat_001["letter_number"],
    ]
    assert [row["letter_number"] for row in list_tu(category_id=und["id"])] == [
        surat_005["letter_number"],
        surat_002["letter_number"],
    ]
    assert len(list_tu(year=2026)) == 5
    assert len(list_tu(year=2025)) == 0
    assert {
        row["letter_number"] for row in list_tu(date_from="2026-12-05", date_to="2026-12-10")
    } == {surat_002["letter_number"], surat_003["letter_number"]}
    assert [row["letter_number"] for row in list_tu(status="Draft")] == [surat_001["letter_number"]]
    assert [row["letter_number"] for row in list_tu(status="Dibatalkan")] == [surat_004["letter_number"]]
    assert [row["letter_number"] for row in list_tu(document_access="hanya_tu")] == [
        surat_003["letter_number"]
    ]
    assert len(list_tu(limit=1)) == 1
    assert client.get(
        "/api/arsip-surat?date_from=2026-12-10&date_to=2026-12-01", headers=tu_headers
    ).status_code == 422
    assert client.get("/api/arsip-surat?year=2025", headers=guru_headers).json() == []
    assert client.get("/api/arsip-surat?status=Draft", headers=guru_headers).json() == []
    assert client.get("/api/arsip-surat?q=internal", headers=guru_headers).json() == []
    assert client.get(
        f"/api/arsip-surat?category_id={und['id']}", headers=guru_headers
    ).json() == client.get("/api/arsip-surat", headers=guru_headers).json()

    # TU dashboard summary counts.
    dashboard = client.get("/api/tu/dashboard", headers=tu_headers)
    assert dashboard.status_code == 200, dashboard.text
    dash = dashboard.json()
    assert dash["letters"]["total"] == 5
    assert dash["letters"]["published"] == 2
    assert dash["letters"]["draft"] == 1
    assert dash["letters"]["cancelled"] == 1
    assert dash["letters"]["unused"] == 1
    assert dash["letters"]["latest_published"]["letter_number"] == surat_003["letter_number"]
    assert dash["sarpras"]["total"] == 1
    assert dash["sarpras"]["submitted"] == 1

    # Publishing a draft (existing file) makes it latest; canceling reverts latest.
    publish_001 = client.patch(
        f"/api/arsip-surat/{surat_001['id']}",
        data={
            "status": "Diterbitkan",
            "letter_date": "2026-12-20",
            "public_visible": "true",
        },
        headers=tu_headers,
    )
    assert publish_001.status_code == 200, publish_001.text
    assert publish_001.json()["status"] == "Diterbitkan"
    assert publish_001.json()["letter_date"] == "2026-12-20"
    assert publish_001.json()["issued_at"] is not None
    assert publish_001.json()["public_visible"] is True
    assert publish_001.json()["letter_number"] == surat_001["letter_number"]
    assert {
        row["letter_number"] for row in client.get("/api/arsip-surat/public").json()
    } == {surat_001["letter_number"], surat_002["letter_number"]}
    assert client.get("/api/arsip-surat/latest", headers=tu_headers).json()["letter_number"] == surat_001["letter_number"]
    assert client.get("/api/arsip-surat/latest", headers=guru_headers).json()["letter_number"] == surat_001["letter_number"]
    assert {
        row["letter_number"] for row in client.get("/api/arsip-surat", headers=guru_headers).json()
    } == {surat_001["letter_number"], surat_002["letter_number"]}

    cancel_001 = client.patch(
        f"/api/arsip-surat/{surat_001['id']}",
        data={"status": "Dibatalkan"},
        headers=tu_headers,
    )
    assert cancel_001.status_code == 200, cancel_001.text
    assert cancel_001.json()["status"] == "Dibatalkan"
    assert [row["letter_number"] for row in client.get("/api/arsip-surat/public").json()] == [
        surat_002["letter_number"]
    ]
    assert client.get("/api/arsip-surat/latest", headers=tu_headers).json()["letter_number"] == surat_003["letter_number"]
    assert client.get("/api/arsip-surat/latest", headers=guru_headers).json()["letter_number"] == surat_002["letter_number"]
    assert [row["letter_number"] for row in client.get("/api/arsip-surat", headers=guru_headers).json()] == [
        surat_002["letter_number"]
    ]

    # Stored number/category are immutable: editing cannot release or renumber canceled/unused letters.
    for surat in (surat_001, surat_004, surat_005):
        renumber_res = client.patch(
            f"/api/arsip-surat/{surat['id']}",
            data={"letter_number": "099/TU/2026"},
            headers=tu_headers,
        )
        assert renumber_res.status_code == 422, renumber_res.text
        recategorize_res = client.patch(
            f"/api/arsip-surat/{surat['id']}",
            data={"category_id": und["id"] if surat["category_id"] == sk["id"] else sk["id"]},
            headers=tu_headers,
        )
        assert recategorize_res.status_code == 422, recategorize_res.text
        rejenjang_res = client.patch(
            f"/api/arsip-surat/{surat['id']}",
            data={"jenjang": "SD"},
            headers=tu_headers,
        )
        assert rejenjang_res.status_code == 422, rejenjang_res.text
        reclassify_res = client.patch(
            f"/api/arsip-surat/{surat['id']}",
            data={"classification": "C"},
            headers=tu_headers,
        )
        assert reclassify_res.status_code == 422, reclassify_res.text
    assert len(list_tu(number="099/TU/2026")) == 0
    assert {row["letter_number"] for row in list_tu(number="004/GGS-SMP")} == {
        surat_004["letter_number"]
    }
    assert {row["letter_number"] for row in list_tu(number="005/GGS-SMP")} == {
        surat_005["letter_number"]
    }

    # Diterbitkan does not require a document; TU can publish a number only.
    for surat, original_status in (
        (surat_004, "Dibatalkan"),
        (surat_005, "Tidak Terpakai"),
    ):
        no_doc_publish = client.patch(
            f"/api/arsip-surat/{surat['id']}",
            data={"status": "Diterbitkan"},
            headers=tu_headers,
        )
        assert no_doc_publish.status_code == 200, no_doc_publish.text
        assert no_doc_publish.json()["status"] == "Diterbitkan"
        assert no_doc_publish.json()["has_document"] is False
        assert no_doc_publish.json()["issued_at"] is not None
        restored = client.patch(
            f"/api/arsip-surat/{surat['id']}",
            data={"status": original_status},
            headers=tu_headers,
        )
        assert restored.status_code == 200, restored.text
        assert restored.json()["status"] == original_status
    assert len(list_tu()) == 5

    # File validation failures never consume a sequence number.
    invalid_ext = create_surat(
        sk["id"],
        "2026-12-21",
        "Ekstensi Salah",
        "Draft",
        "hanya_tu",
        filename="virus.exe",
        content=b"MZ-unsafe",
        mime="application/octet-stream",
    )
    assert invalid_ext.status_code == 422
    fake_pdf = create_surat(
        sk["id"],
        "2026-12-21",
        "Isi Palsu",
        "Draft",
        "hanya_tu",
        filename="palsu.pdf",
        content=b"bukan pdf",
        mime="application/pdf",
    )
    assert fake_pdf.status_code == 422
    monkeypatch.setenv("ARSIP_MAX_DOCUMENT_MB", "1")
    get_settings.cache_clear()
    try:
        oversized = create_surat(
            sk["id"],
            "2026-12-21",
            "Terlalu Besar",
            "Draft",
            "hanya_tu",
            filename="besar.pdf",
            content=b"%PDF-" + (b"x" * (1024 * 1024)),
            mime="application/pdf",
        )
        assert oversized.status_code == 413, oversized.text
    finally:
        monkeypatch.delenv("ARSIP_MAX_DOCUMENT_MB", raising=False)
        get_settings.cache_clear()
    assert len(list_tu()) == 5
    assert preview_number(
        {
            "category_id": und["id"],
            "jenjang": "SMP",
            "classification": "A",
            "letter_date": "2026-12-21",
        }
    ).json()["sequence"] == 6

    # Replacing a document updates accessible content and removes the old file.
    replacement = b"%PDF-1.7\nIsi surat 002 revisi"
    replace_res = client.patch(
        f"/api/arsip-surat/{surat_002['id']}",
        data={"subject": "Rapat Guru Revisi"},
        files={"document": ("rapat-revisi.pdf", replacement, "application/pdf")},
        headers=tu_headers,
    )
    assert replace_res.status_code == 200, replace_res.text
    replaced = replace_res.json()
    assert replaced["subject"] == "Rapat Guru Revisi"
    assert replaced["letter_number"] == surat_002["letter_number"]
    assert replaced["document_original_name"] == "rapat-revisi.pdf"
    replaced_doc = client.get(
        f"/api/arsip-surat/{surat_002['id']}/dokumen", headers=guru_headers
    )
    assert replaced_doc.status_code == 200
    assert replaced_doc.content == replacement
    stored_files = [p for p in arsip_storage.iterdir() if p.is_file()]
    assert len(stored_files) == 3

    # Switching access to TU-only immediately hides metadata/document from teachers.
    hide_002 = client.patch(
        f"/api/arsip-surat/{surat_002['id']}",
        data={"document_access": "hanya_tu"},
        headers=tu_headers,
    )
    assert hide_002.status_code == 200, hide_002.text
    assert client.get("/api/arsip-surat/latest", headers=guru_headers).json() is None
    assert client.get("/api/arsip-surat", headers=guru_headers).json() == []
    assert client.get(
        f"/api/arsip-surat/{surat_002['id']}", headers=guru_headers
    ).status_code == 404
    assert client.get(
        f"/api/arsip-surat/{surat_002['id']}/dokumen", headers=guru_headers
    ).status_code == 404
    guru_patch = client.patch(
        f"/api/arsip-surat/{surat_002['id']}",
        data={"subject": "Diubah Guru"},
        headers=guru_headers,
    )
    assert guru_patch.status_code == 403

    # Category and template edits never rewrite old numbers; they apply to new saves only.
    und_updated = client.patch(
        f"/api/arsip-surat/categories/{und['id']}",
        json={
            "name": "Undangan Resmi",
            "number_format": "UND/{nomor:4}/{bulan_romawi}/{tahun}",
        },
        headers=tu_headers,
    )
    assert und_updated.status_code == 200, und_updated.text
    assert und_updated.json()["name"] == "Undangan Resmi"
    old_002 = client.get(f"/api/arsip-surat/{surat_002['id']}", headers=tu_headers).json()
    assert old_002["letter_number"] == "002/GGS-SMP.Palu/UND/XII/2026"
    assert old_002["category_name"] == "Undangan Resmi"
    assert old_002["category_code"] == "UND"

    smp_updated = update_jenjang(
        "SMP",
        {
            "number_format": (
                "{nomor:4}/{kode_sekolah}-{jenjang}.{lokasi}/{kode_kategori}/"
                "{klasifikasi}/{bulan_romawi}/{tahun}"
            )
        },
    )
    assert smp_updated.status_code == 200, smp_updated.text
    assert smp_updated.json()["configured"] is True
    assert preview_number(
        {
            "category_id": und["id"],
            "jenjang": "SMP",
            "classification": "A",
            "letter_date": "2026-12-22",
        }
    ).json() == {
        "preview": "0006/GGS-SMP.Palu/UND/A/XII/2026",
        "sequence": 6,
    }

    res_006 = create_surat(
        und["id"],
        "2026-12-22",
        "Format Baru",
        "Draft",
        "hanya_tu",
        classification="A",
    )
    assert res_006.status_code == 201, res_006.text
    surat_006 = res_006.json()
    assert surat_006["letter_number"] == "0006/GGS-SMP.Palu/UND/A/XII/2026"
    assert surat_006["category_name"] == "Undangan Resmi"
    assert client.get(
        f"/api/arsip-surat/{surat_002['id']}", headers=tu_headers
    ).json()["letter_number"] == "002/GGS-SMP.Palu/UND/XII/2026"

    sk_code_updated = client.patch(
        f"/api/arsip-surat/categories/{sk['id']}",
        json={"code": "SR"},
        headers=tu_headers,
    )
    assert sk_code_updated.status_code == 200, sk_code_updated.text
    old_003 = client.get(f"/api/arsip-surat/{surat_003['id']}", headers=tu_headers).json()
    assert old_003["letter_number"] == "003/GGS-SMP.Palu/SK/XII/2026"
    assert old_003["category_code"] == "SR"
    assert preview_number(
        {
            "category_id": sk["id"],
            "jenjang": "SMP",
            "classification": "B",
            "letter_date": "2027-01-05",
        }
    ).json() == {
        "preview": "0007/GGS-SMP.Palu/SR/B/I/2027",
        "sequence": 7,
    }
    duplicate_after_rename = client.patch(
        f"/api/arsip-surat/categories/{und['id']}",
        json={"code": "sr"},
        headers=tu_headers,
    )
    assert duplicate_after_rename.status_code == 409, duplicate_after_rename.text

    # SD is configured later by TU and gets its own independent sequence.
    sd_updated = update_jenjang(
        "SD",
        {
            "jenjang_code": "SD",
            "school_code": "SDN1",
            "location": "Palu",
            "number_format": (
                "{nomor:3}/{kode_sekolah}-{jenjang}.{lokasi}/{kode_kategori}/"
                "{klasifikasi}/{bulan_romawi}/{tahun}"
            ),
        },
    )
    assert sd_updated.status_code == 200, sd_updated.text
    assert sd_updated.json()["configured"] is True
    sd_letter = create_surat(
        sk["id"],
        "2027-02-01",
        "Surat Jenjang SD",
        "Draft",
        "hanya_tu",
        jenjang="SD",
        classification="C",
    )
    assert sd_letter.status_code == 201, sd_letter.text
    surat_sd = sd_letter.json()
    assert surat_sd["letter_number"] == "001/SDN1-SD.Palu/SR/C/II/2027"
    assert surat_sd["jenjang"] == "SD"
    assert surat_sd["classification"] == "C"
    assert surat_sd["classification_label"] == "Istimewa"
    assert preview_number(
        {
            "category_id": sk["id"],
            "jenjang": "SMP",
            "classification": "B",
            "letter_date": "2027-01-05",
        }
    ).json()["sequence"] == 7
    assert create_surat(
        sk["id"],
        "2027-02-01",
        "SMA Belum Diatur",
        "Draft",
        "hanya_tu",
        jenjang="SMA",
        classification="A",
    ).status_code == 422
    assert preview_number(
        {
            "category_id": sk["id"],
            "jenjang": "SMA",
            "classification": "A",
            "letter_date": "2027-02-01",
        }
    ).status_code == 422

    deactivate_und = client.patch(
        f"/api/arsip-surat/categories/{und['id']}",
        json={"active": False},
        headers=tu_headers,
    )
    assert deactivate_und.status_code == 200, deactivate_und.text
    assert preview_number(
        {
            "category_id": und["id"],
            "jenjang": "SMP",
            "classification": "A",
            "letter_date": "2026-12-23",
        }
    ).status_code == 422
    assert create_surat(
        und["id"], "2026-12-23", "Kategori Nonaktif", "Draft", "hanya_tu"
    ).status_code == 422
    assert preview_number(
        {
            "category_id": sk["id"],
            "jenjang": "SMP",
            "classification": "B",
            "letter_date": "2027-01-05",
        }
    ).json()["sequence"] == 7
    assert client.get(
        f"/api/arsip-surat/{surat_006['id']}", headers=tu_headers
    ).json()["letter_number"] == "0006/GGS-SMP.Palu/UND/A/XII/2026"
    assert client.delete(
        f"/api/arsip-surat/categories/{und['id']}", headers=tu_headers
    ).status_code == 409

    temp_del_res = create_category("Hapus Saya", "DEL", "DEL/{nomor}")
    assert temp_del_res.status_code == 201, temp_del_res.text
    temp_del = temp_del_res.json()
    assert client.delete(
        f"/api/arsip-surat/categories/{temp_del['id']}", headers=tu_headers
    ).status_code == 204
    assert client.get(
        f"/api/arsip-surat/categories/{temp_del['id']}", headers=tu_headers
    ).status_code == 404

    # No authentication: protected routes reject before any data is exposed.
    client.cookies.clear()
    assert client.get("/api/arsip-surat").status_code == 401
    assert client.get("/api/arsip-surat/latest").status_code == 401
    assert client.get(f"/api/arsip-surat/{surat_002['id']}/dokumen").status_code == 401
    assert client.post("/api/arsip-surat", data={}).status_code == 401
    assert client.get("/api/arsip-surat/categories").status_code == 401
    assert client.post("/api/arsip-surat/number-preview", json={}).status_code == 401
    assert client.patch(
        f"/api/arsip-surat/{surat_002['id']}", data={"subject": "Anonim"}
    ).status_code == 401
    assert client.get("/api/arsip-surat/public").status_code == 200
    assert client.delete(
        f"/api/arsip-surat/categories/{sk['id']}"
    ).status_code == 401


def test_concurrent_letter_numbering_per_jenjang_and_unique(client: TestClient, db_engine):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import date, datetime, timezone
    import uuid
    from threading import Barrier

    from sqlalchemy.orm import sessionmaker

    from app.modules.arsip_surat.models import (
        ArsipCategory,
        ArsipJenjangSetting,
        ArsipSurat,
        ArsipSuratCounter,
        jenjang_counter_scope,
    )
    from app.modules.arsip_surat.numbering import reserve_next_number

    admin_headers = _login(client, "admin", "admin123")
    assert client.post(
        "/api/auth/users",
        json={
            "name": "TU Concurrency",
            "username": "tukonkuren",
            "password": "tu12345",
            "role": "tu",
        },
        headers=admin_headers,
    ).status_code == 201
    tu_headers = _login(client, "tukonkuren", "tu12345")
    category_res = client.post(
        "/api/arsip-surat/categories",
        json={
            "name": "Kategori Konkuren",
            "code": "KON",
            "active": True,
        },
        headers=tu_headers,
    )
    assert category_res.status_code == 201, category_res.text
    category = category_res.json()
    assert client.get("/api/arsip-surat/jenjang", headers=tu_headers).status_code == 200

    SessionLocal = sessionmaker(bind=db_engine, autocommit=False, autoflush=False)
    with SessionLocal() as db:
        category_row = db.get(ArsipCategory, uuid.UUID(category["id"]))
        assert category_row is not None and category_row.created_by_id
        setting = db.get(ArsipJenjangSetting, "SMP")
        assert setting is not None
        user_id = category_row.created_by_id
        category_id = category_row.id
        number_format = setting.number_format
        code = category_row.code
        jenjang_code = setting.jenjang_code
        school_code = setting.school_code
        location = setting.location

    worker_count = 8
    barrier = Barrier(worker_count)

    def allocate_one(index: int) -> str:
        with SessionLocal() as db:
            barrier.wait()
            sequence, rendered = reserve_next_number(
                db,
                jenjang="SMP",
                number_format=number_format,
                code=code,
                classification="A",
                letter_date=date(2026, 12, 1),
                jenjang_code=jenjang_code,
                school_code=school_code,
                location=location,
            )
            now = datetime.now(timezone.utc)
            db.add(
                ArsipSurat(
                    id=uuid.uuid4(),
                    letter_number=rendered,
                    number_normalized=rendered.strip().lower(),
                    category_id=category_id,
                    jenjang="SMP",
                    classification="A",
                    letter_date=date(2026, 12, 1),
                    subject=f"Konkuren {index}",
                    status="Draft",
                    document_access="hanya_tu",
                    created_by_id=user_id,
                    updated_by_id=user_id,
                    created_at=now,
                    updated_at=now,
                )
            )
            db.commit()
            return rendered

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        results = list(pool.map(allocate_one, range(worker_count)))

    expected = [
        f"{number:03d}/GGS-SMP.Palu/KON/XII/2026"
        for number in range(1, worker_count + 1)
    ]
    assert sorted(results) == expected
    with SessionLocal() as db:
        counter = db.get(ArsipSuratCounter, jenjang_counter_scope("SMP"))
        assert counter is not None and counter.last_number == worker_count
        count = db.query(ArsipSurat).count()
        assert count == worker_count

    preview_res = client.post(
        "/api/arsip-surat/number-preview",
        json={
            "category_id": category["id"],
            "jenjang": "SMP",
            "classification": "A",
            "letter_date": "2026-12-02",
        },
        headers=tu_headers,
    )
    assert preview_res.status_code == 200, preview_res.text
    assert preview_res.json() == {
        "preview": "009/GGS-SMP.Palu/KON/XII/2026",
        "sequence": 9,
    }
